"""Projected Total: a Run that repeats a job projects its rest from the job's
previous Run."""

from typing import Any

from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .clock import CLOCK_START, Clock
from .devices import ENERGY, PRICE, add_device, add_hub, reconfigure
from .stored import place_materials, place_runs, stored_material, stored_run
from .test_lifecycle import JOB, start_coinop, start_job, stop_coinop
from .test_material_usage import add_measuring_device, set_usage
from .test_measured import set_meter
from .test_migrations import ENTRIES, read
from .test_projected_drying import add_drying_printer, dry, stop_drying
from .test_projected_total import (
    PLANNED,
    PROGRESS,
    add_metered_printer,
    projected,
    projected_run,
    set_planned,
    set_progress,
    set_remaining,
)
from .test_runs import set_status
from .websocket import PanelClient

BENCHY = "benchy.gcode"


async def add_job_printer(
    hass: HomeAssistant, panel: PanelClient, hass_storage: dict[str, Any], **inputs: Any
) -> None:
    """Material used in g and nothing else to cost, on the default PLA at 0.02 a gram."""
    place_materials(hass_storage, stored_material("pla"))
    await add_measuring_device(
        hass, panel, source="none", job=JOB, progress=PROGRESS, **inputs
    )


async def print_job(
    hass: HomeAssistant,
    clock: Clock,
    job: str,
    grams: float,
    *,
    status: str = "finished",
) -> None:
    """An hour's print of `job` that used `grams`, ended with `status`."""
    await set_usage(hass, 0, "g")
    await start_job(hass, job)
    await clock.advance(hours=1)
    await set_usage(hass, grams, "g")
    await set_status(hass, status)
    await clock.advance(minutes=5)
    await set_status(hass, "idle")


