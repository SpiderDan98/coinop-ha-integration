"""Runs and Line Items: the records Coin-op keeps, free of Home Assistant types.

`as_dict` / `from_dict` give the JSON shape used by the Stores (and their
migrations); values are stored unrounded. Fields a newer minor version added
are kept in `unknown` and written back unchanged.
"""

from collections.abc import Container
from dataclasses import dataclass, field, fields
from datetime import datetime
from enum import StrEnum
from typing import Any, overload


class Outcome(StrEnum):
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"
    UNKNOWN = "unknown"


class Flag(StrEnum):
    FAULT = "fault"
    CONSUMPTION_GAP = "consumption_gap"
    METER_RESET = "meter_reset"
    PRICE_GAP = "price_gap"
    USAGE_MISSING = "usage_missing"
    MATERIAL_MISSING = "material_missing"
    SPOOLMAN_UNREACHABLE = "spoolman_unreachable"
    SPOOLMAN_NO_PRICE = "spoolman_no_price"
    ESTIMATED_SPLIT = "estimated_split"
    SLOT_FALLBACK = "slot_fallback"
    # A Cancelled or Failed Run charged water or Dose defaults meant for a whole Run.
    ENDED_EARLY_DEFAULTS = "ended_early_defaults"
    # A Dose's stock input reported nothing usable: its default was charged.
    STOCK_INPUT_UNAVAILABLE = "stock_input_unavailable"
    # A computed Line Item had neither a measurement nor a default.
    DEFAULT_MISSING = "default_missing"


class UsageUnit(StrEnum):
    """A Material used input reports a length (kept in mm) or a mass (in g)."""

    MILLIMETRE = "mm"
    GRAM = "g"


class LineItemKind(StrEnum):
    ELECTRICITY = "electricity"
    WATER = "water"
    MATERIAL = "material"
    OTHER = "other"


class QuantityBasis(StrEnum):
    """Where a Line Item Template's quantity comes from."""

    ENTERED = "entered"
    RUNNING_HOURS = "running_hours"


# Consumed quantities: at most one Line Item each per Run.
CONSUMED_KINDS = frozenset({LineItemKind.ELECTRICITY, LineItemKind.WATER})


class ConsumptionMethod(StrEnum):
    """Where a consumed quantity's Line Item (electricity, water) came from."""

    MEASURED = "measured"
    FROM_HISTORY = "from_history"
    ESTIMATED = "estimated"
    PROGRAM_DEFAULT = "program_default"
    ENTERED = "entered"


class DoseSource(StrEnum):
    """Where a Dose Line Item's amount came from."""

    PROGRAM_DEFAULT = "program_default"
    DEFAULT_ROW = "default_row"
    STOCK_INPUT = "stock_input"


