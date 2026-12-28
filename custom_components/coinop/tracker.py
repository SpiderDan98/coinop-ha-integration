"""The Run engine for one Device: its Status input opens and closes Runs."""

import asyncio
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from functools import partial
from itertools import takewhile
import logging
import re
from typing import Any, NamedTuple

from homeassistant.components.event import DOMAIN as EVENT_DOMAIN
from homeassistant.const import ATTR_RESTORED, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    EventStateReportedData,
    HomeAssistant,
    State,
    callback,
    split_entity_id,
)
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_state_report_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util
from homeassistant.util.ulid import ulid_now

from . import recorded
from .catalog import Catalog
from .cost import consumption
from .cost.consumption import spread
from .cost.electricity import estimate
from .cost.material import (
    GRAM,
    MILLILITRE,
    dose_line_item,
    in_pack_unit,
    material_line_item,
    slot_line_items,
)
from .cost.pricing import priced_line_item
from .cost.projection import (
    drying_hours,
    expected_energy_rest,
    learned_drying_power,
    material_rest,
    project,
    recent_power,
    running_hours_rest,
    total_rest,
)
from .cost.slots import slot_material, slot_shares
from .device_config import Capability, DeviceConfig, Target
from .device_inputs import (
    expected_kwh,
    input_time,
    input_value,
    slot_colour,
    slot_number,
    stock_reading,
    usage_reading,
)
from .device_settings import (
    AUTOMATIC_TEMPLATES,
    DEFAULT_MATERIAL,
    DOSES,
    TAGS_FOR_NEW_RUNS,
    DeviceSettings,
)
from .images import DeviceImages
from .materials import Material, MaterialForm, SpoolmanPrice
from .metering import LIVE_INTERVAL, Fallback, Metering
from .models import (
    CONSUMED_KINDS,
    ConsumptionMethod,
    DoseSource,
    ExpectedEnergyForm,
    Flag,
    LineItem,
    LineItemKind,
    LoadedSlot,
    Outcome,
    Pause,
    ProjectedPart,
    Projection,
    Run,
    SlotReport,
    Stock,
    Usage,
)
from .projection_inputs import Drying, Progress
from .quantities import ELECTRICITY, QUANTITIES, WATER
from .reconstruction import job_start, meter_start, progress_start
from .run_book import RunBook, RunChange
from .spoolman import Spoolman
from .templates import add_templates, count_running_hours
from .timelines import add_flag, meter_of

_LOGGER = logging.getLogger(__name__)

FINAL_REPORT_WAIT = timedelta(minutes=5)
# How soon after the Status that opened a Run its new job's name may still follow.
JOB_NAME_GRACE = timedelta(minutes=1)
# Progress below which a paused Run resumed under another job name started over.
STARTED_OVER_BELOW = 1
OUTCOMES = {
    Target.FINISHED: Outcome.COMPLETED,
    Target.CANCELLED: Outcome.CANCELLED,
    Target.ENDED: Outcome.UNKNOWN,
}
# The ends that create a Run after the fact when no Run is open.
RECONSTRUCTED_OUTCOMES = {
    Target.FINISHED: Outcome.COMPLETED,
    Target.CANCELLED: Outcome.CANCELLED,
    Target.FAULT: Outcome.FAILED,
}
# How far back history is searched for the start of a Device's first Run.
START_SEARCH = timedelta(days=7)

PRINT_FILE = re.compile(r"(\.gcode)?\.(gcode|bgcode|gco|3mf)$", re.IGNORECASE)


def job_title(job_name: str | None) -> str | None:
    """A Run's name from its job: "gcodes/Gear_Set.gcode.3mf" becomes "Gear Set"."""
    if job_name is None:
        return None
    # Only a print file's folder goes: a Program like "Cotton 40/60" keeps its slash.
    name = job_name.rsplit("/", 1)[-1] if PRINT_FILE.search(job_name) else job_name
    return PRINT_FILE.sub("", name).replace("_", " ").strip() or job_name


