# A Run can be created at its end when its start was never reported

A Run used to open only when the Status input reported a value from the `running` mapping. Now an end reported live while no Run is open (a value from the `finished`, `cancelled` or `fault` mapping) creates the Run after the fact. Its end is when the end was reported. Its start comes from recorder history, from the first of these the Device has: the last change of the Job input to the job name reported at the end, the last rise of the Progress input from 0 or no value to above 0, or the start of the electricity meter's last uninterrupted stretch of consumption. A change only counts after the previous Run's end. A stretch of the meter whose beginning history doesn't show, such as standby since the previous Run, gives no start. The Run is costed like a Run made by hand, gets a Snapshot and the Thumbnail as at a normal end, fires `ended`, and is marked `start_reconstructed`.

## Why

- Some integrations skip the running value. After the Anycubic integration came back from `unavailable` via `unknown`, it fired no `started` event for the next print, only `finished` at its end. Dropping that end loses the whole print.
- It works for every Device Type and only through Device Inputs, never through a particular integration (ADR 0004).
- A guessed start would book costs for a time nothing ran. Without a signal in history, no Run is created and Coin-op logs why. That rules out phantom Runs, at the price of losing a Run history can't place.

## Consequences

- Only a live report creates a Run. The state Coin-op reads when it starts or is reconfigured never does, and neither does Home Assistant's `restored` placeholder giving way to the integration's first state: an event entity keeps its last `finished` across restarts, and an appliance's Status may show `finished` for hours.
- Only an end reported anew counts: an event fired again, or a Status value that differs from the last one with a value. A Status sensor that shows the same end value again after it lost its value creates nothing. If Coin-op starts while the Status input has no value, its last report is recalled from recorder history.
- The end must be later than the Device's previous Run's end, and no Run of the Device may overlap the span. A Run made by hand for the same print is never doubled.
- Without a previous Run, history is searched at most `START_SEARCH` (7 days) back.
- An energy meter counts while its reading moves, small dips included (ADR 0006). A wait of 15 minutes or longer between two of its readings is a standstill and ends the stretch, so a meter that counts in coarse steps needs a few watts per step to keep a stretch going. A power input counts while above 0.
- The Run is final at once (ADR 0002): electricity and water from history where it covers the Run, otherwise from the Program Defaults or the average running power; Doses from its Program's row; the measured Material only if the Material used input's current report is valid and the Run's own.
- `start_reconstructed` is stored next to `end_reconstructed`; Runs stored before load with it false. The Run's dialog in the panel shows both.
