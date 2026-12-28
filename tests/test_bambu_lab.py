"""The Bambu Lab profile: a P1S with an AMS added from greghesp/ha-bambulab."""

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest

from .clock import Clock
from .devices import (
    ENERGY,
    POWER,
    PRICE,
    add_device,
    add_hub,
    configure,
    report_status,
    start_reconfigure,
)
from .registry import HaDevice, add_bambu_lab
from .stored import place_materials, stored_material
from .test_integration_profiles import accepted, walk_pre_filled
from .test_lifecycle import at
from .test_quick_start import offered, open_add_device, quick_start, register
from .test_runs import stored_runs
from .websocket import PanelClient

MAPPING = {
    "running": ["running", "prepare"],
    "paused": ["pause"],
    "finished": ["finish"],
    "cancelled": ["failed"],
    "ended": [],
    "fault": [],
    "ignored": ["idle", "init", "slicing", "offline", "unknown"],
}
AMS_1 = [f"AMS 1 Tray {tray}" for tray in range(1, 5)]
PROGRESS = {
    "remaining_time": "sensor.p1s_remaining_time",
    "progress": "sensor.p1s_print_progress",
    "expected_energy": None,
}


async def test_quick_start_adds_a_bambu_lab_printer_with_every_input(
    hass: HomeAssistant,
) -> None:
    printer = add_bambu_lab(hass)
    register(hass, POWER, "W")
    entry = await add_hub(hass)

    result = await open_add_device(hass, entry)
    # The AMS has no Status of its own, so it is no Device.
    assert offered(result) == [
        {"value": printer.device.id, "label": "P1S · Bambu Lab"},
        {"value": "manual", "label": "manual"},
    ]
    data = await quick_start(hass, entry, printer.device.id, meter=POWER, price=0.3)
    assert data["progress"] == PROGRESS

    assert data["device_type"] == "3d_printer"
    assert data["status"] == {"entity_id": printer["print_status"], "attribute": None}
    assert data["mapping"] == MAPPING
    assert data["job"] == {
        "entity_id": printer["subtask_name"],
        "attribute": None,
        "material": {
            "entity_id": printer["print_weight"],
            "attribute": None,
            "unit": "g",
        },
        "planned_material": {
            "entity_id": printer["print_weight"],
            "attribute": None,
            "unit": "g",
        },
        "slots": [
            "sensor.ams_1_tray_1",
            "sensor.ams_1_tray_2",
            "sensor.ams_1_tray_3",
            "sensor.ams_1_tray_4",
            "sensor.external_spool",
        ],
        "colour_attribute": "color",
        "loaded_slot": None,
        "type_attribute": "type",
        "slot_usage": [*AMS_1, "External Spool"],
        "drying": [],
        "drying_power": None,
    }
    assert data["images"] == {
        "thumbnail": printer["cover_image"],
        "camera": printer["camera"],
        "snapshot": True,
    }


async def test_manual_setup_comes_pre_filled_from_a_bambu_lab_printer(
    hass: HomeAssistant,
) -> None:
    printer = add_bambu_lab(hass)
    entry = await add_hub(hass)

    shown, subentry = await walk_pre_filled(hass, entry, printer)

    # The weight reports g itself, so no unit step; the Slots bring the Drying step.
    assert shown == ["status", "mapping", "job", "drying", "images", "progress"]
    data = subentry.data
    assert data["progress"] == PROGRESS
    assert data["status"] == {"entity_id": printer["print_status"], "attribute": None}
    assert data["mapping"] == MAPPING
    assert data["job"]["entity_id"] == printer["subtask_name"]
    assert data["job"]["material"] == {
        "entity_id": printer["print_weight"],
        "attribute": None,
        "unit": "g",
    }
    assert data["images"] == {
        "thumbnail": printer["cover_image"],
        "camera": printer["camera"],
        "snapshot": True,
    }


async def test_a_bambu_lab_printer_without_a_camera_entity_has_no_snapshot(
    hass: HomeAssistant,
) -> None:
    printer = add_bambu_lab(hass, camera=False)
    register(hass, POWER, "W")
    entry = await add_hub(hass)

    data = await quick_start(hass, entry, printer.device.id, meter=POWER, price=0.3)

    # Its chamber picture as an image entity is neither camera nor Thumbnail.
    assert data["images"] == {
        "thumbnail": printer["cover_image"],
        "camera": None,
        "snapshot": False,
    }


