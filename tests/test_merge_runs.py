"""The user merges Runs that recorded one job into the earliest of them."""

from datetime import timedelta
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
import pytest

from .clock import CLOCK_START, Clock
from .devices import add_hub
from .http import HttpClient
from .images import colour, picture
from .stored import electricity, line_item, place_runs, stored_run
from .test_images import stored_files
from .test_run_corrections import ENERGY, printed_run
from .test_runs import RUNS, TOTAL_COST, stored_runs, value
from .test_sensors import LAST, state_of
from .websocket import PanelClient

DAY_BEFORE = CLOCK_START - timedelta(days=1)


def at(hours: float) -> str:
    return (DAY_BEFORE + timedelta(hours=hours)).isoformat()


async def test_two_runs_merge_into_the_first_with_the_gap_as_a_pause(
    hass: HomeAssistant,
    clock: Clock,
    panel: PanelClient,
    watcher: PanelClient,
    hass_storage: dict[str, Any],
) -> None:
    place_runs(
        hass_storage,
        stored_run("first", started=DAY_BEFORE, hours=2, outcome="unknown"),
        stored_run(
            "second",
            started=DAY_BEFORE + timedelta(hours=3),
            hours=4,
            outcome="completed",
            end_reconstructed=True,
        ),
    )
    await add_hub(hass)
    await watcher.subscribe("coinop/runs/subscribe")
    await watcher.event()

    result = await panel.call("coinop/runs/merge", run_ids=["second", "first"])

    run = result["run"]
    assert (run["id"], run["name"]) == ("first", "Run first")
    assert (run["started"], run["ended"]) == (at(0), at(7))
    assert (run["outcome"], run["end_reconstructed"]) == ("completed", True)
    assert run["pauses"] == [{"start": at(2), "end": at(3)}]
    assert run["running_seconds"] == 6 * 3600
    assert [r["id"] for r in stored_runs(hass_storage)] == ["first"]
    changes = [await watcher.event(), await watcher.event()]
    assert sorted((c["change"], c["run"]["id"]) for c in changes) == [
        ("deleted", "second"),
        ("updated", "first"),
    ]
    error = await panel.error("coinop/runs/get", run_id="second")
    assert error["code"] == "not_found"


