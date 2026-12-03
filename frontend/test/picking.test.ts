import { beforeEach, describe, expect, it } from "vitest";
import { recorded, recordedBackend } from "./fake-hass";
import { click, iconButton, mountPanel, query, queryAll, settle, text } from "./render";

const RUNS = { path: "/runs" };
const SUBSCRIBE = "coinop/runs/subscribe";
const [started] = recorded.changes;

const tile = (panel: Element, name: string) => {
  const found = queryAll(panel, ".pick-tile").find(
    (candidate) => text(query(candidate, ".strong")) === name,
  );
  if (!found) throw new Error(`no tile ${name}`);
  return found;
};
const link = (panel: Element, name: string) => query(tile(panel, name), "a.tile");
const box = (panel: Element, name: string) => query(tile(panel, name), "input.pick");
const row = (panel: Element, name: string) => {
  const found = queryAll(panel, "tr.run").find((candidate) =>
    text(query(candidate, ".name")).startsWith(name),
  );
  if (!found) throw new Error(`no row ${name}`);
  return found;
};
const picked = (panel: Element) =>
  queryAll(panel, ".pick-tile.selected, tr.run.selected").map((picked) =>
    text(query(picked, ".strong")),
  );
const path = () => location.pathname;

/** A click as the user makes it, with the modifier keys given. */
async function clickWith(panel: Element, element: HTMLElement, keys: MouseEventInit = {}) {
  const event = new MouseEvent("click", {
    bubbles: true,
    composed: true,
    cancelable: true,
    ...keys,
  });
  element.dispatchEvent(event);
  await settle(panel);
  return event;
}

/** Touch held on the element for `ms`, then lifted where it began. */
async function press(panel: Element, element: HTMLElement, ms: number) {
  const touch = {
    bubbles: true,
    composed: true,
    cancelable: true,
    pointerType: "touch",
    isPrimary: true,
  };
  element.dispatchEvent(new PointerEvent("pointerdown", touch));
  await new Promise((resolve) => setTimeout(resolve, ms));
  element.dispatchEvent(new PointerEvent("pointerup", touch));
  const event = await clickWith(panel, element);
  return event;
}

/** "Run 01" to "Run 60", newest first, all ended. */
const sixtyRuns = () => {
  const [run] = recorded.snapshot.runs;
  if (!run) throw new Error("no recorded Run");
  const runs = Array.from({ length: 60 }, (_, index) => ({
    ...run,
    id: `run-${index + 1}`,
    name: `Run ${String(index + 1).padStart(2, "0")}`,
    started: new Date(Date.UTC(2026, 0, 1, 8, index)).toISOString(),
  }));
  return recordedBackend()
    .subscription(SUBSCRIBE, () => [{ runs }])
    .reply("coinop/aggregates/get", () => ({ groups: [] }));
};

beforeEach(() => localStorage.clear());