class DeviceTracker:
    def __init__(
        self,
        hass: HomeAssistant,
        book: RunBook,
        config: DeviceConfig,
        settings: DeviceSettings,
        images: DeviceImages,
        catalog: Catalog,
        spoolman: Spoolman,
    ) -> None:
        self._hass = hass
        self._book = book
        self._config = config
        self._settings = settings
        self._images = images
        self._catalog = catalog
        self._spoolman = spoolman
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._unsubscribe_stocks: list[CALLBACK_TYPE] = []
        # Until Coin-op has seen the Status input, it may have missed the end.
        self._status_lost = True
        # The Run just opened whose job's name may still follow its Status.
        self._job_may_follow: str | None = None
        # The Status input's last report with a value, told apart from a repeat.
        self._last_report: tuple[str, datetime | None] | None = None
        self._creating = asyncio.Lock()
        self._final_waits: dict[str, CALLBACK_TYPE] = {}
        self._finalised: dict[str, asyncio.Future[None]] = {}
        self._progress = Progress(hass, config)
        self._drying = Drying(hass, config)
        self._finishing: set[str] = set()
        self._electricity = Metering(
            hass,
            ELECTRICITY,
            config,
            gap_rates=lambda run: [
                (since, running) for since, running, _ in run.average_powers
            ],
            fallback=self._electricity_fallback,
            silent_meter_falls_back=self._per_program,
        )
        self._water = (
            Metering(
                hass,
                WATER,
                config,
                gap_rates=lambda run: [(run.started, None)],
                fallback=self._water_fallback,
                silent_meter_falls_back=self._per_program,
            )
            if Capability.WATER in config.capabilities
            else None
        )
        self._meterings = tuple(
            m for m in (self._electricity, self._water) if m is not None
        )

    @property
    def _per_program(self) -> bool:
        return Capability.PROGRAM_CONSUMPTION in self._config.capabilities

    def _electricity_fallback(self, run: Run) -> Fallback:
        if self._per_program:
            kwh = self._program_row(run)[0].get(ELECTRICITY.default_key)
            return kwh, ConsumptionMethod.PROGRAM_DEFAULT
        return self._estimate(run), ConsumptionMethod.ESTIMATED

    def _water_fallback(self, run: Run) -> Fallback | None:
        """The Program's litres, unless the Run started before the Device had a
        water source."""
        timeline = run.timelines.get(LineItemKind.WATER)
        if not (self._per_program and timeline and timeline.source):
            return None
        litres = self._program_row(run)[0].get(WATER.default_key)
        return litres, ConsumptionMethod.PROGRAM_DEFAULT

    def _program_row(self, run: Run) -> tuple[dict[str, Any], DoseSource]:
        return self._settings.program_row(self._config.device_id, run.program)

    async def async_start(self) -> None:
        self._unsubscribe = [
            async_track_state_change_event(
                self._hass, self._config.status_entity_id, self._on_status
            ),
            async_track_time_interval(self._hass, self._on_tick, LIVE_INTERVAL),
            self._settings.async_listen(self._on_settings),
        ]
        for metering in self._meterings:
            if price_entity_id := metering.price_entity_id:
                self._unsubscribe.append(
                    async_track_state_change_event(
                        self._hass, price_entity_id, partial(self._on_price, metering)
                    )
                )
                metering.remember_price(self._hass.states.get(price_entity_id))
        if meters := set[str]().union(
            *(m.meter_entities(self._unfinalised_runs()) for m in self._meterings)
        ):
            self._unsubscribe += [
                async_track_state_change_event(self._hass, meters, self._on_meter),
                async_track_state_report_event(self._hass, meters, self._on_meter),
            ]
        if usage := self._config.material:
            self._unsubscribe += [
                async_track_state_change_event(
                    self._hass, usage["entity_id"], self._on_usage
                ),
                async_track_state_report_event(
                    self._hass, usage["entity_id"], self._on_usage
                ),
            ]
        self._follow_stocks()
        job = self._config.job_entity_id
        if job and job != self._config.status_entity_id:
            self._unsubscribe.append(
                async_track_state_change_event(self._hass, job, self._on_job)
            )
        if program := self._config.program_entity_id:
            self._unsubscribe.append(
                async_track_state_change_event(self._hass, program, self._on_program)
            )
        if loaded_slot := self._config.loaded_slot_entity_id:
            self._unsubscribe.append(
                async_track_state_change_event(
                    self._hass, [loaded_slot, *self._config.slots], self._on_slot
                )
            )
        planned = self._config.planned_material
        if progress := [
            entity_id
            for entity_id in (
                self._config.remaining_time_entity_id,
                self._config.progress_entity_id,
                planned and planned["entity_id"],
            )
            if entity_id
        ]:
            self._unsubscribe.append(
                async_track_state_change_event(self._hass, progress, self._on_progress)
            )
        if expected := self._config.expected_energy:
            self._unsubscribe.append(
                async_track_state_change_event(
                    self._hass, expected["entity_id"], self._on_progress
                )
            )
        if units := self._config.drying:
            self._unsubscribe += [
                async_track_state_change_event(
                    self._hass, [u["active"] for u in units], self._on_drying
                ),
                async_track_state_change_event(
                    self._hass,
                    [u["drying_left"] for u in units if u["drying_left"]],
                    self._on_progress,
                ),
            ]
        if run := self._book.open_run(self._config.device_id):
            self._record_slot(run)
            self._record_program(run)
            await self._drying.async_follow(run)
            await self._progress.async_recover(run)
            run.projection = self._projection(run, dt_util.utcnow())
            await self._async_follow_device(run)
        for run in self._unfinalised_runs():
            self._record_usage(run, self._usage_state())
            self._record_stocks(run)
            await self._async_catch_up(run)
            if run.ended is not None:
                self._await_final_report(run)
        self._images.async_start()
        open_run = self._book.open_run(self._config.device_id)
        self._apply(self._hass.states.get(self._config.status_entity_id))
        if self._last_report is None:
            self._hass.async_create_task(self._async_recall_last_report())
        # A Run still open after a restart or reconfigure gets the current Thumbnail.
        if open_run and self._book.open_run(self._config.device_id) is open_run:
            self._images.async_copy_thumbnail(open_run)

    async def _async_follow_device(self, run: Run) -> None:
        """Apply the Device's prices and average power to the open Run from now on."""
        now = dt_util.utcnow()
        self._follow_average_power(run, now)
        for metering in self._meterings:
            await metering.async_follow(run, now)
        self._book.async_update(run)

    def _estimate(self, run: Run) -> consumption.Model:
        """Electricity from the average powers, without measurement."""
        return consumption.piecewise(
            [
                (
                    since,
                    estimate(
                        running or 0.0,
                        running or 0.0 if paused is None else paused,
                        run.pauses,
                    ),
                )
                for since, running, paused in run.average_powers
            ]
        )

    def _follow_average_power(self, run: Run, at: datetime) -> None:
        # Unless the Device changed its consumption source since the Run started.
        current = self._config.consumption
        pinned = self._electricity.timeline(run).source
        section = (
            current if not pinned or pinned["source"] == current["source"] else pinned
        )
        powers = (section.get("running_power"), section.get("paused_power"))
        if not run.average_powers:
            run.average_powers = [(run.started, *powers)]
        elif run.average_powers[-1][1:] != powers:
            run.average_powers.append((at, *powers))

    async def _async_catch_up(self, run: Run) -> None:
        """Add the meter reports missed while Coin-op wasn't running."""
        now = dt_util.utcnow()
        metered = [await m.async_catch_up(run, now) for m in self._meterings]
        if not any(metered):
            return
        if run.ended is None:
            self._refresh(run, now)
        self._book.async_update(run)

    @callback
    def async_stop(self) -> None:
        while self._unsubscribe:
            self._unsubscribe.pop()()
        while self._unsubscribe_stocks:
            self._unsubscribe_stocks.pop()()
        while self._final_waits:
            self._final_waits.popitem()[1]()
        self._images.async_stop()

    @callback
    def _on_status(self, event: Event[EventStateChangedData]) -> None:
        # Before `_apply`, which takes this report for the last one.
        end = self._end_without_run(event.data["old_state"], event.data["new_state"])
        self._apply(event.data["new_state"])
        if end:
            self._hass.async_create_task(self._async_reconstruct_run(*end))

    @callback
    def _on_meter(
        self, event: Event[EventStateChangedData] | Event[EventStateReportedData]
    ) -> None:
        state = event.data["new_state"]
        for run in self._unfinalised_runs():
            watching = [
                m for m in self._meterings if m.watches(run, event.data["entity_id"])
            ]
            if not watching:
                continue
            for metering in watching:
                metering.record(run, state)
            if run.ended is None:
                self._refresh(run, dt_util.utcnow())
            elif not self._awaits_report(run):
                self._finish(run)
                continue
            self._book.async_update(run)

    @callback
    def _on_usage(
        self, event: Event[EventStateChangedData] | Event[EventStateReportedData]
    ) -> None:
        for run in self._unfinalised_runs():
            if run.ended is not None and run.id not in self._final_waits:
                # Already being finalised.
                continue
            self._record_usage(run, event.data["new_state"])
            if run.ended is not None and not self._awaits_report(run):
                self._finish(run)
                continue
            self._refresh(run, run.ended or dt_util.utcnow())
            self._book.async_update(run)

    def _next_started(self, run: Run, at: datetime) -> bool:
        return any(
            run.started < other.started <= at for other in self._unfinalised_runs()
        )

    def _usage_state(self) -> State | None:
        usage = self._config.material
        return None if usage is None else self._hass.states.get(usage["entity_id"])

    def _record_usage(self, run: Run, state: State | None) -> None:
        """Keep the Material used input's report if it is valid and the Run's own."""
        if (usage := self._config.material) is None or state is None:
            return
        if (reading := usage_reading(state, usage)) is None:
            return
        changed = input_time(state, usage["attribute"])
        late = run.ended is not None and changed > run.ended + FINAL_REPORT_WAIT
        # A value from before the Run is still the previous job's, one from after
        # the next Run's start already that job's.
        if changed < run.started or late or self._next_started(run, changed):
            return
        run.usage = Usage(
            max(changed, state.last_reported),
            *reading,
            self._usage_slots(run, state, usage),
        )

    def _usage_slots(
        self, run: Run, state: State, usage: Mapping[str, Any]
    ) -> list[tuple[SlotReport, float]]:
        """Each Slot's part of the Material used, as `state`'s attributes name it.

        A report naming no Slot keeps the last one that did, and a Slot without a
        type keeps its last report.
        """
        previous = run.usage.slots if run.usage else []
        known = {slot.number: slot for slot, _ in previous}
        slots: list[tuple[SlotReport, float]] = []
        reported = False
        for number, (entity_id, attribute) in enumerate(
            zip(self._config.slots, self._config.slot_usage, strict=False), 1
        ):
            reading = usage_reading(state, {**usage, "attribute": attribute})
            if reading is None:
                continue
            reported = True
            # After the Run, the Slot may hold another spool.
            slot = known.get(number) if run.ended else None
            if (
                slot := slot
                or self._slot_report(number, self._hass.states.get(entity_id))
                or known.get(number)
            ):
                slots.append((slot, reading[0]))
        if reported:
            return slots
        # An unchanged total is the same job's split, whose Slot names are gone.
        total = usage_reading(state, usage)
        same = run.usage and total and run.usage.value == total[0]
        return previous if same else []

    def _slot_report(self, number: int, state: State | None) -> SlotReport | None:
        """The Slot's Material type and colour; None while it reports no type."""
        material_type = input_value(state, self._config.type_attribute)
        # ha-bambulab reports an empty Slot with the type "Empty".
        if material_type in (None, "", "Empty", STATE_UNKNOWN, STATE_UNAVAILABLE):
            return None
        assert state is not None
        colour = self._config.colour_attribute
        return SlotReport(
            number,
            material_type,
            slot_colour(state.attributes.get(colour)) if colour else None,
        )

    def _stocked_doses(self) -> list[dict[str, Any]]:
        """The Doses with a stock input."""
        if Capability.DOSES not in self._config.capabilities:
            return []
        doses = self._settings.get(self._config.device_id)[DOSES]
        return [dose for dose in doses if "stock" in dose]

    def _follow_stocks(self) -> None:
        """Listen to the stock inputs the Doses have now."""
        while self._unsubscribe_stocks:
            self._unsubscribe_stocks.pop()()
        if entities := {dose["stock"]["entity_id"] for dose in self._stocked_doses()}:
            self._unsubscribe_stocks = [
                async_track_state_change_event(self._hass, entities, self._on_stock),
                async_track_state_report_event(self._hass, entities, self._on_stock),
            ]

    @callback
    def _on_stock(
        self, event: Event[EventStateChangedData] | Event[EventStateReportedData]
    ) -> None:
        doses = [
            dose
            for dose in self._stocked_doses()
            if dose["stock"]["entity_id"] == event.data["entity_id"]
        ]
        for run in self._unfinalised_runs():
            if run.ended is not None and run.id not in self._final_waits:
                continue
            recorded = [
                self._record_stock(run, dose, event.data["new_state"]) for dose in doses
            ]
            if not any(recorded):
                continue
            if run.ended is not None and not self._awaits_report(run):
                self._finish(run)
                continue
            self._refresh(run, run.ended or dt_util.utcnow())
            self._book.async_update(run)

    def _record_stocks(self, run: Run) -> None:
        for dose in self._stocked_doses():
            state = self._hass.states.get(dose["stock"]["entity_id"])
            self._record_stock(run, dose, state)

    def _record_stock(
        self, run: Run, dose: dict[str, Any], state: State | None
    ) -> bool:
        """Add a stock input's valid report of the Run to its usage; whether it was one."""
        if (reading := stock_reading(state, dose["stock"])) is None:
            return False
        assert state is not None
        changed = input_time(state, dose["stock"]["attribute"])
        if run.ended is not None and (
            changed > run.ended + FINAL_REPORT_WAIT or self._next_started(run, changed)
        ):
            return False
        level, unit = reading
        at = max(changed, state.last_reported)
        if (stock := run.stocks.get(dose["id"])) is None:
            run.stocks[dose["id"]] = Stock(at, level, unit)
        elif stock.unit == unit:
            # A refill counts nothing.
            stock.used += max(stock.level - level, 0.0)
            stock.level, stock.at = level, max(stock.at, at)
        return True

    @callback
    def _on_program(self, event: Event[EventStateChangedData]) -> None:
        if (
            run := self._book.open_run(self._config.device_id)
        ) and self._record_program(run):
            self._refresh(run, dt_util.utcnow())
            self._book.async_update(run)

    def _program(self) -> str | None:
        """The Program input's value; None while it has none to give."""
        if (entity_id := self._config.program_entity_id) is None:
            return None
        state = self._hass.states.get(entity_id)
        return self._config.program(input_value(state, self._config.program_attribute))

    def correct_program(self, run: Run, program: str | None) -> None:
        """The user's Program for the Run, whose defaults follow it even once the
        Run is final (ADR 0002)."""
        if program == run.program:
            return
        if run.ended is None:
            run.follow_program(program)
            self._refresh(run, dt_util.utcnow())
            return
        run.program = program
        if not run.finalised:
            self._refresh(run, run.ended)
            return
        # One the defaults called for already but the Run lacks was marked as checked.
        checked = set(self._defaults_flags(run)) - set(run.flags)
        row, source = self._program_row(run)
        run.line_items = [
            _reapplied(run, item, row.get(QUANTITIES[item.kind].default_key))
            if item.method is ConsumptionMethod.PROGRAM_DEFAULT
            and item.computed is None
            else item
            for item in run.line_items
        ]
        self._reapply_doses(run, row, source)
        for flag in self._defaults_flags(run):
            if flag not in checked:
                add_flag(run, flag)
        run.drop_fixed_flags()

    def _reapply_doses(self, run: Run, row: dict[str, Any], source: DoseSource) -> None:
        """Each Dose's Line Item from defaults as the row doses it now: changed,
        added or dropped. Overridden, measured and removed Doses' ones stay, and
        so do those the user gave another Material."""
        items = {i.dose_id: i for i in run.line_items if i.dose_id}
        chargeable = {dose["id"]: material for dose, material in self._dose_materials()}
        doses = (
            self._settings.get(self._config.device_id)[DOSES]
            if Capability.DOSES in self._config.capabilities
            else []
        )
        reapplied = []
        for dose in doses:
            item = items.pop(dose["id"], None)
            amount = row["doses"].get(dose["id"])
            if item is not None and not (
                item.from_defaults
                and item.computed is None
                and item.material_id == dose["material_id"]
            ):
                reapplied.append(item)
            elif item is not None:
                if amount:
                    item.recompute(amount)
                    item.dose_source = source
                    reapplied.append(item)
            # A stock input that measured nothing used gets no Line Item.
            elif (
                amount
                and dose["id"] in chargeable
                and dose["id"] not in run.measured_doses
            ):
                reapplied.append(
                    dose_line_item(
                        ulid_now(), dose["id"], chargeable[dose["id"]], amount, source
                    )
                )
        lead = list(
            takewhile(lambda i: i.kind in CONSUMED_KINDS or i.measured, run.line_items)
        )
        run.line_items = [
            *lead,
            *reapplied,
            *items.values(),
            *(i for i in run.line_items[len(lead) :] if not i.dose_id),
        ]

    def _record_program(self, run: Run) -> bool:
        """Follow a new valid Program; whether the Run changed."""
        program = self._program()
        if program is None or program == run.program:
            return False
        run.follow_program(program)
        return True

    @callback
    def _on_slot(self, event: Event[EventStateChangedData]) -> None:
        if (run := self._book.open_run(self._config.device_id)) and self._record_slot(
            run
        ):
            self._refresh(run, dt_util.utcnow())
            self._book.async_update(run)

    def _record_slot(self, run: Run) -> bool:
        """Note a change of the loaded Slot or its report; whether there was one.

        While the Loaded slot input or the loaded Slot's entity has no value, the
        last report stands; the first one known counts from the Run's start.
        """
        if (entity_id := self._config.loaded_slot_entity_id) is None:
            return False
        loaded_state = self._hass.states.get(entity_id)
        if (value := input_value(loaded_state, None)) is None:
            return False
        assert loaded_state is not None
        at = loaded_state.last_changed
        slot: SlotReport | None = None
        slots = self._config.slots
        loaded = run.loaded_slots
        previous = loaded[-1].slot if loaded else None
        if number := slot_number(value, len(slots)):
            state = self._hass.states.get(slots[number - 1])
            if (slot := self._slot_report(number, state)) is None:
                return False
            assert state is not None
            if previous and previous.number == number:
                # The same Slot, refilled.
                at = state.last_updated
        if loaded and previous == slot:
            return False
        loaded.append(
            LoadedSlot(max(at, loaded[-1].since) if loaded else run.started, slot)
        )
        return True

    def _material(self) -> Material | None:
        """The Material a Run of this Device is charged for."""
        material_id = self._settings.get(self._config.device_id)[DEFAULT_MATERIAL]
        material = self._catalog.material(material_id) if material_id else None
        return None if material is None or material.archived else material

    @callback
    def _on_price(
        self, metering: Metering, event: Event[EventStateChangedData]
    ) -> None:
        run = self._book.open_run(self._config.device_id)
        metering.on_price(event.data["new_state"], run)
        if run:
            self._refresh(run, dt_util.utcnow())
            self._book.async_update(run)

    @callback
    def _on_settings(self, device_id: str) -> None:
        if device_id != self._config.device_id:
            return
        self._follow_stocks()
        if run := self._book.open_run(self._config.device_id):
            self._record_stocks(run)
            self._refresh(run, dt_util.utcnow())
            self._book.async_update(run)

    @callback
    def _on_progress(self, event: Event[EventStateChangedData]) -> None:
        self._progress.remember(event)
        if run := self._book.open_run(self._config.device_id):
            self._refresh(run, dt_util.utcnow())
            self._book.async_update(run)

    @callback
    def _on_drying(self, event: Event[EventStateChangedData]) -> None:
        if not (run := self._book.open_run(self._config.device_id)):
            return
        self._drying.on_change(run, event)
        self._refresh(run, dt_util.utcnow())
        self._book.async_update(run)

    @callback
    def _on_tick(self, now: datetime) -> None:
        if run := self._book.open_run(self._config.device_id):
            now = dt_util.utcnow()
            if not self._status_lost and not run.paused:
                run.last_seen = now
            self._refresh(run, now)
            self._book.async_update(run)

    def _apply(self, state: State | None) -> None:
        attribute = self._config.status_attribute
        value = input_value(state, attribute)
        run = self._book.open_run(self._config.device_id)
        self._job_may_follow = None
        if state is None or value is None:
            if run is not None and not self._status_lost and not run.paused:
                run.last_seen = (
                    dt_util.utcnow() if state is None else state.last_changed
                )
                self._book.async_update(run)
            self._status_lost = True
            return
        returned, self._status_lost = self._status_lost, False
        self._last_report = self._report(state)
        at = input_time(state, attribute)
        if run is not None and at < run.started:
            # E.g. a Status entity picked during the Run still shows an older end.
            return
        target = self._config.target(value)
        job_name = self._job_name()
        if (
            run is not None
            and target is Target.RUNNING
            and None not in (job_name, run.job_name)
            and job_name not in (run.job_name, run.resumed_job_name)
            and (not run.paused or self._started_over())
        ):
            run.end_reconstructed = True
            # The camera already shows the next print.
            self._end(
                run, run.last_seen or run.started, Outcome.UNKNOWN, snapshot=False
            )
            run = None
        if run is None:
            if target is Target.RUNNING:
                self._open(at, job_name)
            return
        if target in OUTCOMES:
            outcome = OUTCOMES[target]
            if outcome is Outcome.CANCELLED and Flag.FAULT in run.flags:
                outcome = Outcome.FAILED
            run.end_reconstructed = returned
            self._end(run, at, outcome)
        else:
            self._continue(run, target, at, job_name)

    def _continue(
        self, run: Run, target: Target, at: datetime, job_name: str | None
    ) -> None:
        if target is Target.RUNNING or not run.paused:
            run.last_seen = max(run.last_seen or run.started, at)
        if target in (Target.PAUSED, Target.FAULT):
            if target is Target.FAULT and Flag.FAULT not in run.flags:
                run.flags.append(Flag.FAULT)
            if not run.paused:
                run.pauses.append(Pause(at))
                self._progress.hold(run, at)
        elif target is Target.RUNNING:
            if run.paused:
                run.pauses[-1].end = at
                if job_name not in (None, run.job_name):
                    run.resumed_job_name = job_name
            if run.job_name is None:
                run.job_name = job_name
                run.name = run.name or job_title(job_name)
        self._book.async_update(run)

    @callback
    def _on_job(self, event: Event[EventStateChangedData]) -> None:
        """Some integrations write the Status that opens a Run before the new job's
        name: the first job change right after it is the Run's own."""
        run = self._book.open_run(self._config.device_id)
        job_name = self._job_name()
        if run is None or run.id != self._job_may_follow or job_name is None:
            return
        self._job_may_follow = None
        if dt_util.utcnow() - run.started > JOB_NAME_GRACE or job_name == run.job_name:
            return
        if run.name == job_title(run.job_name):
            run.name = job_title(job_name)
        run.job_name = job_name
        self._book.async_update(run)

    def _started_over(self) -> bool:
        """Only Progress back near 0 tells a renamed resumed job really restarted."""
        percent = self._progress.live()
        return percent is not None and percent < STARTED_OVER_BELOW

    def _job_name(self) -> str | None:
        if (entity_id := self._config.job_entity_id) is None:
            return None
        state = self._hass.states.get(entity_id)
        return input_value(state, self._config.job_attribute) or None

    def _open(self, at: datetime, job_name: str | None) -> None:
        settings = self._settings.get(self._config.device_id)
        run = Run(
            id=ulid_now(),
            device_id=self._config.device_id,
            device_name=self._config.name,
            name=job_title(job_name),
            job_name=job_name,
            started=at,
            last_seen=at,
            line_items=[],
            tags=settings[TAGS_FOR_NEW_RUNS],
            part_count=self._part_count(),
        )
        for metering in self._meterings:
            metering.open(run, at)
        self._follow_average_power(run, at)
        self._record_usage(run, self._usage_state())
        self._record_slot(run)
        self._record_program(run)
        self._record_stocks(run)
        self._drying.follow(run)
        self._refresh(run, at)
        add_templates(
            run, self._catalog.find_templates(settings[AUTOMATIC_TEMPLATES]), at
        )
        self._book.async_start(run)
        self._job_may_follow = run.id
        self._images.async_copy_thumbnail(run)

    @property
    def has_programs(self) -> bool:
        return Capability.PROGRAM in self._config.capabilities

    async def async_create_run(
        self,
        started: datetime,
        ended: datetime,
        outcome: Outcome,
        name: str | None,
        tags: list[str] | None,
        program: str | None = None,
    ) -> Run:
        """A Run made by hand, final at once: no Snapshot, no `started` or `ended`.

        Without `tags` it gets the Device's Tags for new Runs; without a name, its
        Program's.
        """
        settings = self._settings.get(self._config.device_id)
        run = Run(
            id=ulid_now(),
            device_id=self._config.device_id,
            device_name=self._config.name,
            name=name or program,
            program=program,
            started=started,
            ended=ended,
            outcome=outcome,
            finalised=True,
            line_items=[],
            tags=settings[TAGS_FOR_NEW_RUNS] if tags is None else tags,
            part_count=self._part_count(),
        )
        await self._async_add_past(run)
        return run

    async def _async_add_past(
        self,
        run: Run,
        usage: State | None = None,
        change: RunChange = RunChange.CREATED,
    ) -> None:
        """Cost the past Run as history allows and add it, final at once.

        A valid report of the Material used input in `usage` is its measured
        Material; stock inputs aren't read: its Doses come from its Program's row.
        """
        assert run.ended is not None
        for metering in self._meterings:
            metering.pin(run)
        covered = await recorded.async_covers(self._hass, run.started, run.ended)
        for metering in self._meterings:
            if item := await self._async_past_quantity(metering, run, covered):
                run.line_items.append(item)
        self._record_usage(run, usage)
        if run.usage is not None:
            run.line_items += self._measured_items(run, run.ended, run.usage)
        run.line_items += self._doses(run)
        for metering in self._meterings:
            metering.finish(run)
        self._settle_material(run, measuring=run.usage is not None)
        self._flag_defaults(run)
        settings = self._settings.get(self._config.device_id)
        add_templates(
            run, self._catalog.find_templates(settings[AUTOMATIC_TEMPLATES]), run.ended
        )
        await self._book.async_add(run, change)

    def _report(self, state: State) -> tuple[str, datetime | None]:
        """The Status input's value; an event entity's also when it fired, as each
        event is a report of its own."""
        attribute = self._config.status_attribute
        fired = (
            input_time(state, attribute)
            if split_entity_id(state.entity_id)[0] == EVENT_DOMAIN
            else None
        )
        return str(input_value(state, attribute)), fired

    async def _async_recall_last_report(self) -> None:
        """The Status input's last report before Coin-op started, so that the same
        end shown again once its integration is back isn't taken for a new one."""
        now = dt_util.utcnow()
        states = await recorded.async_reports(
            self._hass, self._config.status_entity_id, now - START_SEARCH, now
        )
        attribute = self._config.status_attribute
        reported = [s for s in states if input_value(s, attribute) is not None]
        if reported and self._last_report is None:
            self._last_report = self._report(reported[-1])

    def _end_without_run(
        self, old: State | None, new: State | None
    ) -> tuple[datetime, Outcome] | None:
        """When and how a Run ended that the Status input never reported running:
        only for an end it reports anew while no Run is open."""
        if (
            self._book.open_run(self._config.device_id) is not None
            or old is None
            or new is None
            # Home Assistant's placeholder until the integration has loaded.
            or old.attributes.get(ATTR_RESTORED)
        ):
            return None
        attribute = self._config.status_attribute
        if (value := input_value(new, attribute)) is None:
            return None
        outcome = RECONSTRUCTED_OUTCOMES.get(self._config.target(value))
        if outcome is None or self._report(new) == self._last_report:
            return None
        return input_time(new, attribute), outcome

    def _previous_end(self) -> datetime | None:
        return max(
            (
                run.ended
                for run in self._book.runs()
                if run.device_id == self._config.device_id and run.ended is not None
            ),
            default=None,
        )

    async def _async_reconstruct_run(self, ended: datetime, outcome: Outcome) -> None:
        """Create the Run of an end reported without an open Run, from the start
        history gives; none without one or if another Run overlaps it."""
        job_name, program, usage = (
            self._job_name(),
            self._program(),
            self._usage_state(),
        )
        async with self._creating:
            previous = self._previous_end()
            if previous is not None and ended <= previous:
                return
            started = await self._async_reconstructed_start(
                previous or ended - START_SEARCH, ended, job_name
            )
            if started is None:
                _LOGGER.info(
                    "%s reported an end at %s without a running Run, and history "
                    "tells no start: no Run created",
                    self._config.name,
                    ended,
                )
                return
            if any(
                run.started < ended and (run.ended or dt_util.utcnow()) > started
                for run in self._book.runs()
                if run.device_id == self._config.device_id
            ):
                _LOGGER.debug(
                    "%s: a Run overlaps %s to %s already",
                    self._config.name,
                    started,
                    ended,
                )
                return
            settings = self._settings.get(self._config.device_id)
            run = Run(
                id=ulid_now(),
                device_id=self._config.device_id,
                device_name=self._config.name,
                name=job_title(job_name),
                job_name=job_name,
                started=started,
                ended=ended,
                outcome=outcome,
                start_reconstructed=True,
                finalised=True,
                line_items=[],
                tags=settings[TAGS_FOR_NEW_RUNS],
                part_count=self._part_count(),
            )
            run.follow_program(program)
            await self._async_add_past(run, usage, RunChange.ENDED)
        self._images.async_run_ended(run)
        self._images.async_copy_thumbnail(run)

    async def _async_reconstructed_start(
        self, floor: datetime, ended: datetime, job_name: str | None
    ) -> datetime | None:
        """The start the first of the Job, Progress and electricity inputs gives
        from history after `floor`."""

        config = self._config
        signals: list[tuple[str, Callable[[list[State]], datetime | None]]] = []
        if job_name and config.job_entity_id:
            signals.append(
                (
                    config.job_entity_id,
                    partial(
                        job_start,
                        attribute=config.job_attribute,
                        job_name=job_name,
                        floor=floor,
                    ),
                )
            )
        if config.progress_entity_id:
            signals.append(
                (config.progress_entity_id, partial(progress_start, floor=floor))
            )
        if meter := meter_of(ELECTRICITY, config.consumption):
            signals.append(
                (
                    meter["entity_id"],
                    partial(meter_start, meter=meter, floor=floor),
                )
            )
        for entity_id, start_in in signals:
            states = await recorded.async_reports(self._hass, entity_id, floor, ended)
            if (started := start_in(states)) is not None and started < ended:
                return started
        return None

    def _part_count(self) -> int | None:
        return 1 if Capability.PART_COUNT in self._config.capabilities else None

    async def _async_past_quantity(
        self, metering: Metering, run: Run, covered: bool
    ) -> LineItem | None:
        """From the meter's history if it covers the Run, else from the Program
        Defaults (electricity: the average running power), else left for the
        user to enter; None with neither a meter nor a fallback."""
        assert run.ended is not None
        if not metering.counts(run):
            return None
        electricity = metering is self._electricity
        await metering.async_past_prices(run, covered)
        if await metering.async_past_readings(run, covered):
            if electricity:
                self._follow_average_power(run, run.started)
            return metering.priced(
                run, run.ended, metering.model(run), ConsumptionMethod.FROM_HISTORY
            )
        if self._per_program:
            return metering.fallen_back(run, run.ended)
        if (
            electricity
            and (running := self._config.consumption.get("running_power")) is not None
        ):
            return metering.priced(
                run,
                run.ended,
                estimate(running, running, []),
                ConsumptionMethod.ESTIMATED,
            )
        item = metering.priced(
            run, run.ended, lambda _, __: 0.0, ConsumptionMethod.ENTERED
        )
        item.quantity, item.segments = None, []
        return item

    @callback
    def async_end_run(self) -> asyncio.Future[None]:
        """End the open Run now as Unknown ("End Run now").

        The result is done once the Run is finalised, which a metered Run awaits
        up to five minutes for.
        """
        if run := self._book.open_run(self._config.device_id):
            return self._end(run, dt_util.utcnow(), Outcome.UNKNOWN)
        done = self._hass.loop.create_future()
        done.set_result(None)
        return done

    async def async_remove(self) -> None:
        """Its Device is removed: end the open Run as Unknown and finalise every
        Run now with what it has, as no input will report for it any more."""
        if run := self._book.open_run(self._config.device_id):
            self._end(run, dt_util.utcnow(), Outcome.UNKNOWN)
        finalised = []
        for run in self._unfinalised_runs():
            finalised.append(
                self._finalised.setdefault(run.id, self._hass.loop.create_future())
            )
            self._finish(run)
        await asyncio.gather(*finalised)

    def _end(
        self, run: Run, at: datetime, outcome: Outcome, *, snapshot: bool = True
    ) -> asyncio.Future[None]:
        """End the Run now; the result is done once it is finalised."""
        run.ended = at
        # A Run closed when last seen running drops the pause it was lost in.
        run.pauses = [pause for pause in run.pauses if pause.start < at]
        if run.paused:
            run.pauses[-1].end = at
        run.outcome = outcome
        run.dried = self._drying.any_dried(run, at)
        self._refresh(run, at)
        if snapshot:
            self._images.async_run_ended(run)
        if self._awaits_report(run):
            self._book.async_update(run)
        return self._await_final_report(run)

    def _awaits_report(self, run: Run) -> bool:
        """Whether the meter, the Material used input or a stock input may still
        report the Run's end."""
        assert run.ended is not None
        if any(metering.awaits_report(run) for metering in self._meterings):
            return True
        if any(
            (stock := run.stocks.get(dose["id"])) is None or stock.at < run.ended
            for dose in self._stocked_doses()
        ):
            return True
        return self._config.material is not None and (
            run.usage is None or run.usage.at < run.ended
        )

    def _await_final_report(self, run: Run) -> asyncio.Future[None]:
        """Freeze the Run at the inputs' next reports, at the latest after the wait."""
        finalised = self._finalised.setdefault(run.id, self._hass.loop.create_future())
        assert run.ended is not None
        if not self._awaits_report(run):
            self._finish(run)
            return finalised

        @callback
        def waited(now: datetime) -> None:
            self._final_waits.pop(run.id, None)
            self._finish(run)

        due = run.ended + FINAL_REPORT_WAIT - dt_util.utcnow()
        self._final_waits[run.id] = async_call_later(
            self._hass, max(due, timedelta()), waited
        )
        return finalised

    def _finish(self, run: Run) -> None:
        if cancel := self._final_waits.pop(run.id, None):
            cancel()
        if run.id not in self._finishing:
            self._finishing.add(run.id)
            self._hass.async_create_task(self._async_finish(run))

    async def _async_finish(self, run: Run) -> None:
        """Freeze the Run's values, with Material prices as Spoolman has them now."""
        read = await self._spoolman.async_refresh()
        assert run.ended is not None
        self._refresh(run, run.ended)
        self._settle_material(run)
        self._flag_defaults(run)
        stocked = [(d, m) for d, m in self._dose_materials() if "stock" in d]
        run.measured_doses = [
            dose["id"]
            for dose, material in stocked
            if self._stock_used(run, dose, material) is not None
        ]
        if len(run.measured_doses) < len(stocked):
            add_flag(run, Flag.STOCK_INPUT_UNAVAILABLE)
        linked = self._spoolman_prices(run)
        if not read and linked:
            add_flag(run, Flag.SPOOLMAN_UNREACHABLE)
        if any(price.last_read is None for price in linked):
            add_flag(run, Flag.SPOOLMAN_NO_PRICE)
        for metering in self._meterings:
            metering.finish(run)
        run.loaded_slots = []
        run.stocks = {}
        await self._async_finalise(run)
        self._finishing.discard(run.id)

    @staticmethod
    def _defaults_flags(run: Run) -> list[Flag]:
        """The Flags the Run's defaults call for."""
        missing = any(
            item.method is ConsumptionMethod.PROGRAM_DEFAULT and item.quantity is None
            for item in run.line_items
        )
        early = run.outcome in (Outcome.CANCELLED, Outcome.FAILED) and any(
            item.from_defaults for item in run.line_items
        )
        return [
            flag
            for flag, raised in (
                (Flag.DEFAULT_MISSING, missing),
                (Flag.ENDED_EARLY_DEFAULTS, early),
            )
            if raised
        ]

    @classmethod
    def _flag_defaults(cls, run: Run) -> None:
        for flag in cls._defaults_flags(run):
            add_flag(run, flag)

    def _spoolman_prices(self, run: Run) -> list[SpoolmanPrice]:
        """The Cost Sources of the Run's Materials linked to Spoolman."""
        return [
            material.price
            for item in run.line_items
            if item.material_id
            and (material := self._catalog.material(item.material_id))
            and isinstance(material.price, SpoolmanPrice)
        ]

    def _settle_material(self, run: Run, *, measuring: bool = True) -> None:
        """Flag missing usage or Material; without a Material used input (or a
        measurement, as on a manual Run), add a Material Line Item to fill in
        unless the user already added one."""
        if Capability.MATERIAL not in self._config.capabilities:
            return
        items = [i for i in run.line_items if i.measured]
        if not (measuring and self._config.material) and not any(
            i.kind is LineItemKind.MATERIAL for i in run.line_items
        ):
            material = self._material()
            resin = material is not None and material.form is MaterialForm.RESIN
            item = material_line_item(
                ulid_now(),
                None,
                material,
                measured=False,
                unit=MILLILITRE if resin else GRAM,
            )
            run.line_items.append(item)
            items.append(item)
        if any(item.share is not None for item in items):
            add_flag(run, Flag.ESTIMATED_SPLIT)
        if any(
            self._slot_fell_back(slot)
            for item in items
            if item.material_id is not None
            for slot in item.slots
        ):
            add_flag(run, Flag.SLOT_FALLBACK)
        for item in items:
            if item.quantity is None and item.length is None:
                add_flag(run, Flag.USAGE_MISSING)
            if item.material_id is None:
                add_flag(run, Flag.MATERIAL_MISSING)

    async def _async_finalise(self, run: Run) -> None:
        await self._book.async_finalise(run)
        if finalised := self._finalised.pop(run.id, None):
            finalised.set_result(None)

    def _unfinalised_runs(self) -> list[Run]:
        return self._book.unfinalised(self._config.device_id)

    def _slot_fell_back(self, slot: SlotReport) -> bool:
        return slot_material(slot, self._catalog.materials()) is None

    def _measured_items(
        self, run: Run, until: datetime, usage: Usage | None
    ) -> list[LineItem]:
        """The `usage` attributed through the Slot parts it reports or else the
        loaded Slots, else to the default."""
        ids = {i.material_id: i.id for i in run.line_items if i.measured}
        spare = list(ids.values())

        def item_id(material_id: str | None) -> str:
            # A Line Item keeps its id while its Material stays.
            if (found := ids.get(material_id)) in spare:
                spare.remove(found)
                return found
            return spare.pop(0) if spare else ulid_now()

        shares: dict[SlotReport | None, float] = {}
        if exact := usage is not None and bool(usage.slots):
            assert usage is not None
            shares.update(usage.slots)
            # What no Slot accounts for goes to the default Material.
            if (rest := usage.value - sum(shares.values())) > 0.1:
                shares[None] = rest
        else:
            shares.update(slot_shares(run.loaded_slots, run.pauses, until).items())
        if not shares:
            return [material_line_item(item_id(None), usage, self._material())]
        materials = self._catalog.materials()
        return slot_line_items(
            usage,
            shares,
            lambda slot: (slot and slot_material(slot, materials)) or self._material(),
            item_id,
            estimated=not exact,
        )

    def _dose_materials(self) -> list[tuple[dict[str, Any], Material]]:
        """The Doses whose Material can be charged, with it, in Dose list order."""
        if Capability.DOSES not in self._config.capabilities:
            return []
        return [
            (dose, material)
            for dose in self._settings.get(self._config.device_id)[DOSES]
            if (material := self._catalog.material(dose["material_id"]))
            and not material.archived
        ]

    @staticmethod
    def _stock_used(run: Run, dose: dict[str, Any], material: Material) -> float | None:
        """What the Dose's stock input lost so far, in the Material's unit; None
        without a usable report."""
        if (stock := run.stocks.get(dose["id"])) is None:
            return None
        return in_pack_unit(material, stock.used, stock.unit)

    def _doses(self, run: Run) -> list[LineItem]:
        """A Line Item per Dose its stock input or else its Program's row doses.

        No Program or no row for it means the Default row.
        """
        row, row_source = self._program_row(run)
        ids = {i.dose_id: i.id for i in run.line_items if i.dose_id}
        items = []
        for dose, material in self._dose_materials():
            amount, source = row["doses"].get(dose["id"]), row_source
            if (
                "stock" in dose
                and (used := self._stock_used(run, dose, material)) is not None
            ):
                amount, source = used, DoseSource.STOCK_INPUT
            if amount:
                item_id = ids.get(dose["id"]) or ulid_now()
                items.append(
                    dose_line_item(item_id, dose["id"], material, amount, source)
                )
        return items

    def _refresh(self, run: Run, until: datetime) -> None:
        """Recompute the Run's live values up to `until`."""
        consumed = [
            item
            for metering in self._meterings
            if (item := metering.refresh(run, until))
        ]
        # A quantity without measurement or fallback keeps a Line Item entered by hand.
        kinds = {item.kind for item in consumed}
        materials = (
            self._measured_items(run, until, run.usage) if self._config.material else []
        )
        doses = self._doses(run)
        run.line_items = [
            *consumed,
            *materials,
            *doses,
            *(
                i
                for i in run.line_items
                if i.kind not in kinds and not i.measured and not i.dose_id
            ),
        ]
        count_running_hours(run.line_items, run, until)
        run.projection = None if run.ended else self._projection(run, until)

    def _projection(self, run: Run, now: datetime) -> Projection | None:
        """The open Run's rest; what depends on its time left is left out while that
        is unknown, and so is the expected end."""
        left = self._progress.time_left(run, now)
        hours = None if left is None else left.total_seconds() / 3600
        previous = self._book.previous_run(run)
        electricity = self._electricity_rest(run, now, left, previous)
        price = self._electricity.price_now(run)
        material = self._material_rest(run, now, previous)
        pending = {
            ProjectedPart.DRYING: electricity.drying_pending,
            ProjectedPart.MATERIAL: self._config.material is not None
            and material.amount is None,
        }
        return project(
            {
                ProjectedPart.ELECTRICITY: _priced(electricity.kwh, price),
                ProjectedPart.WATER: self._water_rest(run),
                ProjectedPart.MATERIAL: material.amount,
                ProjectedPart.DRYING: _priced(electricity.drying_kwh, price),
                ProjectedPart.RUNNING_HOURS: None
                if hours is None
                else running_hours_rest(run, hours),
            },
            None if left is None else now + left,
            [part for part, is_pending in pending.items() if is_pending],
            material.from_previous or electricity.from_previous,
        )

    def _material_rest(
        self, run: Run, now: datetime, previous: Run | None
    ) -> MaterialRest:
        """What the Material still to come costs, priced like the measured Line
        Items, with the Planned material, else the `previous` Run's usage as the
        plan; no amount for a Run without a Material used input or a rest to tell."""
        if self._config.material is None:
            return MaterialRest()
        planned = self._config.planned_material
        reading = (
            usage_reading(self._hass.states.get(planned["entity_id"]), planned)
            if planned
            else None
        )
        plan = None if reading is None else Usage(now, *reading)
        previous_usage = None if previous is None else previous.usage
        from_previous = plan is None and previous_usage is not None
        plan = plan or previous_usage
        rest = material_rest(
            run.usage,
            plan,
            self._progress.percent(run),
            [i for i in run.line_items if i.measured],
            now,
        )
        if rest is None:
            return MaterialRest()
        items = self._measured_items(run, now, rest)
        if any(item.quantity is None for item in items):
            return MaterialRest()
        return MaterialRest(sum(item.amount for item in items), from_previous)

    def _electricity_rest(
        self, run: Run, now: datetime, left: timedelta | None, previous: Run | None
    ) -> ElectricityRest:
        """The kWh still to come: from the Expected energy, else what the Program
        default leaves, else what the `previous` Run's kWh leave, else the base
        power over the time left, and apart from the last two the drying's."""
        if (item := self._electricity.line_item(run)) is None:
            return ElectricityRest()
        if (expected := self._config.expected_energy) and (
            kwh := expected_kwh(
                self._hass.states.get(expected["entity_id"]), expected["attribute"]
            )
        ) is not None:
            form = ExpectedEnergyForm(expected["form"])
            return ElectricityRest(
                expected_energy_rest(kwh, item.quantity or 0.0, form)
            )
        if (default := self._default_rest(run, self._electricity)) is not None:
            return ElectricityRest(default)
        so_far = item.quantity or 0.0
        if (previous_kwh := self._previous_kwh(item, previous)) is not None:
            rest = ElectricityRest(total_rest(previous_kwh, so_far), from_previous=True)
        elif left is None or (power := self._base_power(run, now, item)) is None:
            return ElectricityRest()
        else:
            rest = ElectricityRest(power * left.total_seconds() / 3_600_000)
        if not (drying_left := self._drying.left(now)):
            return rest
        if left is None or (drying_power := self._drying_power(run, now, item)) is None:
            return rest._replace(drying_pending=True)
        return rest._replace(
            drying_kwh=drying_power * drying_hours(left, drying_left) / 1000
        )

    def _previous_kwh(self, item: LineItem, previous: Run | None) -> float | None:
        """The measured kWh of the `previous` Run as the open Run's total, if both
        are measured and the previous Run didn't dry."""
        if previous is None or item.method is not ConsumptionMethod.MEASURED:
            return None
        dried = previous.dried
        if dried or (dried is None and self._config.drying):
            return None
        previous_item = self._electricity.line_item(previous)
        if (
            previous_item is None
            or previous_item.method is not ConsumptionMethod.MEASURED
        ):
            return None
        return previous_item.quantity

    def _drying_power(self, run: Run, now: datetime, item: LineItem) -> float | None:
        """The extra W a unit draws while drying: the Device's setting, else learned
        from a metered Run."""
        if self._config.drying_power is not None:
            return self._config.drying_power
        if item.method is not ConsumptionMethod.MEASURED:
            return None
        return learned_drying_power(
            run,
            now,
            self._electricity.model(run),
            self._drying.dried(run, now),
            self._drying.unknown(run),
        )

    def _water_rest(self, run: Run) -> float | None:
        """The water still to come, priced: what the Program's litres leave after
        the measured; None otherwise."""
        if self._water is None:
            return None
        return _priced(self._default_rest(run, self._water), self._water.price_now(run))

    def _default_rest(self, run: Run, metering: Metering) -> float | None:
        """What the Run's Program default leaves after what `metering` measured;
        None without a default or a measurement."""
        item = metering.line_item(run)
        if (
            not self._per_program
            or item is None
            or item.method is not ConsumptionMethod.MEASURED
        ):
            return None
        default = self._program_row(run)[0].get(metering.quantity.default_key)
        return None if default is None else total_rest(default, item.quantity or 0.0)

    def _base_power(self, run: Run, now: datetime, item: LineItem) -> float | None:
        """The W the rest is expected to draw: measured lately, else the running
        power; None for electricity that isn't drawn over time."""
        if item.method is ConsumptionMethod.MEASURED:
            return recent_power(
                run,
                now,
                self._electricity.model(run),
                self._drying.dried(run, now),
                self._config.drying_power,
                self._drying.unknown(run),
            )
        if item.method is ConsumptionMethod.ESTIMATED and run.average_powers:
            return run.average_powers[-1][1]
        return None


