"""An end reported without an open Run creates the Run after the fact, its start
found in recorder history."""

from datetime import timedelta
from pathlib import Path
from typing import Any

from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import ATTR_RESTORED, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from pytest_homeassistant_custom_component.typing import RecorderInstanceGenerator

from .clock import CLOCK_START, Clock
from .devices import POWER, STATUS, add_device, add_hub
from .http import HttpClient
from .images import CAMERA, THUMBNAIL, add_camera, add_thumbnail, picture
from .stored import place_materials, stored_material
from .test_images import snapshot_colour, thumbnail_colour
from .test_lifecycle import (
    EVENTS,
    JOB,
    PRINT_EVENT,
    WITH_FAULT,
    at,
    fire,
    start_coinop,
    stop_coinop,
)
from .test_manual_runs import create
from .test_material_usage import add_measuring_device, material_items, set_usage
from .test_measured import add_metered_device, electricity, set_meter
from .test_projected_total import PROGRESS
from .test_run_event import record_events
from .test_runs import set_status, stored_runs
from .websocket import PanelClient


@pytest.fixture
async def mock_recorder_before_hass(
    async_setup_recorder_instance: RecorderInstanceGenerator,
) -> None:
    """Set the recorder up before `hass`, as the recorder fixtures require."""


@pytest.fixture(autouse=True)
async def recorder(
    hass: HomeAssistant,
    clock: Clock,
    async_setup_recorder_instance: RecorderInstanceGenerator,
) -> None:
    """Recording from `CLOCK_START` on."""
    await async_setup_recorder_instance(hass)


async def report_end(
    hass: HomeAssistant, clock: Clock, event: str = "finished"
) -> None:
    """Fire `event` now, once the recorder has what came before."""
    await async_wait_recording_done(hass)
    await fire(hass, event, clock.now().isoformat())


