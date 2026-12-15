import { describe, expect, it } from "vitest";
import { WsError, recorded, recordedBackend } from "./fake-hass";
import { back, click, fill, mountPanel, query, queryAll, settle, text } from "./render";

const SUBSCRIBE = "coinop/runs/subscribe";
const RUNS = { path: "/runs" };
const [started] = recorded.changes;

const names = (panel: Element) => queryAll(panel, ".tile .strong").map(text);
const pick = (panel: Element, name: string) =>
  query(
    queryAll(panel, ".pick-tile").find((tile) => text(query(tile, ".strong")) === name) ?? panel,
    "input.pick",
  );
const basket = (panel: Element) => text(query(panel, ".basket"));
const url = () => location.pathname + location.search;
/** Kobra's "Vase" and the washing machine's Runs, two of them "Cotton 60°". */
const washing = () =>
  recordedBackend()
    .subscription(SUBSCRIBE, () => [{ runs: recorded.programs.runs }])
    .reply("coinop/devices/list", () => ({ devices: [...recorded.devices, recorded.washer] }));
const choose = (panel: Element, select: HTMLElement, label: string) =>
  fill(
    panel,
    select,
    [...(select as HTMLSelectElement).options].find((option) => text(option) === label)?.value ??
      `no option ${label}`,
  );

describe("Runs tab", () => {
  it("opens from the toolbar with every Run, its filters and no tiles or charts", async () => {
    const panel = await mountPanel(recordedBackend());

    await click(panel, query(panel, `a.tab[href="/coinop/runs"]`));

    expect(url()).toBe("/coinop/runs");
    expect(query(panel, "a.tab.on").title).toBe("Runs");
    expect(text(query(panel, ".page-title"))).toBe("Runs");
    expect(text(query(panel, "coinop-run-list .head .muted"))).toBe("3 Runs · €1.23");
    expect(names(panel)).toEqual(["Untitled Run", "Helmet", "Benchy"]);
    expect(queryAll(panel, ".name-filter, ha-button.manual-run")).toHaveLength(2);
    expect(queryAll(panel, ".stat, .charts")).toEqual([]);
  });

  it("is a tab of its own on a phone", async () => {
    const panel = await mountPanel(recordedBackend({ language: "de" }), { narrow: true });

    await click(panel, query(panel, `a.tab[href="/coinop/runs"]`));

    expect(text(query(panel, "a.tab.on"))).toBe("Läufe");
    expect(names(panel)).toHaveLength(3);
  });

  it("reads its filter from the URL", async () => {
    const panel = await mountPanel(recordedBackend(), {
      path: "/runs?outcome=failed_cancelled&tag=Gift&tag=Cosplay+helmet&untagged=1",
    });

    expect(names(panel)).toEqual(["Untitled Run", "Helmet"]);
    expect((query(panel, ".outcome-filter") as HTMLSelectElement).value).toBe("failed_cancelled");
    expect(text(query(panel, ".tag-filter summary"))).toBe("No tag, Cosplay helmet, Gift");
  });

  it("reads excluded Tags from the URL and writes them back", async () => {
    const panel = await mountPanel(recordedBackend(), {
      path: "/runs?tag=Gift&not_tag=Cosplay+helmet&sort=name&order=asc",
    });

    expect(names(panel)).toEqual(["Benchy"]);
    await fill(panel, query(panel, ".outcome-filter"), "completed");
    expect(url()).toBe(
      "/coinop/runs?outcome=completed&tag=Gift&not_tag=Cosplay+helmet&sort=name&order=asc",
    );
  });

  it("writes each filter change to the URL, and back and forward step through them", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);

    await fill(panel, query(panel, ".outcome-filter"), "failed");
    expect(url()).toBe("/coinop/runs?outcome=failed");
    await fill(panel, query(panel, ".flagged-filter input"), "on");
    expect(url()).toBe("/coinop/runs?outcome=failed&flagged=1");
    expect(names(panel)).toEqual(["Helmet"]);

    await back(panel);
    expect(url()).toBe("/coinop/runs?outcome=failed");
    expect(names(panel)).toEqual(["Helmet"]);
    expect((query(panel, ".flagged-filter input") as HTMLInputElement).checked).toBe(false);
    await back(panel);
    expect(url()).toBe("/coinop/runs");
    expect(names(panel)).toHaveLength(3);
  });

  it("keeps a name being typed as one step back", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);
    const length = history.length;

    await fill(panel, query(panel, ".name-filter"), "h");
    await fill(panel, query(panel, ".name-filter"), "he");
    await fill(panel, query(panel, ".name-filter"), "hel");

    expect(url()).toBe("/coinop/runs?q=hel");
    expect(history.length).toBe(length + 1);
  });
});