describe("Picking Runs", () => {
  it("picks a Run with a click on its tile once one is picked, until none is", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);

    await click(panel, box(panel, "Helmet"));
    await click(panel, link(panel, "Benchy"));
    expect(path()).toBe("/coinop/runs");
    expect(picked(panel)).toEqual(["Helmet", "Benchy"]);

    await click(panel, link(panel, "Benchy"));
    await click(panel, link(panel, "Helmet"));
    expect(picked(panel)).toEqual([]);

    await click(panel, link(panel, "Benchy"));
    expect(path()).toBe("/coinop/run/benchy");
  });

  it("opens Runs on click again after the selection is cleared", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);
    await click(panel, box(panel, "Helmet"));

    await click(panel, query(panel, ".basket .clear"));
    await click(panel, link(panel, "Benchy"));

    expect(path()).toBe("/coinop/run/benchy");
  });

  it("opens a Run that can't be picked while others are", async () => {
    const backend = recordedBackend();
    const panel = await mountPanel(backend, RUNS);
    backend.push(SUBSCRIBE, started);
    await settle(panel);
    await click(panel, box(panel, "Helmet"));

    await click(panel, query(panel, ".tile[href='/coinop/run/print-live']"));

    expect(path()).toBe("/coinop/run/print-live");
  });

  it("leaves a modified click on a tile to the browser while nothing is picked", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);

    const event = await clickWith(panel, link(panel, "Benchy"), { metaKey: true });

    expect(event.defaultPrevented).toBe(false);
    expect(picked(panel)).toEqual([]);
  });

  it("leaves Cmd/Ctrl+click on a tile to the browser while Runs are picked", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);
    await click(panel, box(panel, "Helmet"));

    const meta = await clickWith(panel, link(panel, "Benchy"), { metaKey: true });
    const ctrl = await clickWith(panel, link(panel, "Benchy"), { ctrlKey: true });

    // happy-dom follows the link in place; a browser opens it in a new tab.
    expect([meta.defaultPrevented, ctrl.defaultPrevented]).toEqual([false, false]);
    expect(picked(panel)).toEqual(["Helmet"]);
  });

  it("picks every Run from the last one picked to a Shift+clicked one, across pages", async () => {
    const panel = await mountPanel(sixtyRuns(), RUNS);

    await click(panel, box(panel, "Run 58"));
    await click(panel, iconButton(panel, "Next page"));
    await clickWith(panel, box(panel, "Run 30"), { shiftKey: true });

    expect(text(query(panel, ".basket .summary"))).toMatch(/^29 Runs/);
    await click(panel, iconButton(panel, "First page"));
    expect(picked(panel)).toHaveLength(23);
    expect(picked(panel)[0]).toBe("Run 58");
  });

  it("unpicks the range when the Shift+clicked Run was picked", async () => {
    const panel = await mountPanel(sixtyRuns(), RUNS);
    await click(panel, query(panel, ".select-all"));

    await click(panel, link(panel, "Run 59"));
    await clickWith(panel, link(panel, "Run 50"), { shiftKey: true });

    expect(text(query(panel, ".basket .summary"))).toMatch(/^50 Runs/);
    expect(picked(panel).slice(0, 3)).toEqual(["Run 60", "Run 49", "Run 48"]);
  });

  it("picks only the Shift+clicked Run with nothing picked before", async () => {
    const panel = await mountPanel(sixtyRuns(), RUNS);

    await clickWith(panel, box(panel, "Run 50"), { shiftKey: true });

    expect(picked(panel)).toEqual(["Run 50"]);
  });

  it("picks a Run with a long press, without opening it", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);

    const event = await press(panel, link(panel, "Helmet"), 600);

    expect(event.defaultPrevented).toBe(true);
    expect(path()).toBe("/coinop/runs");
    expect(picked(panel)).toEqual(["Helmet"]);
  });

  it("opens a Run on a short tap", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);

    await press(panel, link(panel, "Helmet"), 50);

    expect(path()).toBe("/coinop/run/helmet");
  });
});

describe("Picking Runs in the table", () => {
  it("picks a Run anywhere in its checkbox cell", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);
    await click(panel, query(panel, ".show-table"));

    await click(panel, query(row(panel, "Helmet"), ".pick-cell"));
    expect(picked(panel)).toEqual(["Helmet"]);

    await click(panel, query(row(panel, "Helmet"), ".pick-cell"));
    expect(picked(panel)).toEqual([]);
    expect(path()).toBe("/coinop/runs");
  });

  it("picks a Run with a click on its row or name once one is picked", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);
    await click(panel, query(panel, ".show-table"));
    await click(panel, query(row(panel, "Helmet"), "input.pick"));

    await click(panel, query(row(panel, "Benchy"), ".outcome"));
    await click(panel, query(row(panel, "Untitled Run"), ".name a"));

    expect(path()).toBe("/coinop/runs");
    expect(picked(panel)).toEqual(["Untitled Run", "Helmet", "Benchy"]);
  });

  it("leaves Cmd/Ctrl+click on a Run's name to the browser while Runs are picked", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);
    await click(panel, query(panel, ".show-table"));
    await click(panel, query(row(panel, "Helmet"), "input.pick"));

    const event = await clickWith(panel, query(row(panel, "Benchy"), ".name a"), {
      ctrlKey: true,
    });

    expect(event.defaultPrevented).toBe(false);
    expect(picked(panel)).toEqual(["Helmet"]);
  });

  it("picks a range with Shift+click on a row", async () => {
    const panel = await mountPanel(recordedBackend(), RUNS);
    await click(panel, query(panel, ".show-table"));
    await click(panel, query(row(panel, "Untitled Run"), "input.pick"));

    await clickWith(panel, query(row(panel, "Benchy"), ".outcome"), { shiftKey: true });

    expect(picked(panel)).toEqual(["Untitled Run", "Helmet", "Benchy"]);
  });
});
