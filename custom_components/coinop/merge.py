"""Merge: several ended Runs of one job combined into the earliest of them.

Only their frozen values are combined; nothing is recalculated (ADR 0002, 0011).
"""

from collections.abc import Iterable
from copy import deepcopy
from dataclasses import replace
from itertools import pairwise

from homeassistant.util.ulid import ulid_now

from .models import CONSUMED_KINDS, VALUES, LineItem, Pause, Run


def merge(runs: list[Run]) -> Run:
    """The merged Run, kept apart from `runs`, which stay as they are."""
    ordered = [deepcopy(run) for run in sorted(runs, key=lambda run: run.started)]
    first, last = ordered[0], ordered[-1]
    gaps = [
        Pause(before.ended, after.started)
        for before, after in pairwise(ordered)
        if before.ended is not None and before.ended < after.started
    ]
    return replace(
        first,
        ended=last.ended,
        end_reconstructed=last.end_reconstructed,
        outcome=last.outcome,
        last_seen=last.last_seen,
        usage=last.usage,
        dried=True if any(run.dried for run in ordered) else first.dried,
        measured_doses=_union(run.measured_doses for run in ordered),
        average_powers=[power for run in ordered for power in run.average_powers],
        pauses=sorted(
            [pause for run in ordered for pause in run.pauses] + gaps,
            key=lambda pause: pause.start,
        ),
        part_count=max(
            (run.part_count for run in ordered if run.part_count is not None),
            default=None,
        ),
        line_items=_line_items(ordered),
        flags=_union(run.flags for run in ordered),
        tags=_union(run.tags for run in ordered),
        note="\n\n".join(run.note for run in ordered if run.note) or None,
        images=[image for run in ordered for image in run.images],
        cover_id=next((run.cover_id for run in ordered if run.cover_id), None),
    )


def _union[T](lists: Iterable[list[T]]) -> list[T]:
    return list(dict.fromkeys(value for values in lists for value in values))


def _line_items(ordered: list[Run]) -> list[LineItem]:
    """Consumed quantities summed per kind; measured Material only from the last
    Run, as its Usage is the job's running total; a template's Line Item once."""
    items: list[LineItem] = []
    consumed: dict[str, list[LineItem]] = {}
    templates: set[str] = set()
    for run in ordered:
        for item in run.line_items:
            if item.kind in CONSUMED_KINDS:
                if item.kind not in consumed:
                    items.append(item)
                consumed.setdefault(item.kind, []).append(item)
            elif item.measured and run is not ordered[-1]:
                continue
            elif item.template_id is not None:
                if item.template_id not in templates:
                    templates.add(item.template_id)
                    items.append(item)
            else:
                items.append(item)
    for summed in consumed.values():
        _sum_into(summed[0], summed[1:])
    ids: set[str] = set()
    for item in items:
        if item.id in ids:
            item.id = ulid_now()
        ids.add(item.id)
    return items


def _sum_into(item: LineItem, others: list[LineItem]) -> None:
    summed = [item, *others]
    if any(part.computed is not None for part in summed):
        item.computed = _sum_values([part.computed or part.values() for part in summed])
    values = _sum_values([part.values() for part in summed])
    item.quantity, item.amount = values["quantity"], values["amount"] or 0.0
    item.unit_price = values["unit_price"] or item.unit_price
    item.segments = [segment for part in summed for segment in part.segments]


def _sum_values(values: list[dict[str, float | None]]) -> dict[str, float | None]:
    """Quantities and amounts summed; the unit price what the sum was charged at."""
    quantities = [v["quantity"] for v in values if v["quantity"] is not None]
    quantity = sum(quantities) if quantities else None
    amount = sum(v["amount"] or 0.0 for v in values)
    unit_price = amount / quantity if quantity else values[0]["unit_price"]
    return dict(zip(VALUES, (quantity, unit_price, amount), strict=True))