describe("Runs tab filters", () => {
  it("find Runs by name, Device, month, Outcome and Flags, all at once", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);

    await fill(panel, query(panel, ".name-filter"), "hel");
    expect(names(panel)).toEqual(["Helmet"]);
    await fill(panel, query(panel, ".name-filter"), "");

    await fill(panel, query(panel, ".outcome-filter"), "completed");
    expect(names(panel)).toEqual(["Benchy"]);
    await fill(panel, query(panel, ".device-filter"), "device-mini");
    expect(text(panel)).toContain("No Runs match the filters.");
    await fill(panel, query(panel, ".outcome-filter"), "");
    expect(names(panel)).toEqual(["Untitled Run"]);
    await fill(panel, query(panel, ".device-filter"), "");

    await fill(panel, query(panel, ".flagged-filter input"), "on");
    expect(names(panel)).toEqual(["Helmet"]);
    await fill(panel, query(panel, ".flagged-filter input"), "off");

    // Every Run is from January: a month filter would choose nothing.
    expect(queryAll(panel, ".month-filter")).toHaveLength(0);
  });

  it("find washing machine Runs by Program, or those without one", async () => {
    const panel = await mountPanel(washing(), RUNS);
    const program = query(panel, ".program-filter") as HTMLSelectElement;

    expect([...program.options].map(text)).toEqual([
      "All Programs",
      "Cotton 60°",
      "Eco 40-60",
      "No Program",
    ]);
    await choose(panel, program, "Cotton 60°");
    expect(url()).toBe("/coinop/runs?program=Cotton+60%C2%B0");
    expect(names(panel)).toEqual(["Cotton 60°", "Cotton 60°"]);
    await choose(panel, query(panel, ".program-filter"), "No Program");
    expect(url()).toBe("/coinop/runs?no_program=1");
    expect(names(panel)).toEqual(["Untitled Run"]);
    await choose(panel, query(panel, ".program-filter"), "All Programs");
    expect(names(panel)).toHaveLength(5);
  });

  it("reads the Program filter from the URL", async () => {
    const panel = await mountPanel(washing(), { path: "/runs?program=Eco+40-60" });

    expect(names(panel)).toEqual(["Eco 40-60"]);
    const program = query(panel, ".program-filter") as HTMLSelectElement;
    expect(program.selectedOptions[0] && text(program.selectedOptions[0])).toBe("Eco 40-60");
  });

  it("offers no Program filter without a Device that records Programs", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);

    expect(queryAll(panel, ".program-filter")).toEqual([]);
  });

  it("offers the Runs in progress as an Outcome", async () => {
    const backend = recordedBackend();
    const panel = await mountPanel(backend, RUNS);
    backend.push(SUBSCRIBE, started);
    await settle(panel);

    await fill(panel, query(panel, ".outcome-filter"), "open");

    expect(names(panel)).toEqual(["Untitled Run"]);
  });
});