@overload
def _time(value: str) -> datetime: ...
@overload
def _time(value: str | None) -> datetime | None: ...
def _time(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


@overload
def _iso(value: datetime) -> str: ...
@overload
def _iso(value: datetime | None) -> str | None: ...
def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def unknown_fields(cls: type, data: dict[str, Any]) -> dict[str, Any]:
    known = {f.name for f in fields(cls)}
    return {key: value for key, value in data.items() if key not in known}


@dataclass
class PriceSegment:
    """Evidence on a consumed quantity's Line Item: what was used while one price applied.

    Stored as `kwh`, the unit of the first quantity it was written for.
    """

    start: datetime
    end: datetime
    quantity: float
    unit_price: float
    unknown: dict[str, Any] = field(default_factory=dict, repr=False)

    def as_dict(self) -> dict[str, Any]:
        return self.unknown | {
            "start": _iso(self.start),
            "end": _iso(self.end),
            "kwh": self.quantity,
            "unit_price": self.unit_price,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PriceSegment:
        return cls(
            start=_time(data["start"]),
            end=_time(data["end"]),
            quantity=data["kwh"],
            unit_price=data["unit_price"],
            unknown=unknown_fields(cls, {k: v for k, v in data.items() if k != "kwh"}),
        )


def _timeline(entries: list[Any]) -> list[tuple[datetime, float | None]]:
    return [(_time(at), value) for at, value in entries]


@dataclass
class Timeline:
    """What a Run follows for one consumed quantity, such as electricity.

    `source` is the Device's source section when the Run started (a meter, a
    rate input or a fallback), `cost_source` the Device's price section the Run
    follows. `readings` are the meter's (time, value) reports and `prices` the
    (since, price per unit) timeline, None while they had no value; both are
    kept until finalised.
    """

    source: dict[str, Any] | None = None
    cost_source: dict[str, Any] | None = None
    readings: list[tuple[datetime, float | None]] = field(default_factory=list)
    prices: list[tuple[datetime, float | None]] = field(default_factory=list)
    unknown: dict[str, Any] = field(default_factory=dict, repr=False)

    def as_dict(self) -> dict[str, Any]:
        return self.unknown | {
            "source": self.source,
            "cost_source": self.cost_source,
            "readings": [[_iso(at), value] for at, value in self.readings],
            "prices": [[_iso(at), price] for at, price in self.prices],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Timeline:
        return cls(
            source=data["source"],
            cost_source=data["cost_source"],
            readings=_timeline(data["readings"]),
            prices=_timeline(data["prices"]),
            unknown=unknown_fields(cls, data),
        )


@dataclass
class MaterialCopy:
    """Evidence on a Material Line Item: its Material as it was when priced.

    One priced per piece has no density and no price per gram.
    """

    name: str
    type: str
    density: float | None
    diameter: float | None
    price_per_gram: float | None
    unknown: dict[str, Any] = field(default_factory=dict, repr=False)

    def as_dict(self) -> dict[str, Any]:
        return self.unknown | {
            "name": self.name,
            "type": self.type,
            "density": self.density,
            "diameter": self.diameter,
            "price_per_gram": self.price_per_gram,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MaterialCopy:
        return cls(
            name=data["name"],
            type=data["type"],
            density=data["density"],
            diameter=data["diameter"],
            price_per_gram=data["price_per_gram"],
            unknown=unknown_fields(cls, data),
        )


@dataclass(frozen=True)
class SlotReport:
    """A Slot as its entity reported it while loaded: Material type and colour."""

    number: int
    type: str
    colour: str | None

    def as_dict(self) -> dict[str, Any]:
        return {"number": self.number, "type": self.type, "colour": self.colour}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SlotReport:
        return cls(data["number"], data["type"], data["colour"])


@dataclass
class Usage:
    """The Material used input's last valid report during a Run, in mm or g.

    `at` is when it was last reported, which may be after the Run ended. `slots`
    are the Slots the input reported a part of the value for, with that part.
    """

    at: datetime
    value: float
    unit: UsageUnit
    slots: list[tuple[SlotReport, float]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        data = {"at": _iso(self.at), "value": self.value, "unit": self.unit}
        if self.slots:
            data["slots"] = [
                slot.as_dict() | {"quantity": quantity} for slot, quantity in self.slots
            ]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Usage:
        return cls(
            _time(data["at"]),
            data["value"],
            UsageUnit(data["unit"]),
            [
                (SlotReport.from_dict(slot), slot["quantity"])
                for slot in data.get("slots", [])
            ],
        )


@dataclass
class Stock:
    """What a Dose's stock input reported during the Run: its last `level` and
    when it was last reported, in g or ml, and the decreases summed so far."""

    at: datetime
    level: float
    unit: str
    used: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "at": _iso(self.at),
            "level": self.level,
            "unit": self.unit,
            "used": self.used,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Stock:
        return cls(_time(data["at"]), data["level"], data["unit"], data["used"])


@dataclass
class LoadedSlot:
    """From `since` on, the Slot the Device printed from; None for no Slot."""

    since: datetime
    slot: SlotReport | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "since": _iso(self.since),
            "slot": None if self.slot is None else self.slot.as_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LoadedSlot:
        slot = data["slot"]
        return cls(
            _time(data["since"]),
            None if slot is None else SlotReport.from_dict(slot),
        )


VALUES = ("quantity", "unit_price", "amount")


@dataclass
class LineItem:
    """One cost line: amount = quantity * unit price.

    Computed Line Items keep `label` None and are labelled by their kind in the
    output language. Material Line Items reference their Material by
    `material_id`, which keeps it from being deleted, and keep a copy of it in
    `material`; their unit is g, ml or pcs. A `measured` one follows the Material used
    input, whose length (mm) it keeps, and the Slots it was attributed through
    (`slots`); split across several Materials, `share` is its estimated share of
    the measured total. A Dose's Line Item references it by `dose_id` and keeps
    where its amount came from in `dose_source`. A Line Item copied from a Line
    Item Template keeps only `template_id` as its origin and the template's `basis`;
    with running hours Coin-op computes its quantity. Quantity, unit price and
    amount are what counts; once the user overrides a computed one, `computed`
    keeps what Coin-op computed.
    """

    id: str
    kind: LineItemKind
    quantity: float | None
    unit: str
    unit_price: float
    amount: float
    label: str | None = None
    material_id: str | None = None
    material: MaterialCopy | None = None
    measured: bool = False
    length: float | None = None
    slots: list[SlotReport] = field(default_factory=list)
    share: float | None = None
    template_id: str | None = None
    basis: QuantityBasis | None = None
    dose_id: str | None = None
    dose_source: DoseSource | None = None
    method: ConsumptionMethod | None = None
    segments: list[PriceSegment] = field(default_factory=list)
    computed: dict[str, float | None] | None = None
    unknown: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def is_computed(self) -> bool:
        """Coin-op computes its values, live while the Run is open."""
        return (
            (
                self.kind in CONSUMED_KINDS
                and self.method is not ConsumptionMethod.ENTERED
            )
            or self.measured
            or self.basis is QuantityBasis.RUNNING_HOURS
            or self.dose_source is not None
        )

    @property
    def from_defaults(self) -> bool:
        """Its Water or Dose quantity is a default for a whole Run, not what was
        measured; Program-default electricity doesn't count."""
        if self.method is ConsumptionMethod.PROGRAM_DEFAULT:
            return self.kind is LineItemKind.WATER and self.quantity is not None
        return self.dose_source in (DoseSource.PROGRAM_DEFAULT, DoseSource.DEFAULT_ROW)

    @property
    def grams(self) -> float:
        """How much Material it counts for; millilitres weigh their density, pieces nothing."""
        if (
            self.kind is not LineItemKind.MATERIAL
            or not self.quantity
            or self.unit == "pcs"
        ):
            return 0.0
        if self.unit == "ml" and self.material is not None:
            return self.quantity * (self.material.density or 0.0)
        return self.quantity

    @property
    def negative_prices(self) -> bool:
        """Only Other Line Items record discounts and refunds."""
        return self.kind is LineItemKind.OTHER

    def values(self) -> dict[str, float | None]:
        return {name: getattr(self, name) for name in VALUES}

    def override(self, values: dict[str, float | None]) -> None:
        """Take the user's quantity, unit price and/or amount.

        An amount back-computes the unit price; with an empty or zero quantity
        that amount stands.
        """
        if self.is_computed and self.computed is None:
            self.computed = self.values()
        for name, value in values.items():
            setattr(self, name, value)
        if "amount" not in values:
            self.amount = (self.quantity or 0.0) * self.unit_price
        elif self.quantity:
            self.unit_price = self.amount / self.quantity

    def recompute(self, quantity: float) -> None:
        """A new computed quantity at the computed unit price; overrides still count."""
        unit_price = (self.computed or self.values())["unit_price"] or 0.0
        values: dict[str, float | None] = {
            "quantity": quantity,
            "unit_price": unit_price,
            "amount": quantity * unit_price,
        }
        if self.computed is None:
            for name, value in values.items():
                setattr(self, name, value)
        else:
            self.computed = values

    def reset(self) -> None:
        """Back to the computed values."""
        for name, value in (self.computed or {}).items():
            setattr(self, name, value)
        self.computed = None

    def as_dict(self) -> dict[str, Any]:
        # Only a Dose's Line Item has the Dose fields, so others keep their shape.
        dose = (
            {}
            if self.dose_id is None
            else {"dose_id": self.dose_id, "dose_source": self.dose_source}
        )
        return self.unknown | {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "material_id": self.material_id,
            "material": None if self.material is None else self.material.as_dict(),
            "measured": self.measured,
            "length": self.length,
            "slots": [slot.as_dict() for slot in self.slots],
            "share": self.share,
            "template_id": self.template_id,
            "basis": self.basis,
            **dose,
            "quantity": self.quantity,
            "unit": self.unit,
            "unit_price": self.unit_price,
            "amount": self.amount,
            "method": self.method,
            "segments": [segment.as_dict() for segment in self.segments],
            "computed": self.computed,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LineItem:
        return cls(
            id=data["id"],
            kind=LineItemKind(data["kind"]),
            label=data["label"],
            material_id=data.get("material_id"),
            material=None
            if (material := data.get("material")) is None
            else MaterialCopy.from_dict(material),
            measured=data.get("measured", False),
            length=data.get("length"),
            slots=[SlotReport.from_dict(slot) for slot in data.get("slots", [])],
            share=data.get("share"),
            template_id=data.get("template_id"),
            basis=None if data.get("basis") is None else QuantityBasis(data["basis"]),
            dose_id=data.get("dose_id"),
            dose_source=None
            if data.get("dose_source") is None
            else DoseSource(data["dose_source"]),
            quantity=data["quantity"],
            unit=data["unit"],
            unit_price=data["unit_price"],
            amount=data["amount"],
            method=None
            if data["method"] is None
            else ConsumptionMethod(data["method"]),
            segments=[PriceSegment.from_dict(s) for s in data["segments"]],
            computed=data.get("computed"),
            unknown=unknown_fields(cls, data),
        )


class ImageKind(StrEnum):
    """In Cover Image order: Thumbnail, Snapshot, then uploads by time."""

    THUMBNAIL = "thumbnail"
    SNAPSHOT = "snapshot"
    UPLOAD = "upload"


@dataclass
class RunImage:
    """A stored image of a Run; its files are named after `id`, which never changes."""

    id: str
    kind: ImageKind
    created: datetime
    unknown: dict[str, Any] = field(default_factory=dict, repr=False)

    def as_dict(self) -> dict[str, Any]:
        return self.unknown | {
            "id": self.id,
            "kind": self.kind,
            "created": _iso(self.created),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunImage:
        return cls(
            id=data["id"],
            kind=ImageKind(data["kind"]),
            created=_time(data["created"]),
            unknown=unknown_fields(cls, data),
        )


@dataclass
class Pause:
    start: datetime
    end: datetime | None = None


class ExpectedEnergyForm(StrEnum):
    """What the Expected energy input reports: the energy still to come, or the
    Run's total, of which the rest is what isn't measured yet."""

    REMAINING = "remaining"
    TOTAL = "total"


class ProjectedPart(StrEnum):
    """What a Projected Total's rest can come from."""

    ELECTRICITY = "electricity"
    WATER = "water"
    MATERIAL = "material"
    DRYING = "drying"
    RUNNING_HOURS = "running_hours"

    @classmethod
    def in_order(cls, parts: Container[ProjectedPart]) -> list[ProjectedPart]:
        return [part for part in cls if part in parts]


@dataclass(frozen=True)
class Projection:
    """An open Run's rest still to come, unrounded, by what it comes from, and its
    expected end; recomputed live and never stored (ADR 0002)."""

    rests: dict[ProjectedPart, float]
    ends_at: datetime | None
    # The parts that apply but can't be projected yet, such as drying before its
    # power is learned.
    pending: frozenset[ProjectedPart] = frozenset()
    # Whether a rest comes from the Previous Run of the job the Run repeats.
    from_previous: bool = False


@dataclass
class Run:
    """One working cycle of a Device.

    Open while `ended` is None; ended but not `finalised` while its last values
    are still awaited; frozen once finalised. `end_reconstructed` marks an end
    Coin-op only learnt about after the Status input or Coin-op itself was away;
    `start_reconstructed` a start found in recorder history for an end reported
    without an open Run.
    `job_name` is the job the Device reported, kept apart from the editable name;
    `resumed_job_name` the other name it reported for that job once resumed;
    `program` the Program it ran, which the name follows until the user renames it;
    `last_seen` is the last time the Status input was seen running during the
    open Run.
    `timelines` are what it follows for each consumed quantity, by its Line Item
    kind. `average_powers` are the (since, running W, paused W) its electricity
    estimate used. `usage` is what
    the Material used input last reported during the Run: its measured total.
    `loaded_slots` is the timeline of the Slot it printed from, kept until
    finalised; `stocks` what each Dose's stock input reported, by Dose id, too.
    `measured_doses` are the Doses whose stock input measured the Run (nothing used
    included), kept from finalisation on for a Program correction.
    `dried` is whether any drying unit dried during the Run, None while unknown, as
    for a Run stored before it was kept.
    `cover_id` is the image the user picked as Cover Image. `projection` is the
    open Run's Projected Total as last refreshed, never stored.
    """

    id: str
    device_id: str
    device_name: str
    started: datetime
    line_items: list[LineItem]
    name: str | None = None
    job_name: str | None = None
    resumed_job_name: str | None = None
    program: str | None = None
    last_seen: datetime | None = None
    ended: datetime | None = None
    outcome: Outcome | None = None
    end_reconstructed: bool = False
    start_reconstructed: bool = False
    finalised: bool = False
    pauses: list[Pause] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    part_count: int | None = 1
    note: str | None = None
    tags: list[str] = field(default_factory=list)
    timelines: dict[str, Timeline] = field(default_factory=dict)
    average_powers: list[tuple[datetime, float | None, float | None]] = field(
        default_factory=list
    )
    images: list[RunImage] = field(default_factory=list)
    usage: Usage | None = None
    loaded_slots: list[LoadedSlot] = field(default_factory=list)
    stocks: dict[str, Stock] = field(default_factory=dict)
    measured_doses: list[str] = field(default_factory=list)
    dried: bool | None = None
    cover_id: str | None = None
    projection: Projection | None = field(default=None, compare=False, repr=False)
    unknown: dict[str, Any] = field(default_factory=dict, repr=False)

    def follow_program(self, program: str | None) -> None:
        if self.name in (None, self.program):
            self.name = program
        self.program = program

    @property
    def paused(self) -> bool:
        return bool(self.pauses) and self.pauses[-1].end is None

    def locked(self, item: LineItem) -> bool:
        """Computed values update live until the Run is final; then they are the user's."""
        return not self.finalised and item.is_computed

    def deletable(self, item: LineItem) -> bool:
        """A Run keeps the Electricity and Water Line Items Coin-op computed,
        overridden down to 0 at most; one entered by hand can go."""
        kept = item.kind in CONSUMED_KINDS and item.is_computed
        return not kept and not self.locked(item)

    def drop_fixed_flags(self) -> None:
        """Drops the Flags the user's corrections fixed; the others wait for "Mark as checked"."""
        items = [i for i in self.line_items if i.kind is LineItemKind.MATERIAL]
        fixed: dict[str, bool] = {
            Flag.USAGE_MISSING: all(
                i.quantity is not None or i.length is not None for i in items
            ),
            Flag.MATERIAL_MISSING: all(i.material_id is not None for i in items),
            Flag.DEFAULT_MISSING: all(
                i.quantity is not None
                for i in self.line_items
                if i.kind in CONSUMED_KINDS
            ),
        }
        self.flags = [flag for flag in self.flags if not fixed.get(flag, False)]

    @property
    def images_in_order(self) -> list[RunImage]:
        order = list(ImageKind)
        return sorted(
            self.images, key=lambda image: (order.index(image.kind), image.created)
        )

    def cover(self, preferred: ImageKind = ImageKind.THUMBNAIL) -> RunImage | None:
        """The picked image, else the newest of the `preferred` kind, else the first
        in order of the kind nearest it; a deleted pick falls back."""
        picked = (image for image in self.images if image.id == self.cover_id)
        order = list(ImageKind)
        ordered = self.images_in_order
        of_kind = [image for image in ordered if image.kind is preferred]
        return (
            next(picked, None)
            or next(reversed(of_kind), None)
            or min(
                ordered,
                key=lambda image: abs(order.index(image.kind) - order.index(preferred)),
                default=None,
            )
        )

    def as_dict(self) -> dict[str, Any]:
        # A Run stored without timelines (by an older or newer minor version) keeps that shape.
        timelines = {
            kind: timeline.as_dict() for kind, timeline in self.timelines.items()
        }
        return self.unknown | {
            "id": self.id,
            "device_id": self.device_id,
            "device_name": self.device_name,
            "name": self.name,
            "job_name": self.job_name,
            **(
                {"resumed_job_name": self.resumed_job_name}
                if self.resumed_job_name is not None
                else {}
            ),
            # Only Runs of Device Types with Programs have one.
            **({"program": self.program} if self.program is not None else {}),
            "started": _iso(self.started),
            "last_seen": _iso(self.last_seen),
            "ended": _iso(self.ended),
            "outcome": self.outcome,
            "end_reconstructed": self.end_reconstructed,
            "start_reconstructed": self.start_reconstructed,
            "finalised": self.finalised,
            "pauses": [
                {"start": _iso(pause.start), "end": _iso(pause.end)}
                for pause in self.pauses
            ],
            "flags": list(self.flags),
            "part_count": self.part_count,
            "note": self.note,
            "tags": list(self.tags),
            **({"timelines": timelines} if timelines else {}),
            "average_powers": [
                [_iso(at), running, paused]
                for at, running, paused in self.average_powers
            ],
            "usage": None if self.usage is None else self.usage.as_dict(),
            "loaded_slots": [loaded.as_dict() for loaded in self.loaded_slots],
            **(
                {"stocks": {id_: s.as_dict() for id_, s in self.stocks.items()}}
                if self.stocks
                else {}
            ),
            **(
                {"measured_doses": list(self.measured_doses)}
                if self.measured_doses
                else {}
            ),
            "line_items": [item.as_dict() for item in self.line_items],
            "images": [image.as_dict() for image in self.images],
            "dried": self.dried,
            "cover_id": self.cover_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Run:
        return cls(
            id=data["id"],
            device_id=data["device_id"],
            device_name=data["device_name"],
            name=data["name"],
            job_name=data.get("job_name"),
            resumed_job_name=data.get("resumed_job_name"),
            program=data.get("program"),
            started=_time(data["started"]),
            last_seen=_time(data.get("last_seen")),
            ended=_time(data["ended"]),
            outcome=None if data["outcome"] is None else Outcome(data["outcome"]),
            end_reconstructed=data.get("end_reconstructed", False),
            start_reconstructed=data.get("start_reconstructed", False),
            finalised=data["finalised"],
            pauses=[Pause(_time(p["start"]), _time(p["end"])) for p in data["pauses"]],
            flags=list(data["flags"]),
            part_count=data["part_count"],
            note=data.get("note"),
            tags=list(data.get("tags", [])),
            timelines={
                kind: Timeline.from_dict(timeline)
                for kind, timeline in data.get("timelines", {}).items()
            },
            average_powers=[
                (_time(at), running, paused)
                for at, running, paused in data.get("average_powers", [])
            ],
            usage=None
            if (usage := data.get("usage")) is None
            else Usage.from_dict(usage),
            loaded_slots=[
                LoadedSlot.from_dict(loaded) for loaded in data.get("loaded_slots", [])
            ],
            stocks={
                id_: Stock.from_dict(stock)
                for id_, stock in data.get("stocks", {}).items()
            },
            measured_doses=list(data.get("measured_doses", [])),
            line_items=[LineItem.from_dict(item) for item in data["line_items"]],
            images=[RunImage.from_dict(image) for image in data.get("images", [])],
            dried=data.get("dried"),
            cover_id=data.get("cover_id"),
            unknown=unknown_fields(cls, data),
        )