async def test_a_repeated_job_projects_its_material_from_the_previous_run(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    await add_job_printer(hass, panel, hass_storage)
    await print_job(hass, clock, BENCHY, 37)

    await set_usage(hass, 0, "g")
    await start_job(hass, BENCHY)
    await set_progress(hass, 0)

    # From its start, the previous Run's 37 g at 0.02.
    assert float(projected(hass).state) == pytest.approx(0.74)
    run = await projected_run(panel)
    assert run["projected_parts"] == ["material"]
    assert run["projected_from_previous"] is True

    # 10 g so far leave 27, though the Progress would tell three times the 10.
    await clock.advance(minutes=15)
    await set_usage(hass, 10, "g")
    await set_progress(hass, 25)
    assert float(projected(hass).state) == pytest.approx(0.20 + 0.54)


async def test_a_planned_material_reading_wins_over_the_previous_run(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    await set_planned(hass, 50)
    await add_job_printer(hass, panel, hass_storage, planned_material=PLANNED)
    await print_job(hass, clock, BENCHY, 37)

    await set_usage(hass, 0, "g")
    await start_job(hass, BENCHY)

    # The plan's 50 g, not the previous Run's 37.
    assert float(projected(hass).state) == pytest.approx(1.00)
    assert (await projected_run(panel))["projected_from_previous"] is False

    # A plan that reads nothing leaves the previous Run's.
    await set_planned(hass, "unknown")
    assert float(projected(hass).state) == pytest.approx(0.74)


async def test_the_newest_completed_run_of_the_job_is_its_previous_run(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    await add_job_printer(hass, panel, hass_storage)
    await print_job(hass, clock, BENCHY, 30)
    await print_job(hass, clock, BENCHY, 37)
    await print_job(hass, clock, "cube.gcode", 12)
    await print_job(hass, clock, BENCHY, 5, status="cancelled")
    await print_job(hass, clock, BENCHY, 6)
    runs = (await panel.call("coinop/runs/list"))["runs"]
    failed = max(runs, key=lambda run: run["started"])
    await panel.call("coinop/runs/update", run_id=failed["id"], outcome="failed")

    await set_usage(hass, 0, "g")
    await start_job(hass, BENCHY)

    # Neither the Cancelled nor the Failed Run's, nor the older 30 g.
    assert float(projected(hass).state) == pytest.approx(0.74)


async def test_a_run_of_the_job_on_another_device_is_no_previous_run(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    usage = {"at": CLOCK_START.isoformat(), "value": 37, "unit": "g"}
    place_runs(
        hass_storage,
        stored_run("other", device_id="device-other", job_name=BENCHY, usage=usage),
    )
    await add_job_printer(hass, panel, hass_storage)

    await set_usage(hass, 0, "g")
    await start_job(hass, BENCHY)
    await set_progress(hass, 0)
    assert projected(hass).state == STATE_UNKNOWN


async def test_without_a_previous_run_the_material_follows_the_progress(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    await add_job_printer(hass, panel, hass_storage)
    await print_job(hass, clock, "cube.gcode", 37)

    await set_usage(hass, 0, "g")
    await start_job(hass, BENCHY)
    await set_progress(hass, 0)
    await clock.advance(minutes=15)
    await set_usage(hass, 10, "g")
    assert projected(hass).state == STATE_UNKNOWN

    await set_progress(hass, 25)
    # 0.20 for the first 25 %, three times that for the other 75.
    assert float(projected(hass).state) == pytest.approx(0.20 + 0.60)
    run = await projected_run(panel)
    assert (run["projected_parts"], run["projected_from_previous"]) == (
        ["material"],
        False,
    )


async def test_a_run_without_a_job_name_has_no_previous_run(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    await add_job_printer(hass, panel, hass_storage)
    hass.states.async_set(JOB, "unknown")
    await set_usage(hass, 0, "g")
    await set_status(hass, "printing")
    await clock.advance(hours=1)
    await set_usage(hass, 37, "g")
    await set_status(hass, "finished")
    await clock.advance(minutes=5)
    await set_status(hass, "idle")

    await set_usage(hass, 0, "g")
    await set_status(hass, "printing")
    await set_progress(hass, 0)
    assert projected(hass).state == STATE_UNKNOWN


async def meter_job(
    hass: HomeAssistant, clock: Clock, job: str, kwh: float, *, minutes: int = 60
) -> None:
    """A print of `job` whose meter counts `kwh` over `minutes`, ended Completed."""
    start = meter_reading(hass)
    await start_job(hass, job)
    await clock.advance(minutes=minutes)
    await set_meter(hass, start + kwh)
    await set_status(hass, "finished")
    await clock.advance(minutes=1)
    await set_meter(hass, start + kwh)
    await set_status(hass, "idle")


def meter_reading(hass: HomeAssistant) -> float:
    state = hass.states.get(ENERGY)
    assert state is not None
    return float(state.state)


async def test_a_repeated_job_projects_its_electricity_from_the_previous_run(
    hass: HomeAssistant, clock: Clock, panel: PanelClient
) -> None:
    await add_metered_printer(hass, job=JOB)
    await meter_job(hass, clock, BENCHY, 1.0)

    await start_job(hass, BENCHY)
    # The previous Run's 1 kWh at 0.30, from the start.
    assert float(projected(hass).state) == pytest.approx(0.30)
    run = await projected_run(panel)
    assert (run["projected_parts"], run["projected_from_previous"]) == (
        ["electricity"],
        True,
    )

    await clock.advance(minutes=20)
    await set_meter(hass, 11.4)
    assert float(projected(hass).state) == pytest.approx(0.12 + 0.18)

    # Past the previous Run's kWh, nothing more is to come.
    await clock.advance(minutes=60)
    await set_meter(hass, 12.2)
    assert float(projected(hass).state) == pytest.approx(0.36)


async def test_the_previous_runs_kwh_leave_the_drying_to_project_apart(
    hass: HomeAssistant, clock: Clock, panel: PanelClient
) -> None:
    await add_drying_printer(hass, job=JOB, drying_power=200)
    await meter_job(hass, clock, BENCHY, 1.0)

    await start_job(hass, BENCHY)
    await dry(hass, 30)
    await set_remaining(hass, 120)

    # The previous Run's 1 kWh, and half an hour at 200 W, at 0.30.
    assert float(projected(hass).state) == pytest.approx(0.30 + 0.03)
    run = await projected_run(panel)
    assert run["projected_parts"] == ["electricity", "drying"]


async def test_without_a_time_left_the_drying_beside_the_previous_runs_is_pending(
    hass: HomeAssistant, clock: Clock, panel: PanelClient
) -> None:
    await add_drying_printer(hass, job=JOB, drying_power=200)
    await meter_job(hass, clock, BENCHY, 1.0)

    await start_job(hass, BENCHY)
    await dry(hass, 30)

    assert float(projected(hass).state) == pytest.approx(0.30)
    run = await projected_run(panel)
    assert (run["projected_parts"], run["projected_pending"]) == (
        ["electricity"],
        ["drying"],
    )


async def test_a_previous_run_that_dried_gives_no_electricity(
    hass: HomeAssistant, clock: Clock
) -> None:
    await add_drying_printer(hass, job=JOB, drying_power=200)
    await dry(hass)
    await meter_job(hass, clock, BENCHY, 1.0)
    await stop_drying(hass)

    await start_job(hass, BENCHY)
    assert projected(hass).state == STATE_UNKNOWN


async def test_a_previous_run_whose_drying_is_unknown_gives_no_electricity(
    hass: HomeAssistant, clock: Clock
) -> None:
    entry = await add_drying_printer(hass, job=JOB, drying_power=200)
    await start_job(hass, BENCHY)
    await stop_coinop(hass, entry)
    # Whether it dried while Coin-op was away, Coin-op can't tell.
    await clock.advance(minutes=30)
    await dry(hass)
    await clock.advance(minutes=10)
    await stop_drying(hass)
    await start_coinop(hass, entry)
    await clock.advance(minutes=20)
    await set_meter(hass, 11.0)
    await set_status(hass, "finished")
    await clock.advance(minutes=1)
    await set_meter(hass, 11.0)
    await set_status(hass, "idle")

    await start_job(hass, BENCHY)
    assert projected(hass).state == STATE_UNKNOWN


async def test_a_previous_run_with_estimated_electricity_gives_none(
    hass: HomeAssistant, clock: Clock
) -> None:
    await set_meter(hass, 10.0)
    entry = await add_hub(hass)
    subentry = await add_device(hass, entry, job=JOB, running_power=100)
    await meter_job(hass, clock, BENCHY, 1.0)
    await reconfigure(
        hass,
        entry,
        subentry,
        {"next_step_id": "consumption"},
        {"next_step_id": "energy"},
        {"entity_id": ENERGY},
    )

    await start_job(hass, BENCHY)
    assert projected(hass).state == STATE_UNKNOWN


async def test_an_older_run_counts_as_not_dried_on_a_device_without_drying(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    """Runs stored before Coin-op kept whether they dried load as unknown."""
    hass.states.async_set(PRICE, "0.30", {"unit_of_measurement": "EUR/kWh"})
    await set_meter(hass, 10.0)
    older = stored_run("older", job_name=BENCHY)
    [item] = older["line_items"]
    item |= {"method": "measured", "quantity": 1.0, "amount": 0.30}
    place_runs(hass_storage, older)
    stored = read(ENTRIES / "1.2.json")
    entry = MockConfigEntry(
        domain="coinop",
        title="Coin-op",
        version=stored["version"],
        minor_version=stored["minor_version"],
        data=stored["data"],
        options=stored["options"],
        subentries_data=stored["subentries"],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await start_job(hass, BENCHY)
    # The older Run's 1 kWh at 0.30.
    assert float(projected(hass).state) == pytest.approx(0.30)