describe("Selection basket", () => {
  it("collects selected final Runs with their names and total", async () => {
    const backend = recordedBackend();
    const panel = await mountPanel(backend, RUNS);
    backend.push(SUBSCRIBE, started);
    await settle(panel);
    expect(queryAll(panel, ".basket")).toHaveLength(0);

    await click(panel, pick(panel, "Helmet"));
    await click(panel, pick(panel, "Benchy"));

    expect(basket(panel)).toBe(
      "2 Runs €1.16 Benchy, Helmet Cost Statement… Tags… Merge Clear Delete",
    );
    expect(queryAll(panel, ".pick-tile.selected")).toHaveLength(2);
    // The open Run can't be selected.
    expect(queryAll(panel, "input.pick")).toHaveLength(3);

    await click(panel, query(panel, ".basket .clear"));
    expect(queryAll(panel, ".basket")).toHaveLength(0);
  });

  it("selects all ended Runs the filter shows, and clears them again", async () => {
    const panel = await mountPanel(recordedBackend(), {
      path: "/runs?outcome=failed_cancelled",
    });

    await click(panel, query(panel, ".select-all"));
    expect(basket(panel)).toMatch(/^2 Runs €0.37 Helmet, Untitled Run/);

    await fill(panel, query(panel, ".outcome-filter"), "");
    await click(panel, query(panel, ".select-all"));
    expect(basket(panel)).toMatch(/^3 Runs €1.23 Benchy, Helmet, Untitled Run/);

    await click(panel, query(panel, ".select-all"));
    expect(queryAll(panel, ".basket")).toHaveLength(0);
  });

  it("keeps filter and selection while a Run page is open", async () => {
    const backend = recordedBackend();
    const panel = await mountPanel(backend, RUNS);
    backend.push(SUBSCRIBE, started);
    await fill(panel, query(panel, ".name-filter"), "e");
    await click(panel, pick(panel, "Helmet"));

    // A Run still going can't be picked, so it opens even while Runs are picked.
    await click(panel, query(panel, ".tile[href='/coinop/run/print-live']"));
    expect(queryAll(panel, ".basket")).toHaveLength(0);
    expect(query(panel, "a.tab.on").title).toBe("Runs");
    expect(text(query(panel, ".title"))).toBe("Coin-op › Runs › Untitled Run");
    await click(panel, query(panel, ".title a.runs-link"));

    expect(location.pathname + location.search).toBe("/coinop/runs?q=e");
    expect((query(panel, ".name-filter") as HTMLInputElement).value).toBe("e");
    expect(basket(panel)).toMatch(/^1 Run €0.30 Helmet/);
  });

  it("deletes the selection after confirming what the sensor totals lose", async () => {
    const backend = recordedBackend()
      .reply("coinop/runs/delete_preview", () => recorded.deletePreview)
      .reply("coinop/runs/delete", () => recorded.deletePreview);
    const panel = await mountPanel(backend, RUNS);
    await click(panel, pick(panel, "Helmet"));
    await click(panel, pick(panel, "Benchy"));

    await click(panel, query(panel, ".basket .delete"));
    expect(backend.sent("coinop/runs/delete_preview")).toEqual([
      { type: "coinop/runs/delete_preview", run_ids: ["benchy", "helmet"] },
    ]);
    expect(text(query(panel, ".dialog"))).toBe(
      "Delete 2 Runs? The sensor totals drop at once by: Total cost €0.30 Energy in Runs 1.08 kWh " +
        "Material used 0 g Runs 1 Flagged Runs 1 Sensor history is not rewritten. " +
        "This cannot be undone. Cancel Delete",
    );
    await click(panel, query(panel, ".dialog .cancel"));
    expect(backend.sent("coinop/runs/delete")).toEqual([]);

    await click(panel, query(panel, ".basket .delete"));
    await click(panel, query(panel, ".dialog .confirm"));

    expect(backend.sent("coinop/runs/delete")).toEqual([
      { type: "coinop/runs/delete", run_ids: ["benchy", "helmet"] },
    ]);
    expect(queryAll(panel, ".dialog, .basket")).toHaveLength(0);
  });

  it("says when the selection can't be deleted", async () => {
    const backend = recordedBackend().reply("coinop/runs/delete_preview", () => {
      throw new WsError("not_allowed");
    });
    const panel = await mountPanel(backend, RUNS);
    await click(panel, pick(panel, "Helmet"));

    await click(panel, query(panel, ".basket .delete"));

    expect(basket(panel)).toContain("The selected Runs could not be deleted.");
  });

  it("merges adjacent Runs of one Device after previewing the merged Run", async () => {
    const backend = recordedBackend()
      .reply("coinop/runs/merge_preview", () => recorded.mergePreview)
      .reply("coinop/runs/merge", () => recorded.merge);
    const panel = await mountPanel(backend, RUNS);
    await click(panel, pick(panel, "Helmet"));
    await click(panel, pick(panel, "Benchy"));

    await click(panel, query(panel, ".basket .merge"));
    expect(backend.sent("coinop/runs/merge_preview")).toEqual([
      { type: "coinop/runs/merge_preview", run_ids: ["benchy", "helmet"] },
    ]);
    expect(text(query(panel, ".dialog"))).toBe(
      "Merge 2 Runs? They become one Run, “Benchy”: Started Jan 12, 2026, 10:00 AM " +
        "Ended Jan 13, 2026, 7:00 PM Running time 10 h 15 min Outcome Failed Total cost €0.85 " +
        "Material used 0 g The other Runs are deleted. This cannot be undone. Cancel Merge",
    );
    await click(panel, query(panel, ".dialog .cancel"));
    expect(backend.sent("coinop/runs/merge")).toEqual([]);

    await click(panel, query(panel, ".basket .merge"));
    await click(panel, query(panel, ".dialog .confirm"));

    expect(backend.sent("coinop/runs/merge")).toEqual([
      { type: "coinop/runs/merge", run_ids: ["benchy", "helmet"] },
    ]);
    expect(queryAll(panel, ".dialog, .basket")).toHaveLength(0);
  });

  it("merges only two or more adjacent Runs of one Device", async () => {
    const backend = recordedBackend();
    const panel = await mountPanel(backend, RUNS);
    const mergeable = () => !(query(panel, ".basket .merge") as HTMLButtonElement).disabled;

    await click(panel, pick(panel, "Benchy"));
    expect(mergeable()).toBe(false);
    await click(panel, pick(panel, "Untitled Run"));
    // The Untitled Run is the other Device's.
    expect(mergeable()).toBe(false);
    await click(panel, pick(panel, "Untitled Run"));
    await click(panel, pick(panel, "Helmet"));
    expect(mergeable()).toBe(true);

    for (const change of recorded.changes) backend.push(SUBSCRIBE, change);
    await settle(panel);
    await click(panel, query(panel, ".basket .clear"));
    await click(panel, pick(panel, "Benchy"));
    await click(panel, query(panel, "[data-pick=print-live] input.pick"));
    // Helmet lies between Benchy and the Kobra's ended live Run.
    expect(basket(panel)).toMatch(/^2 Runs/);
    expect(mergeable()).toBe(false);
    await click(panel, pick(panel, "Helmet"));
    expect(mergeable()).toBe(true);
  });

  it("says when the selection can't be merged", async () => {
    const backend = recordedBackend().reply("coinop/runs/merge_preview", () => {
      throw new WsError("not_allowed");
    });
    const panel = await mountPanel(backend, RUNS);
    await click(panel, pick(panel, "Helmet"));
    await click(panel, pick(panel, "Benchy"));

    await click(panel, query(panel, ".basket .merge"));

    expect(queryAll(panel, ".dialog")).toHaveLength(0);
    expect(basket(panel)).toContain("The selected Runs could not be merged.");
  });
});
