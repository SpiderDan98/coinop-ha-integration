# Runs can be merged, but not split

A single job is sometimes recorded as several Runs: split after a pause or a lost connection, or by an earlier Coin-op version. The user can merge two or more of them (`coinop/runs/merge`, previewed by `coinop/runs/merge_preview`). They must be of one Device, all final, and adjacent: no other Run of that Device starts between the earliest and the latest of them.

The earliest Run survives with its id, name, job name and Program; the others are deleted like `coinop/runs/delete` deletes Runs, and their images move to it. Start and `start_reconstructed` come from the first Run; end, `end_reconstructed` and Outcome from the last. Each gap between them becomes a Pause. Pauses, Tags, Images and Flags are unioned, Notes joined in time order, the first picked Cover Image kept, and the Part Count is the highest, not the sum.

A merge combines the Runs' frozen values and recalculates nothing (ADR 0002):

- Electricity and Water are summed per kind, their price segments concatenated, their unit price what the sum was charged at. Energy used during a gap is not recovered.
- Measured Material comes from the last Run only, per Slot too: the Material used input reports the job's running total, so summing would count the part before the split twice.
- A Line Item Template's Line Item is kept once; every other Line Item (manual ones, Doses) is kept.
- User overrides are carried over: the `computed` values of summed Line Items are summed as well.

Splitting a Run stays out.

## Why

- Merging only adds up what each Run already froze, so a Cost Statement of the merged Run equals the sum of the old ones, apart from the Material that was counted twice.
- A split would have to divide electricity and Material between the parts, which nothing measured; any division would be a guess booked as a cost.
- Recomputing the merged span from recorder history would not be repeatable (ADR 0002) and would miss whatever history has already purged.

## Consequences

- Device totals after a merge equal those before, minus the double-counted Material and one Run per absorbed Run. The surviving Run is announced as updated, the others as deleted.
- A merged Run can carry several Thumbnails or Snapshots, and more uploads than a single Run may take.