async def test_only_adjacent_final_runs_of_one_device_merge(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    place_runs(
        hass_storage,
        stored_run("a", started=DAY_BEFORE),
        stored_run("b", started=DAY_BEFORE + timedelta(hours=3)),
        stored_run("c", started=DAY_BEFORE + timedelta(hours=6)),
        stored_run(
            "other", started=DAY_BEFORE + timedelta(hours=4), device_id="device-mk4"
        ),
        stored_run("open", started=CLOCK_START - timedelta(hours=1), ended=False),
    )
    await add_hub(hass)

    for command in ("coinop/runs/merge_preview", "coinop/runs/merge"):
        for run_ids in (["b", "other"], ["a", "c"], ["c", "open"]):
            error = await panel.error(command, run_ids=run_ids)
            assert error["code"] == "not_allowed", run_ids
        too_few = await panel.error(command, run_ids=["a"])
        missing = await panel.error(command, run_ids=["a", "nope"])
        assert (too_few["code"], missing["code"]) == ("invalid_format", "not_found")
    assert len(stored_runs(hass_storage)) == 4


def measured_pla(grams: float, slot: int, **fields: Any) -> dict[str, Any]:
    return line_item(
        "material",
        grams * 0.02,
        id=f"pla-{slot}-{grams}",
        quantity=grams,
        unit="g",
        unit_price=0.02,
        measured=True,
        slots=[{"number": slot, "type": "PLA", "colour": None}],
        **fields,
    )


def split_print() -> list[dict[str, Any]]:
    """A print split by a lost connection: Material used reports its running total."""
    resumed = DAY_BEFORE + timedelta(hours=3)
    return [
        stored_run(
            "before",
            started=DAY_BEFORE,
            hours=2,
            part_count=4,
            line_items=[
                electricity(0.2, 0.30, DAY_BEFORE, DAY_BEFORE + timedelta(hours=2)),
                measured_pla(30, slot=1),
                line_item("other", 1.5, id="wear-1", label="Wear", template_id="wear"),
                line_item("other", 2.0, id="glue", label="Glue stick"),
            ],
        ),
        stored_run(
            "after",
            started=resumed,
            hours=4,
            part_count=3,
            line_items=[
                electricity(0.4, 0.25, resumed, resumed + timedelta(hours=4))
                | {
                    "id": "electricity-2",
                    "quantity": 0.5,
                    "unit_price": 0.30,
                    "amount": 0.15,
                    "computed": {"quantity": 0.4, "unit_price": 0.25, "amount": 0.1},
                },
                measured_pla(80, slot=1),
                measured_pla(20, slot=2),
                line_item("other", 1.5, id="wear-2", label="Wear", template_id="wear"),
                line_item("other", 3.0, id="tape", label="Tape"),
            ],
        ),
    ]


async def test_line_items_combine_without_counting_material_twice(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    place_runs(hass_storage, *split_print())
    await add_hub(hass)

    preview = await panel.call("coinop/runs/merge_preview", run_ids=["before", "after"])
    run = (await panel.call("coinop/runs/merge", run_ids=["before", "after"]))["run"]

    items = {item["id"]: item for item in run["line_items"]}
    assert list(items) == [
        "electricity",
        "wear-1",
        "glue",
        "pla-1-80",
        "pla-2-20",
        "tape",
    ]
    power = items["electricity"]
    assert (power["quantity"], power["amount"]) == (pytest.approx(0.7), 0.21)
    assert power["computed"] == {
        "quantity": pytest.approx(0.6),
        "unit_price": pytest.approx(0.16 / 0.6),
        "amount": 0.16,
    }
    assert [(s["kwh"], s["unit_price"]) for s in power["segments"]] == [
        (0.2, 0.30),
        (0.4, 0.25),
    ]
    assert run["part_count"] == 4
    assert run["total"] == 8.71
    assert preview == {
        "started": at(0),
        "ended": at(7),
        "outcome": "completed",
        "running_seconds": 6 * 3600,
        "total": run["total"],
        "material_grams": 100.0,
    }


async def test_tags_images_flags_and_notes_of_every_run_end_up_on_the_merged_run(
    hass: HomeAssistant,
    clock: Clock,
    files: Path,
    panel: PanelClient,
    http: HttpClient,
    hass_storage: dict[str, Any],
) -> None:
    def run(run_id: str, hours: float, **fields: Any) -> dict[str, Any]:
        return stored_run(
            run_id, started=DAY_BEFORE + timedelta(hours=hours), hours=1, **fields
        )

    place_runs(
        hass_storage,
        run("a", 0, tags=["Gift"], flags=["fault"], note="Paused for a jam"),
        run("b", 2, tags=["Gift", "Helmet"], flags=["fault", "price_gap"]),
        run(
            "c",
            4,
            tags=["Spare"],
            note="Resumed fine",
            pauses=[{"start": at(4.5), "end": at(4.6)}],
        ),
    )
    await add_hub(hass)
    for run_id, picture_colour in (("a", "red"), ("c", "blue")):
        await http.upload(f"/api/coinop/runs/{run_id}/images", picture(picture_colour))
    [red] = (await panel.call("coinop/runs/get", run_id="a"))["run"]["images"]
    await panel.call("coinop/images/set_cover", run_id="a", image_id=red["id"])

    merged = (await panel.call("coinop/runs/merge", run_ids=["c", "a", "b"]))["run"]
    await hass.async_block_till_done()

    assert merged["tags"] == ["Gift", "Helmet", "Spare"]
    assert merged["flags"] == ["fault", "price_gap"]
    assert merged["note"] == "Paused for a jam\n\nResumed fine"
    assert merged["pauses"] == [
        {"start": at(1), "end": at(2)},
        {"start": at(3), "end": at(4)},
        {"start": at(4.5), "end": at(4.6)},
    ]
    assert merged["cover"]["id"] == red["id"]
    colours = [colour(await http.content(i["url"])) for i in merged["images"]]
    assert colours == ["red", "blue"]
    assert {path.parent.name for path in stored_files(files)} == {"a"}


async def test_device_totals_stay_but_count_one_run(
    hass: HomeAssistant, clock: Clock, panel: PanelClient
) -> None:
    _, runs = await printed_run(hass, clock, panel, [1, 3])

    await panel.call("coinop/runs/merge", run_ids=[run["id"] for run in runs])

    assert value(hass, TOTAL_COST) == pytest.approx(0.4)
    assert value(hass, ENERGY) == pytest.approx(0.4)
    assert value(hass, RUNS) == 1
    assert float(state_of(hass, LAST).state) == pytest.approx(0.4)


async def test_device_totals_lose_only_the_material_counted_twice(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    place_runs(hass_storage, *split_print())
    await add_hub(hass)

    async def totals() -> Any:
        [group] = (await panel.call("coinop/aggregates/get"))["groups"]
        return group

    before = await totals()
    await panel.call("coinop/runs/merge", run_ids=["before", "after"])
    after = await totals()

    assert before["material_grams"] - after["material_grams"] == 30
    assert before["cost"] - after["cost"] == pytest.approx(0.6 + 1.5)
    assert (before["runs"], after["runs"]) == (2, 1)


async def test_manual_line_items_of_every_run_are_kept_apart(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    glue = line_item("other", 2.0, label="Glue stick")
    place_runs(
        hass_storage,
        stored_run("a", started=DAY_BEFORE, line_items=[glue]),
        stored_run("b", started=DAY_BEFORE + timedelta(hours=3), line_items=[glue]),
    )
    await add_hub(hass)

    run = (await panel.call("coinop/runs/merge", run_ids=["a", "b"]))["run"]

    [first, second] = run["line_items"]
    assert first["id"] != second["id"]
    assert run["total"] == 4.0


async def test_no_measured_material_when_the_last_run_has_none(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    place_runs(
        hass_storage,
        stored_run("a", started=DAY_BEFORE, line_items=[measured_pla(30, slot=1)]),
        stored_run("b", started=DAY_BEFORE + timedelta(hours=3), line_items=[]),
    )
    await add_hub(hass)

    preview = await panel.call("coinop/runs/merge_preview", run_ids=["a", "b"])
    run = (await panel.call("coinop/runs/merge", run_ids=["a", "b"]))["run"]

    assert run["line_items"] == []
    assert preview["material_grams"] == 0


async def test_the_cover_comes_from_a_later_run_when_the_first_has_none_picked(
    hass: HomeAssistant,
    clock: Clock,
    files: Path,
    panel: PanelClient,
    http: HttpClient,
    hass_storage: dict[str, Any],
) -> None:
    place_runs(
        hass_storage,
        stored_run("a", started=DAY_BEFORE),
        stored_run("b", started=DAY_BEFORE + timedelta(hours=2)),
        stored_run("c", started=DAY_BEFORE + timedelta(hours=4)),
    )
    await add_hub(hass)
    for run_id, picture_colour in (("a", "red"), ("b", "green"), ("c", "blue")):
        await http.upload(f"/api/coinop/runs/{run_id}/images", picture(picture_colour))
    [blue] = (await panel.call("coinop/runs/get", run_id="c"))["run"]["images"]
    await panel.call("coinop/images/set_cover", run_id="c", image_id=blue["id"])

    merged = (await panel.call("coinop/runs/merge", run_ids=["a", "b", "c"]))["run"]

    assert merged["cover"]["id"] == blue["id"]


async def test_dose_line_items_of_every_run_are_kept(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    def dose(item_id: str, amount: float) -> dict[str, Any]:
        return line_item(
            "material",
            amount,
            id=item_id,
            unit="ml",
            quantity=amount,
            unit_price=1.0,
            dose_id="detergent",
            dose_source="stock_input",
        )

    place_runs(
        hass_storage,
        stored_run("a", started=DAY_BEFORE, line_items=[dose("dose-a", 0.5)]),
        stored_run(
            "b",
            started=DAY_BEFORE + timedelta(hours=3),
            line_items=[dose("dose-b", 0.7)],
        ),
    )
    await add_hub(hass)

    run = (await panel.call("coinop/runs/merge", run_ids=["a", "b"]))["run"]

    assert [(i["id"], i["amount"]) for i in run["line_items"]] == [
        ("dose-a", 0.5),
        ("dose-b", 0.7),
    ]
    assert run["total"] == 1.2