async def test_a_disabled_print_weight_is_not_pre_filled(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    printer = add_bambu_lab(hass)
    entity_registry.async_update_entity(
        printer["print_weight"], disabled_by=er.RegistryEntryDisabler.USER
    )
    entry = await add_hub(hass)

    shown, subentry = await walk_pre_filled(hass, entry, printer)

    assert shown == ["status", "mapping", "job", "drying", "images", "progress"]
    assert subentry.data["job"]["material"] is None


async def set_weight(hass: HomeAssistant, printer: HaDevice, grams: float) -> None:
    hass.states.async_set(
        printer["print_weight"], str(grams), {"unit_of_measurement": "g"}
    )
    await hass.async_block_till_done()


async def test_a_bambu_lab_print_is_one_run_from_its_preparation_to_its_finish(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    printer = add_bambu_lab(hass)
    await report_status(hass, printer["print_status"], "idle")
    hass.states.async_set(printer["subtask_name"], "Benchy")
    await set_weight(hass, printer, 31.4)
    entry = await add_hub(hass)
    await walk_pre_filled(hass, entry, printer)

    # One update of the integration writes the print status before the job's name.
    hass.states.async_set(printer["print_status"], "prepare")
    hass.states.async_set(printer["subtask_name"], "Gear_Set")
    await set_weight(hass, printer, 0)
    await clock.advance(minutes=5)
    # The weight of the 3MF arrives once the printer has downloaded it.
    await set_weight(hass, printer, 12.5)
    await clock.advance(minutes=5)
    await report_status(hass, printer["print_status"], "running")
    await clock.advance(hours=1)
    await report_status(hass, printer["print_status"], "finish")
    await clock.advance(minutes=10)
    await report_status(hass, printer["print_status"], "idle")

    [run] = stored_runs(hass_storage)
    assert run["started"] == at()
    assert run["ended"] == at(minutes=70)
    assert run["outcome"] == "completed"
    assert run["job_name"] == "Gear_Set"
    assert (run["usage"]["value"], run["usage"]["unit"]) == (12.5, "g")


async def test_a_paused_bambu_lab_print_that_is_stopped_is_cancelled(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    printer = add_bambu_lab(hass)
    await report_status(hass, printer["print_status"], "idle")
    entry = await add_hub(hass)
    await walk_pre_filled(hass, entry, printer)

    await report_status(hass, printer["print_status"], "running")
    await clock.advance(minutes=30)
    await report_status(hass, printer["print_status"], "pause")
    await clock.advance(minutes=10)
    await report_status(hass, printer["print_status"], "running")
    await clock.advance(minutes=10)
    await report_status(hass, printer["print_status"], "failed")
    await clock.advance(minutes=10)

    [run] = stored_runs(hass_storage)
    assert run["pauses"] == [{"start": at(minutes=30), "end": at(minutes=40)}]
    assert run["ended"] == at(minutes=50)
    assert run["outcome"] == "cancelled"


async def test_a_bambu_lab_printer_going_offline_doesnt_end_its_run(
    hass: HomeAssistant, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    printer = add_bambu_lab(hass)
    await report_status(hass, printer["print_status"], "idle")
    hass.states.async_set(printer["subtask_name"], "Benchy")
    entry = await add_hub(hass)
    await walk_pre_filled(hass, entry, printer)

    await report_status(hass, printer["print_status"], "running")
    await clock.advance(minutes=30)
    await report_status(hass, printer["print_status"], "offline")
    await clock.advance(minutes=10)
    await report_status(hass, printer["print_status"], "running")
    await clock.advance(minutes=30)
    await report_status(hass, printer["print_status"], "finish")
    await clock.advance(minutes=10)

    [run] = stored_runs(hass_storage)
    assert run["started"] == at()
    assert run["ended"] == at(minutes=70)
    assert run["outcome"] == "completed"


async def test_detect_again_re_applies_a_bambu_lab_printers_inputs(
    hass: HomeAssistant,
) -> None:
    printer = add_bambu_lab(hass)
    hass.states.async_set(ENERGY, "1", {"unit_of_measurement": "kWh"})
    hass.states.async_set(PRICE, "0.25", {"unit_of_measurement": "EUR/kWh"})
    entry = await add_hub(hass)
    subentry = await add_device(
        hass,
        entry,
        printer=printer.device.id,
        status="sensor.something_else",
        mapping={"running": ["on"], "ended": ["off"]},
        source="energy",
        meter={"entity_id": ENERGY},
        price={"entity_id": PRICE},
    )
    before = dict(entry.subentries[subentry.subentry_id].data)
    menu = await start_reconfigure(hass, entry, subentry)

    result = await configure(hass, menu, {"next_step_id": "detect"})
    shown = []
    while result["type"] is FlowResultType.FORM:
        shown.append(result["step_id"])
        result = await configure(hass, result, accepted(result))
    assert shown == ["status", "mapping", "job", "drying", "images", "progress"]
    await configure(hass, result, {"next_step_id": "save"})
    await hass.async_block_till_done()

    data = entry.subentries[subentry.subentry_id].data
    assert data["progress"] == PROGRESS
    assert data["status"]["entity_id"] == printer["print_status"]
    assert data["mapping"] == MAPPING
    assert data["job"]["entity_id"] == printer["subtask_name"]
    assert data["job"]["material"]["entity_id"] == printer["print_weight"]
    assert data["images"] == {
        "thumbnail": printer["cover_image"],
        "camera": printer["camera"],
        "snapshot": True,
    }
    assert data["consumption"] == before["consumption"]
    assert data["price"] == before["price"]


async def test_each_ams_that_dries_gives_the_printer_a_drying_input(
    hass: HomeAssistant,
) -> None:
    printer = add_bambu_lab(hass, ams=("AMS 2 Pro", "AMS", "AMS HT"))
    register(hass, POWER, "W")
    entry = await add_hub(hass)

    data = await quick_start(hass, entry, printer.device.id, meter=POWER, price=0.3)

    # The plain AMS can't dry.
    assert data["job"]["drying"] == (
        [
            {
                "active": "binary_sensor.ams_1_drying",
                "drying_left": "sensor.ams_1_remaining_drying_time",
            },
            {
                "active": "binary_sensor.ams_3_drying",
                "drying_left": "sensor.ams_3_remaining_drying_time",
            },
        ]
    )


async def test_detect_again_offers_the_ams_drying_without_slots(
    hass: HomeAssistant,
) -> None:
    printer = add_bambu_lab(hass, ams=("AMS 2 Pro",))
    entry = await add_hub(hass)
    subentry = await add_device(hass, entry, printer=printer.device.id)
    menu = await start_reconfigure(hass, entry, subentry)

    result = await configure(hass, menu, {"next_step_id": "detect"})
    shown = []
    while result["type"] is FlowResultType.FORM:
        shown.append(result["step_id"])
        result = await configure(hass, result, accepted(result))
    assert shown == [
        "status",
        "mapping",
        "job",
        "drying",
        "drying_left",
        "drying_power",
        "images",
        "progress",
    ]
    await configure(hass, result, {"next_step_id": "save"})
    await hass.async_block_till_done()

    assert entry.subentries[subentry.subentry_id].data["job"]["drying"] == [
        {
            "active": "binary_sensor.ams_1_drying",
            "drying_left": "sensor.ams_1_remaining_drying_time",
        }
    ]


async def test_a_bambu_lab_prints_planned_weight_leaves_no_material_to_come(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    place_materials(hass_storage, stored_material("pla"))
    printer = add_bambu_lab(hass)
    await report_status(hass, printer["print_status"], "idle")
    entry = await add_hub(hass)
    _, device = await walk_pre_filled(hass, entry, printer)
    await panel.call(
        "coinop/devices/update_settings",
        device_id=device.subentry_id,
        settings={"default_material": "pla"},
    )

    await report_status(hass, printer["print_status"], "running")
    await set_weight(hass, printer, 12.5)
    await clock.advance(hours=1)
    percent = {"unit_of_measurement": "%"}
    hass.states.async_set(printer["print_progress"], "50", percent)
    minutes = {"unit_of_measurement": "min"}
    hass.states.async_set(printer["remaining_time"], "60", minutes)
    await hass.async_block_till_done()

    # The weight is the slicer's whole plan: 0.25 for it, and 0.04 of electricity
    # so far and to come, not twice the material at 50 %.
    [summary] = (await panel.call("coinop/runs/list"))["runs"]
    assert summary["projected_total"] == 0.33


async def test_each_ams_tray_and_the_external_spool_are_slots(
    hass: HomeAssistant,
) -> None:
    printer = add_bambu_lab(hass, ams=("AMS HT", "AMS"))
    register(hass, POWER, "W")
    entry = await add_hub(hass)

    data = await quick_start(hass, entry, printer.device.id, meter=POWER, price=0.3)

    # The AMS units in the order of their number, an AMS HT's from 128.
    assert data["job"]["slots"] == [
        "sensor.ams_2_tray_1",
        "sensor.ams_2_tray_2",
        "sensor.ams_2_tray_3",
        "sensor.ams_2_tray_4",
        "sensor.ams_1_tray_1",
        "sensor.external_spool",
    ]
    assert data["job"]["slot_usage"] == [*AMS_1, "AMS HT 1", "External Spool"]


async def test_renamed_ams_entities_and_devices_are_still_slots(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
) -> None:
    printer = add_bambu_lab(hass, ams=("AMS HT",))
    entity_registry.async_update_entity(
        "sensor.ams_1_tray_1", new_entity_id="sensor.a1_x_ams_128_slot_1"
    )
    assert printer.linked
    device_registry.async_update_device(printer.linked.id, name_by_user="Dryer box")
    register(hass, POWER, "W")
    entry = await add_hub(hass)

    data = await quick_start(hass, entry, printer.device.id, meter=POWER, price=0.3)

    assert data["job"]["slots"] == [
        "sensor.a1_x_ams_128_slot_1",
        "sensor.external_spool",
    ]
    assert data["job"]["slot_usage"] == ["AMS HT 1", "External Spool"]


@pytest.mark.parametrize("disabled", [False, True])
async def test_a_dual_nozzle_printers_external_spools_are_numbered_the_other_way(
    hass: HomeAssistant, entity_registry: er.EntityRegistry, disabled: bool
) -> None:
    printer = add_bambu_lab(hass, dual_nozzle=True)
    if disabled:
        entity_registry.async_update_entity(
            "sensor.external_spool_2", disabled_by=er.RegistryEntryDisabler.USER
        )
    register(hass, POWER, "W")
    entry = await add_hub(hass)

    data = await quick_start(hass, entry, printer.device.id, meter=POWER, price=0.3)

    spools = dict(
        zip(data["job"]["slot_usage"][4:], data["job"]["slots"][4:], strict=True)
    )
    assert spools == (
        {} if disabled else {"External Spool": "sensor.external_spool_2"}
    ) | {"External Spool 2": "sensor.external_spool"}


def spool(hass: HomeAssistant, entity_id: str, material_type: str, colour: str) -> None:
    hass.states.async_set(
        entity_id,
        f"Bambu {material_type} Basic",
        {"type": material_type, "color": colour, "empty": False},
    )


async def test_a_print_from_an_ams_ht_is_charged_to_its_trays_material(
    hass: HomeAssistant, clock: Clock, panel: PanelClient, hass_storage: dict[str, Any]
) -> None:
    place_materials(
        hass_storage,
        stored_material("pla"),
        stored_material("black-petg", type="PETG", colour="#000000"),
    )
    printer = add_bambu_lab(hass, ams=("AMS", "AMS HT"))
    await report_status(hass, printer["print_status"], "idle")
    spool(hass, "sensor.ams_2_tray_1", "PETG", "#000000FF")
    entry = await add_hub(hass)
    _, device = await walk_pre_filled(hass, entry, printer)
    await panel.call(
        "coinop/devices/update_settings",
        device_id=device.subentry_id,
        settings={"default_material": "pla"},
    )

    await report_status(hass, printer["print_status"], "running")
    hass.states.async_set(
        printer["print_weight"],
        "12.5",
        {"unit_of_measurement": "g", "AMS HT 1": 12.5},
    )
    await hass.async_block_till_done()
    await clock.advance(hours=1)
    await report_status(hass, printer["print_status"], "finish")
    await clock.advance(minutes=10)

    [run] = stored_runs(hass_storage)
    [item] = [i for i in run["line_items"] if i["kind"] == "material"]
    assert (item["material_id"], item["quantity"], item["share"]) == (
        "black-petg",
        12.5,
        None,
    )
    assert run["flags"] == []


async def test_detect_again_adds_the_slots_to_a_device_without_them(
    hass: HomeAssistant,
) -> None:
    printer = add_bambu_lab(hass)
    hass.states.async_set(ENERGY, "1", {"unit_of_measurement": "kWh"})
    hass.states.async_set(PRICE, "0.25", {"unit_of_measurement": "EUR/kWh"})
    entry = await add_hub(hass)
    subentry = await add_device(
        hass,
        entry,
        printer=printer.device.id,
        source="energy",
        meter={"entity_id": ENERGY},
        price={"entity_id": PRICE},
    )
    before = dict(entry.subentries[subentry.subentry_id].data)
    menu = await start_reconfigure(hass, entry, subentry)

    result = await configure(hass, menu, {"next_step_id": "detect"})
    while result["type"] is FlowResultType.FORM:
        result = await configure(hass, result, accepted(result))
    await configure(hass, result, {"next_step_id": "save"})
    await hass.async_block_till_done()

    data = entry.subentries[subentry.subentry_id].data
    assert before["job"]["slots"] == []
    assert data["job"]["slot_usage"] == [*AMS_1, "External Spool"]
    assert len(data["job"]["slots"]) == 5
    assert data["consumption"] == before["consumption"]
    assert data["price"] == before["price"]