class MaterialRest(NamedTuple):
    """What the Material still to come costs, None without one, and whether it
    comes from the Previous Run."""

    amount: float | None = None
    from_previous: bool = False


class ElectricityRest(NamedTuple):
    """The kWh still to come, None without one; apart from it the drying's, None
    while no unit dries or its power is unknown, which `drying_pending` says;
    `from_previous` whether the kWh come from the Previous Run."""

    kwh: float | None = None
    drying_kwh: float | None = None
    drying_pending: bool = False
    from_previous: bool = False


def _priced(amount: float | None, price: float) -> float | None:
    return None if amount is None else amount * price


def _reapplied(run: Run, item: LineItem, amount: float | None) -> LineItem:
    """The final Run's consumed Line Item with a new default `amount`, spread over
    the Run at the prices it was charged."""
    assert run.ended is not None
    prices = [(s.start, s.unit_price) for s in item.segments] or [
        (run.started, item.unit_price)
    ]
    reapplied = priced_line_item(
        item.id,
        item.kind,
        item.unit,
        run.started,
        run.ended,
        spread(amount or 0.0, run.started, run.ended),
        prices,
        ConsumptionMethod.PROGRAM_DEFAULT,
    )
    if amount is None:
        reapplied.quantity, reapplied.segments = None, []
    return reapplied