async def test_a_print_whose_start_was_never_reported_is_created_at_its_end(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    entry = await add_hub(hass)
    await add_device(
        hass, entry, status=PRINT_EVENT, mapping=EVENTS, job=JOB, running_power=100
    )
    hass.states.async_set(PRINT_EVENT, STATE_UNAVAILABLE)
    await clock.advance(minutes=10)
    hass.states.async_set(PRINT_EVENT, STATE_UNKNOWN)
    await clock.advance(minutes=20)
    hass.states.async_set(JOB, "Gear_Set.gcode")
    await clock.advance(hours=2)
    await report_end(hass, clock)

    [run] = stored_runs(hass_storage)
    assert (run["started"], run["ended"]) == (at(minutes=30), at(hours=2, minutes=30))
    assert run["outcome"] == "completed"
    assert run["start_reconstructed"] is True
    assert run["end_reconstructed"] is False
    assert (run["name"], run["job_name"]) == ("Gear Set", "Gear_Set.gcode")
    assert run["finalised"] is True
    assert run["line_items"][0]["quantity"] == pytest.approx(0.2)


async def add_kobra(hass: HomeAssistant, **options: Any) -> ConfigSubentry:
    """A Kobra with a Job input, on its Status sensor unless `options` say otherwise."""
    defaults: dict[str, Any] = {"job": JOB, "running_power": 100}
    return await add_device(hass, await add_hub(hass), **defaults | options)


async def print_without_start(
    hass: HomeAssistant, clock: Clock, ending: str = "finished"
) -> None:
    """A job from 10:30 to 12:30 whose Status reports only its end."""
    await set_status(hass, STATE_UNKNOWN)
    await clock.advance(minutes=30)
    hass.states.async_set(JOB, "Gear_Set.gcode")
    await clock.advance(hours=2)
    await async_wait_recording_done(hass)
    await set_status(hass, ending)


async def test_a_run_whose_running_status_was_seen_has_no_reconstructed_start(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    await add_kobra(hass)
    hass.states.async_set(JOB, "Gear_Set.gcode")
    await set_status(hass, "printing")
    await clock.advance(hours=1)
    await async_wait_recording_done(hass)
    await set_status(hass, "finished")

    [run] = stored_runs(hass_storage)
    assert (run["started"], run["ended"]) == (at(), at(hours=1))
    assert run["start_reconstructed"] is False


@pytest.mark.parametrize(
    ("ending", "outcome"),
    [("finished", "completed"), ("cancelled", "cancelled"), ("error", "failed")],
)
async def test_a_reconstructed_runs_outcome_follows_its_end(
    hass: HomeAssistant,
    clock: Clock,
    hass_storage: dict[str, Any],
    ending: str,
    outcome: str,
) -> None:
    await add_kobra(hass, mapping=WITH_FAULT)

    await print_without_start(hass, clock, ending)

    [run] = stored_runs(hass_storage)
    assert (run["started"], run["ended"]) == (at(minutes=30), at(hours=2, minutes=30))
    assert run["outcome"] == outcome
    assert run["start_reconstructed"] is True


async def test_an_end_within_a_run_made_by_hand_creates_nothing(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    device = await add_kobra(hass)
    await set_status(hass, STATE_UNKNOWN)
    await clock.advance(minutes=30)
    hass.states.async_set(JOB, "Gear_Set.gcode")
    await clock.advance(hours=2)
    await create(panel, device.subentry_id, started=at(minutes=20), ended=at(hours=2))
    await async_wait_recording_done(hass)
    await set_status(hass, "finished")

    [run] = stored_runs(hass_storage)
    assert run["name"] == "Bracket"


async def test_an_end_shown_when_coinop_starts_creates_nothing(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    entry = await add_hub(hass)
    await add_device(hass, entry, job=JOB)
    await stop_coinop(hass, entry)
    await print_without_start(hass, clock)
    await clock.advance(minutes=5)

    await start_coinop(hass, entry)

    assert stored_runs(hass_storage) == []


async def test_an_end_reported_as_the_integration_loads_creates_nothing(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    await add_kobra(hass)
    await clock.advance(minutes=30)
    hass.states.async_set(JOB, "Gear_Set.gcode")
    await clock.advance(hours=2)
    hass.states.async_set(STATUS, STATE_UNAVAILABLE, {ATTR_RESTORED: True})
    await async_wait_recording_done(hass)

    await set_status(hass, "finished")

    assert stored_runs(hass_storage) == []


async def test_an_end_shown_again_after_the_status_was_lost_creates_nothing(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    await add_kobra(hass)
    await print_without_start(hass, clock)
    await clock.advance(hours=1)
    hass.states.async_set(JOB, "Bracket.gcode")
    await set_status(hass, STATE_UNAVAILABLE)
    await clock.advance(hours=1)
    await async_wait_recording_done(hass)

    await set_status(hass, "finished")

    assert len(stored_runs(hass_storage)) == 1


async def test_an_end_with_no_start_in_history_creates_nothing_and_says_so(
    hass: HomeAssistant,
    clock: Clock,
    hass_storage: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    await add_kobra(hass)
    await set_status(hass, STATE_UNKNOWN)
    await clock.advance(hours=2)
    await async_wait_recording_done(hass)

    await set_status(hass, "finished")

    assert stored_runs(hass_storage) == []
    assert "history tells no start" in caplog.text


async def finish_at(hass: HomeAssistant, clock: Clock, until: float) -> None:
    """Report the end at `until` hours, the Status unknown since 10:00."""
    await clock.move_to(CLOCK_START + timedelta(hours=until))
    await async_wait_recording_done(hass)
    await set_status(hass, "finished")


async def test_without_a_job_the_start_is_when_the_progress_rose(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    await add_device(hass, await add_hub(hass), progress=PROGRESS)
    await set_status(hass, STATE_UNKNOWN)
    hass.states.async_set(PROGRESS, STATE_UNAVAILABLE)
    await clock.advance(minutes=30)
    hass.states.async_set(PROGRESS, "3")
    await clock.advance(hours=1)
    hass.states.async_set(PROGRESS, "50")

    await finish_at(hass, clock, 2.5)

    [run] = stored_runs(hass_storage)
    assert run["started"] == at(minutes=30)


async def test_with_only_an_energy_meter_the_start_is_when_it_began_to_count(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    await set_meter(hass, 10.0)
    await add_metered_device(hass)
    await set_status(hass, STATE_UNKNOWN)
    await clock.advance(minutes=40)
    for reading in range(1, 23):
        await set_meter(hass, 10.0 + reading / 100)
        await clock.advance(minutes=5)

    await finish_at(hass, clock, 2.5)

    [run] = stored_runs(hass_storage)
    assert run["started"] == at(minutes=40)
    assert electricity(run)["method"] == "from_history"
    assert electricity(run)["quantity"] == pytest.approx(0.21)


async def test_a_small_dip_of_the_energy_meter_does_not_break_the_stretch(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    await set_meter(hass, 10.0)
    await add_metered_device(hass)
    await set_status(hass, STATE_UNKNOWN)
    await clock.advance(minutes=40)
    for reading in (10.1, 10.2, 10.19, 10.3, 10.4):
        await set_meter(hass, reading)
        await clock.advance(minutes=5)

    await finish_at(hass, clock, 1.25)

    [run] = stored_runs(hass_storage)
    assert run["started"] == at(minutes=40)


async def test_with_only_a_power_input_the_start_is_when_it_rose_above_0(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    await set_meter(hass, 0, entity=POWER, unit="W")
    await add_metered_device(hass, "power")
    await set_status(hass, STATE_UNKNOWN)
    await clock.advance(minutes=30)
    await set_meter(hass, 120, entity=POWER, unit="W")
    await clock.advance(hours=1)
    await set_meter(hass, 80, entity=POWER, unit="W")

    await finish_at(hass, clock, 2.5)

    [run] = stored_runs(hass_storage)
    assert run["started"] == at(minutes=30)
    assert electricity(run)["quantity"] == pytest.approx(0.12 + 0.08)


async def test_a_meter_counting_on_since_the_previous_run_gives_no_start(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    await set_meter(hass, 10.0)
    await add_metered_device(hass)
    await set_status(hass, "printing")
    for reading in range(1, 37):
        if reading == 12:
            await set_status(hass, "finished")
            await set_status(hass, "busy")
        await clock.advance(minutes=5)
        await set_meter(hass, 10.0 + reading / 100)

    await finish_at(hass, clock, 3)

    [run] = stored_runs(hass_storage)
    assert run["ended"] == at(minutes=55)


async def test_standby_power_since_the_previous_run_gives_no_start(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    await set_meter(hass, 120, entity=POWER, unit="W")
    await add_metered_device(hass, "power")
    await set_status(hass, "printing")
    await clock.advance(hours=1)
    await set_status(hass, "finished")
    await set_meter(hass, 8, entity=POWER, unit="W")
    await set_status(hass, "busy")
    for watts in (9, 7, 8):
        await clock.advance(minutes=30)
        await set_meter(hass, watts, entity=POWER, unit="W")

    await finish_at(hass, clock, 3)

    assert len(stored_runs(hass_storage)) == 1


async def test_an_end_shown_again_after_a_restart_creates_nothing(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    entry = await add_hub(hass)
    await add_device(hass, entry, progress=PROGRESS)
    hass.states.async_set(PROGRESS, "1")
    await set_status(hass, "printing")
    await clock.advance(hours=1)
    hass.states.async_set(PROGRESS, "100")
    await set_status(hass, "finished")
    await clock.advance(hours=1)
    await stop_coinop(hass, entry)
    hass.states.async_set(PROGRESS, STATE_UNAVAILABLE)
    await set_status(hass, STATE_UNAVAILABLE)
    await async_wait_recording_done(hass)
    await start_coinop(hass, entry)
    await clock.advance(minutes=1)
    hass.states.async_set(PROGRESS, "100")
    await clock.advance(seconds=1)
    await async_wait_recording_done(hass)

    await set_status(hass, "finished")

    assert len(stored_runs(hass_storage)) == 1


async def test_a_job_named_before_the_previous_runs_end_gives_no_start(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    await add_kobra(hass, progress=PROGRESS)
    hass.states.async_set(JOB, "Gear_Set.gcode")
    await set_status(hass, "printing")
    await clock.advance(hours=1)
    hass.states.async_set(PROGRESS, "100")
    await set_status(hass, "finished")
    await set_status(hass, "busy")
    await clock.advance(minutes=30)
    hass.states.async_set(PROGRESS, "0")
    await clock.advance(minutes=10)
    hass.states.async_set(PROGRESS, "2")

    await finish_at(hass, clock, 3)

    _, reprint = stored_runs(hass_storage)
    assert (reprint["started"], reprint["job_name"]) == (
        at(minutes=100),
        "Gear_Set.gcode",
    )


async def test_a_reconstructed_run_gets_the_snapshot_and_the_thumbnail_at_its_end(
    hass: HomeAssistant,
    clock: Clock,
    files: Path,
    panel: PanelClient,
    http: HttpClient,
) -> None:
    await add_camera(hass, picture("blue"))
    await add_thumbnail(hass, picture("red"))
    await add_kobra(hass, camera=CAMERA, thumbnail=THUMBNAIL)

    await print_without_start(hass, clock)

    assert await snapshot_colour(panel, http) == "blue"
    assert await thumbnail_colour(panel, http) == "red"


async def test_a_valid_material_used_report_is_the_reconstructed_runs_measured_material(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    place_materials(hass_storage, stored_material("pla"))
    await add_measuring_device(hass, panel, job=JOB)
    await set_status(hass, STATE_UNKNOWN)
    await clock.advance(minutes=30)
    hass.states.async_set(JOB, "Gear_Set.gcode")
    await clock.advance(hours=2)
    await set_usage(hass, 1000)

    await finish_at(hass, clock, 2.5)

    [run] = stored_runs(hass_storage)
    [item] = material_items(run)
    assert (item["measured"], item["length"]) == (True, 1000)
    assert run["flags"] == []


async def test_a_reconstructed_run_fires_ended(
    hass: HomeAssistant, clock: Clock
) -> None:
    await add_kobra(hass)
    fired = record_events(hass)

    await print_without_start(hass, clock)

    [ended] = fired
    assert (ended["event_type"], ended["name"]) == ("ended", "Gear Set")
    assert ended["start"] == CLOCK_START + timedelta(minutes=30)
