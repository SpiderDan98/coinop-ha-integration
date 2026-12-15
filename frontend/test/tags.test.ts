import { describe, expect, it } from "vitest";
import type { Message } from "../src/hass";
import { WsError, recorded, recordedBackend } from "./fake-hass";
import { click, fill, iconButton, mountPanel, query, queryAll, settle, text } from "./render";

const chips = (root: Element) => queryAll(root, ".tag-chip .tag-name").map(text);
const button = (root: Element, label: string) => {
  const found = queryAll(root, "ha-button, ha-icon-button, button").find(
    (candidate) => text(candidate) === label || (candidate as { label?: string }).label === label,
  );
  if (!found) throw new Error(`no button "${label}"`);
  return found;
};
/** Presses `key` in `input`; true when something there handled it. */
const press = async (panel: Element, input: HTMLElement, key: string) => {
  const event = new KeyboardEvent("keydown", {
    key,
    bubbles: true,
    composed: true,
    cancelable: true,
  });
  input.dispatchEvent(event);
  await settle(panel);
  return event.defaultPrevented;
};

const editRun = async (panel: Element) => {
  await click(panel, query(panel, ".facts ha-icon-button.edit"));
  return query(panel, ".run-dialog");
};

/** A backend whose `coinop/runs/update` returns the Run with the Tags it was sent. */
function taggingBackend() {
  return recordedBackend().reply("coinop/runs/update", (msg: Message) => ({
    run: { ...recorded.run(msg.run_id as string), tags: msg.tags },
  }));
}

describe("Tags tab", () => {
  const rows = (panel: Element) => queryAll(panel, "tr.tag").map(text);
  const row = (panel: Element, tag: string) => {
    const found = queryAll(panel, "tr.tag").find((candidate) =>
      text(query(candidate, ".tag-name")).startsWith(tag),
    );
    if (!found) throw new Error(`no row "${tag}"`);
    return found;
  };
  const CREATE = "coinop/tags/create";
  const RENAME = "coinop/tags/rename";
  const DELETE = "coinop/tags/delete";
  const tagsBackend = () =>
    recordedBackend()
      .reply(CREATE, (msg) => ({ tag: msg.name }))
      .reply(RENAME, (msg) => ({ tag: msg.name }))
      .reply(DELETE, () => ({}));
  const failingBackend = () => {
    const refuse = () => {
      throw new WsError("invalid_format");
    };
    return recordedBackend().reply(CREATE, refuse).reply(RENAME, refuse).reply(DELETE, refuse);
  };
  const dialogs = (panel: Element) => queryAll(panel, ".tag-dialog");
  const name = (panel: Element) => query(panel, ".tag-dialog [name=name]") as HTMLInputElement;
  const save = (panel: Element) => query(panel, ".tag-dialog ha-button.save");
  const hints = (panel: Element) => queryAll(panel, ".tag-dialog .hint").map(text);
  const openNew = (panel: Element) => click(panel, query(panel, "ha-button.new-tag.fab"));
  const openRename = (panel: Element, tag: string) =>
    click(panel, button(row(panel, tag), "Rename"));
  const escape = async (panel: Element) => {
    query(panel, "coinop-dialog dialog").dispatchEvent(new Event("cancel", { cancelable: true }));
    await settle(panel);
  };

  it("opens from the toolbar between Line Item Templates and Devices", async () => {
    const panel = await mountPanel(recordedBackend());

    await click(panel, query(panel, `a.tab[href$="/tags"]`));

    expect(location.pathname).toBe("/coinop/tags");
    expect(queryAll(panel, "a.tab").map((tab) => tab.title)).toEqual([
      "Overview",
      "Runs",
      "Analysis",
      "Materials",
      "Line Item Templates",
      "Tags",
      "Devices",
    ]);
    expect(query(panel, "a.tab.on").title).toBe("Tags");
    expect(text(query(panel, ".page-title"))).toBe("Tags");
  });

  it("lists each Tag with its Run count and total cost, read-only", async () => {
    const panel = await mountPanel(recordedBackend(), { path: "/tags" });

    expect(rows(panel)).toEqual(["Cosplay helmet 1 €0.30", "Gift 2 €1.16", "Spare parts 0 €0.00"]);
    expect(queryAll(panel, ".tags input")).toEqual([]);
  });

  it("renames a Tag in a dialog, saying when the new name merges it into another", async () => {
    const backend = tagsBackend();
    const panel = await mountPanel(backend, { path: "/tags" });

    await openRename(panel, "Gift");
    expect(text(query(panel, ".tag-dialog"))).toContain("Rename “Gift”");
    expect(name(panel).value).toBe("Gift");
    expect(name(panel).getAttribute("maxlength")).toBe("40");
    expect(queryAll(panel, ".tags input")).toEqual([]);

    await fill(panel, name(panel), "cosplay HELMET");
    expect(hints(panel)).toEqual([
      "Merges into “Cosplay helmet”: every Run and Device keeps it once.",
    ]);
    await fill(panel, name(panel), " Present ");
    expect(hints(panel)).toEqual([]);
    expect(backend.sent(RENAME)).toEqual([]);
    await click(panel, save(panel));

    expect(backend.sent(RENAME)).toEqual([{ type: RENAME, tag: "Gift", name: "Present" }]);
    expect(dialogs(panel)).toEqual([]);
  });

  it("merges a Tag into the one whose name it is renamed to", async () => {
    const backend = tagsBackend();
    const panel = await mountPanel(backend, { path: "/tags" });
    await openRename(panel, "Gift");

    await fill(panel, name(panel), "Spare parts");
    await click(panel, save(panel));

    expect(backend.sent(RENAME)).toEqual([{ type: RENAME, tag: "Gift", name: "Spare parts" }]);
  });

  it("does not rename a Tag to a blank name", async () => {
    const backend = tagsBackend();
    const panel = await mountPanel(backend, { path: "/tags" });
    await openRename(panel, "Gift");

    await fill(panel, name(panel), "  ");
    expect(save(panel).hasAttribute("disabled")).toBe(true);
    await click(panel, save(panel));
    await press(panel, name(panel), "Enter");

    expect(backend.sent(RENAME)).toEqual([]);
    expect(dialogs(panel)).toHaveLength(1);
  });

  it("creates a Tag from the floating button, but not one that already exists", async () => {
    const backend = tagsBackend();
    const panel = await mountPanel(backend, { path: "/tags" });

    await openNew(panel);
    expect(text(query(panel, ".tag-dialog"))).toContain("New Tag");
    expect(name(panel).value).toBe("");
    expect(text(save(panel))).toBe("Create");
    expect(save(panel).hasAttribute("disabled")).toBe(true);

    await fill(panel, name(panel), "gift");
    expect(hints(panel)).toEqual(["“Gift” already exists."]);
    expect(save(panel).hasAttribute("disabled")).toBe(true);
    await press(panel, name(panel), "Enter");
    expect(backend.sent(CREATE)).toEqual([]);

    await fill(panel, name(panel), " Batch 8 ");
    expect(hints(panel)).toEqual([]);
    expect(backend.sent(CREATE)).toEqual([]);
    await click(panel, save(panel));

    expect(backend.sent(CREATE)).toEqual([{ type: CREATE, name: "Batch 8" }]);
    expect(dialogs(panel)).toEqual([]);
    expect(queryAll(panel, "ha-button.new-tag.fab")).toHaveLength(1);
  });

  it("creates a Tag on Enter in the name", async () => {
    const backend = tagsBackend();
    const panel = await mountPanel(backend, { path: "/tags" });
    await openNew(panel);

    await fill(panel, name(panel), "Batch 8");
    await press(panel, name(panel), "Enter");

    expect(backend.sent(CREATE)).toEqual([{ type: CREATE, name: "Batch 8" }]);
    expect(dialogs(panel)).toEqual([]);
  });

  it("discards what was typed on Cancel or Escape without sending anything", async () => {
    const backend = tagsBackend();
    const panel = await mountPanel(backend, { path: "/tags" });

    await openNew(panel);
    await fill(panel, name(panel), "Batch 8");
    await escape(panel);
    expect(dialogs(panel)).toEqual([]);

    await openRename(panel, "Gift");
    await fill(panel, name(panel), "Present");
    await click(panel, query(panel, ".tag-dialog ha-button.cancel"));
    expect(dialogs(panel)).toEqual([]);

    expect(backend.calls.filter(({ type }) => type.startsWith("coinop/tags/"))).toEqual([]);
    expect(rows(panel)).toEqual(["Cosplay helmet 1 €0.30", "Gift 2 €1.16", "Spare parts 0 €0.00"]);
    await openRename(panel, "Gift");
    expect(name(panel).value).toBe("Gift");
    await escape(panel);
    await openNew(panel);
    expect(name(panel).value).toBe("");
  });

  it("keeps the dialog open and says so when a Tag could not be created", async () => {
    const backend = failingBackend();
    const panel = await mountPanel(backend, { path: "/tags" });
    await openNew(panel);
    await fill(panel, name(panel), "Batch 8");

    await click(panel, save(panel));

    expect(backend.sent(CREATE)).toHaveLength(1);
    expect(text(query(panel, ".tag-dialog .error"))).toBe("This change could not be saved.");
    expect(name(panel).value).toBe("Batch 8");
    expect(save(panel).hasAttribute("disabled")).toBe(false);
  });

  it("keeps the dialog open and says so when a Tag could not be renamed", async () => {
    const backend = failingBackend();
    const panel = await mountPanel(backend, { path: "/tags" });
    await openRename(panel, "Gift");
    await fill(panel, name(panel), "Present");

    await click(panel, save(panel));

    expect(backend.sent(RENAME)).toHaveLength(1);
    expect(text(query(panel, ".tag-dialog .error"))).toBe("This change could not be saved.");
    expect(name(panel).value).toBe("Present");

    await escape(panel);
    await openRename(panel, "Gift");
    expect(queryAll(panel, ".error")).toEqual([]);
  });

  it("deletes a Tag only once confirmed in a dialog", async () => {
    const backend = tagsBackend();
    const panel = await mountPanel(backend, { path: "/tags" });

    await click(panel, button(row(panel, "Gift"), "Delete"));
    const dialog = query(panel, ".delete-tag-dialog");
    expect(text(dialog)).toContain("Delete “Gift”?");
    expect(text(query(dialog, "p"))).toBe(
      "Removes “Gift” from 2 Runs and from every Device's Tags for new Runs.",
    );
    await click(panel, query(dialog, "ha-button.cancel"));
    expect(queryAll(panel, ".delete-tag-dialog")).toEqual([]);
    expect(backend.sent(DELETE)).toEqual([]);

    await click(panel, button(row(panel, "Gift"), "Delete"));
    expect(text(query(panel, ".delete-tag-dialog ha-button.confirm"))).toBe("Delete for good");
    await click(panel, query(panel, ".delete-tag-dialog ha-button.confirm"));

    expect(backend.sent(DELETE)).toEqual([{ type: DELETE, tag: "Gift" }]);
    expect(queryAll(panel, ".delete-tag-dialog")).toEqual([]);
    expect(queryAll(panel, ".error")).toEqual([]);
  });

  it("says when a Tag could not be deleted", async () => {
    const panel = await mountPanel(failingBackend(), { path: "/tags" });
    await click(panel, button(row(panel, "Gift"), "Delete"));

    await click(panel, query(panel, ".delete-tag-dialog ha-button.confirm"));

    expect(queryAll(panel, ".delete-tag-dialog")).toEqual([]);
    expect(text(query(panel, ".error"))).toBe("This change could not be saved.");
  });

  it("follows the catalogue as it changes", async () => {
    const backend = recordedBackend();
    const panel = await mountPanel(backend, { path: "/tags" });

    backend.push("coinop/catalog/subscribe", { tags: ["Cosplay helmet", "Present"] });
    await settle(panel);

    expect(queryAll(panel, "tr.tag .tag-name").map(text)).toEqual(["Cosplay helmet", "Present"]);
  });

  it("says when there are no Tags yet", async () => {
    const backend = recordedBackend().subscription("coinop/catalog/subscribe", () => [
      recorded.catalog.empty,
    ]);

    const panel = await mountPanel(backend, { path: "/tags" });

    expect(text(panel)).toContain("No Tags yet. Create one here or type a name in a Run's Tags.");
  });

  it("is in German when Home Assistant is", async () => {
    const panel = await mountPanel(recordedBackend({ language: "de" }), { path: "/tags" });

    expect(rows(panel)[1]).toBe("Gift 2 1,16 €");
    await click(panel, button(row(panel, "Gift"), "Umbenennen"));
    expect(text(query(panel, ".tag-dialog"))).toContain("„Gift“ umbenennen");
    expect(text(save(panel))).toBe("Speichern");
  });
});

describe("Tags in the gallery", () => {
  const tagged = (tags: Record<string, string[]>) =>
    recordedBackend().subscription("coinop/runs/subscribe", () => [
      { runs: recorded.snapshot.runs.map((run) => ({ ...run, tags: tags[run.id] ?? run.tags })) },
    ]);
  const shown = (panel: Element) => queryAll(panel, ".tile .strong").map((name) => text(name));
  const tick = (panel: Element, selector: string, on = true) =>
    fill(panel, query(panel, `.tag-filter ${selector}`), on ? "on" : "off");
  /** Clicks a Tag in the filter `times` times. */
  const cycle = async (panel: Element, tag: string, times = 1) => {
    for (let i = 0; i < times; i++)
      await click(panel, query(panel, `.tag-filter input[value="${tag}"]`));
  };

  it("shows up to two Tag chips per tile plus how many more", async () => {
    const backend = tagged({ benchy: ["Batch 7", "Cosplay helmet", "Gift", "Spare parts"] });
    const panel = await mountPanel(backend);

    expect(queryAll(panel, ".tile").map((tile) => chips(tile).join(", "))).toEqual([
      "",
      "Cosplay helmet, Gift",
      "Batch 7, Cosplay helmet",
    ]);
    expect(queryAll(panel, ".tile .more-tags").map(text)).toEqual(["+2"]);
  });

  it("filters by any of the chosen Tags, or Runs without one", async () => {
    const panel = await mountPanel(recordedBackend(), { path: "/runs" });
    expect(queryAll(panel, ".tag-filter label").map(text)).toEqual([
      "No tag",
      "Cosplay helmet",
      "Gift",
      "Spare parts",
    ]);

    await tick(panel, `input[value="Gift"]`);
    expect(shown(panel)).toEqual(["Helmet", "Benchy"]);
    expect(text(query(panel, ".tag-filter summary"))).toBe("Gift");

    await tick(panel, "input.no-tag");
    expect(shown(panel)).toEqual(["Untitled Run", "Helmet", "Benchy"]);

    await cycle(panel, "Gift", 2);
    await tick(panel, `input[value="Cosplay helmet"]`);
    expect(shown(panel)).toEqual(["Untitled Run", "Helmet"]);
    expect(text(query(panel, ".tag-filter summary"))).toBe("No tag, Cosplay helmet");
  });

  it("excludes a Tag on its second click and lets go of it on the third", async () => {
    const panel = await mountPanel(tagged({ benchy: ["Gift", "Paid"] }), { path: "/runs" });
    const url = () => location.pathname + location.search;
    const box = () => query(panel, `.tag-filter input[value="Paid"]`) as HTMLInputElement;

    await cycle(panel, "Paid", 2);
    expect(url()).toBe("/coinop/runs?not_tag=Paid");
    expect(shown(panel)).toEqual(["Untitled Run", "Helmet"]);
    expect(text(query(panel, ".tag-filter summary"))).toBe("not Paid");
    expect(box().checked).toBe(false);
    expect(box().getAttribute("aria-label")).toBe("Paid, excluded");
    expect(box().closest("label")?.classList.contains("excluded")).toBe(true);

    await cycle(panel, "Gift");
    expect(url()).toBe("/coinop/runs?tag=Gift&not_tag=Paid");
    expect(shown(panel)).toEqual(["Helmet"]);
    expect(text(query(panel, ".tag-filter summary"))).toBe("Gift, not Paid");

    await tick(panel, "input.no-tag");
    expect(shown(panel)).toEqual(["Untitled Run", "Helmet"]);

    await cycle(panel, "Paid");
    expect(url()).toBe("/coinop/runs?tag=Gift&untagged=1");
    expect(shown(panel)).toEqual(["Untitled Run", "Helmet", "Benchy"]);
    expect(box().checked).toBe(false);
    expect(box().hasAttribute("aria-label")).toBe(false);
  });

  it("reads excluded Tags from the URL, in German too", async () => {
    const panel = await mountPanel(tagged({ benchy: ["Gift", "Paid"] }), {
      path: "/runs?untagged=1&not_tag=Paid",
    });
    expect(shown(panel)).toEqual(["Untitled Run"]);

    const german = await mountPanel(
      recordedBackend({ language: "de" }).subscription("coinop/runs/subscribe", () => [
        {
          runs: recorded.snapshot.runs.map((run) =>
            run.id === "benchy" ? { ...run, tags: ["Gift", "Paid"] } : run,
          ),
        },
      ]),
      { path: "/runs?tag=Gift&not_tag=Paid" },
    );
    expect(text(query(german, ".tag-filter summary"))).toBe("Gift, ohne Paid");
    expect(text(query(german, ".tag-filter .hint"))).toBe(
      "Ein zweiter Klick schließt einen Tag aus.",
    );
  });

  it("selects only the ended Runs the exclusion leaves", async () => {
    const panel = await mountPanel(tagged({ benchy: ["Gift", "Paid"] }), {
      path: "/runs?not_tag=Paid",
    });

    await click(panel, query(panel, ".select-all"));

    expect(text(query(panel, ".basket"))).toMatch(/^2 Runs .* Helmet, Untitled Run/);
  });

  it("combines the Tag filter with the Device filter", async () => {
    const panel = await mountPanel(recordedBackend(), { path: "/runs" });
    await tick(panel, "input.no-tag");
    await tick(panel, `input[value="Cosplay helmet"]`);

    await fill(panel, query(panel, "select.device-filter"), "device-kobra");

    expect(shown(panel)).toEqual(["Helmet"]);
    expect(text(query(panel, "coinop-run-list .head .muted"))).toBe("1 Run · €0.30");
  });
});

describe("Tags for new Runs", () => {
  const UPDATE = "coinop/devices/update_settings";

  it("are set per Device in its settings dialog and saved with it", async () => {
    const backend = recordedBackend().reply(UPDATE, (msg) => ({
      settings: { ...recorded.devices[0]?.settings, ...(msg.settings as object) },
    }));
    const panel = await mountPanel(backend, { path: "/devices" });
    await click(panel, iconButton(panel, "Edit settings of Kobra"));
    const dialog = query(panel, ".settings-dialog");
    expect(text(query(dialog, ".new-run-tags"))).toBe(
      "Tags for new Runs Batch 7 Copied onto every Run that starts on this Device.",
    );

    await fill(panel, query(dialog, ".tag-input input"), "gif");
    await click(panel, button(dialog, "Gift"));
    expect(backend.sent(UPDATE)).toEqual([]);
    await click(panel, query(panel, ".settings-dialog ha-button.save"));

    expect(backend.sent(UPDATE)).toEqual([
      {
        type: UPDATE,
        device_id: "device-kobra",
        settings: { tags_for_new_runs: ["Batch 7", "Gift"] },
      },
    ]);
    expect(queryAll(panel, ".settings-dialog")).toEqual([]);
    expect(chips(query(panel, ".device .new-run-tags"))).toEqual(["Batch 7", "Gift"]);
  });

  it("say when they could not be saved and keep what was saved", async () => {
    const backend = recordedBackend().reply(UPDATE, () => {
      throw new WsError("invalid_format");
    });
    const panel = await mountPanel(backend, { path: "/devices" });
    await click(panel, iconButton(panel, "Edit settings of Kobra"));

    await click(panel, iconButton(panel, "Remove Batch 7"));
    await click(panel, query(panel, ".settings-dialog ha-button.save"));

    expect(text(query(panel, ".settings-dialog .error"))).toBe("This change could not be saved.");
    expect(chips(query(panel, ".device .new-run-tags"))).toEqual(["Batch 7"]);
  });
});

describe("Tags on a Run", () => {
  it("shows the Run's Tags alphabetically", async () => {
    const panel = await mountPanel(recordedBackend(), { path: "/run/helmet" });

    expect(chips(panel)).toEqual(["Cosplay helmet", "Gift"]);
  });

  it("suggests existing Tags while typing and adds the one picked", async () => {
    const backend = taggingBackend();
    const panel = await mountPanel(backend, { path: "/run/benchy" });
    const dialog = await editRun(panel);
    const input = query(dialog, ".tag-input input");

    await fill(panel, input, "s");

    expect(queryAll(dialog, ".suggestion").map(text)).toEqual([
      "Cosplay helmet",
      "Spare parts",
      "Create “s”",
    ]);
    await click(panel, button(dialog, "Spare parts"));
    expect(chips(dialog)).toEqual(["Gift", "Spare parts"]);
    expect((input as HTMLInputElement).value).toBe("");
    expect(backend.sent("coinop/runs/update")).toEqual([]);
    await click(panel, query(dialog, "ha-button.save"));

    expect(backend.sent("coinop/runs/update")).toEqual([
      { type: "coinop/runs/update", run_id: "benchy", tags: ["Gift", "Spare parts"] },
    ]);
    expect(chips(query(panel, ".facts"))).toEqual(["Gift", "Spare parts"]);
  });

  it("creates a Tag by typing its name, reusing an existing one that differs in case", async () => {
    const backend = taggingBackend();
    const panel = await mountPanel(backend, { path: "/run/benchy" });
    const dialog = await editRun(panel);
    const input = query(dialog, ".tag-input input");

    await fill(panel, input, "  Batch 7 ");
    await press(panel, input, "Enter");
    await fill(panel, input, "spare PARTS");
    await press(panel, input, "Enter");
    await fill(panel, input, "gift");
    await press(panel, input, "Enter");
    expect(backend.sent("coinop/runs/update")).toEqual([]);
    await click(panel, query(dialog, "ha-button.save"));

    expect(backend.sent("coinop/runs/update").map((call) => call.tags)).toEqual([
      ["Batch 7", "Gift", "Spare parts"],
    ]);
    expect(input.getAttribute("maxlength")).toBe("40");
  });

  it("removes a Tag from the Run", async () => {
    const backend = taggingBackend();
    const panel = await mountPanel(backend, { path: "/run/helmet" });
    const dialog = await editRun(panel);

    await click(panel, iconButton(dialog, "Remove Gift"));
    await click(panel, query(dialog, "ha-button.save"));

    expect(backend.sent("coinop/runs/update").at(-1)?.tags).toEqual(["Cosplay helmet"]);
    expect(chips(panel)).toEqual(["Cosplay helmet"]);
  });
});

describe("Adding Tags from the Run page", () => {
  const UPDATE = "coinop/runs/update";
  const plus = (panel: Element) => query(query(panel, ".facts .tags"), "ha-icon-button.add-tags");

  it.each(["benchy", "cancelled"])("shows a plus beside the Tags of %s", async (run) => {
    const panel = await mountPanel(recordedBackend(), { path: `/run/${run}` });

    expect(plus(panel)).toHaveProperty("label", "Add Tags");
  });

  it("opens a dialog of the Tag field alone, focused and suggesting the Tags the Run lacks", async () => {
    const panel = await mountPanel(recordedBackend(), { path: "/run/benchy" });

    await click(panel, plus(panel));

    const dialog = query(panel, ".tags-dialog");
    const input = query(dialog, ".tag-input input");
    expect(queryAll(dialog, "coinop-tag-input")).toHaveLength(1);
    expect(input.getRootNode()).toHaveProperty("activeElement", input);
    expect(chips(dialog)).toEqual(["Gift"]);
    expect(queryAll(dialog, ".suggestion").map(text)).toEqual(["Cosplay helmet", "Spare parts"]);
  });

  it("saves the Tags picked there", async () => {
    const backend = taggingBackend();
    const panel = await mountPanel(backend, { path: "/run/benchy" });
    await click(panel, plus(panel));

    await click(panel, button(query(panel, ".tags-dialog"), "Spare parts"));
    expect(backend.sent(UPDATE)).toEqual([]);
    await click(panel, query(panel, ".tags-dialog ha-button.save"));

    expect(backend.sent(UPDATE)).toEqual([
      { type: UPDATE, run_id: "benchy", tags: ["Gift", "Spare parts"] },
    ]);
    expect(queryAll(panel, ".tags-dialog")).toEqual([]);
    expect(chips(query(panel, ".facts"))).toEqual(["Gift", "Spare parts"]);
  });

  it("tags an open Run by typing a name, Enter, Enter", async () => {
    const backend = taggingBackend();
    const panel = await mountPanel(backend, { path: "/run/print-live" });
    await click(panel, plus(panel));
    const input = query(query(panel, ".tags-dialog"), ".tag-input input");

    await fill(panel, input, "Prototype");
    await press(panel, input, "Enter");
    await press(panel, input, "Enter");

    expect(backend.sent(UPDATE)).toEqual([
      { type: UPDATE, run_id: "print-live", tags: ["Batch 7", "Prototype"] },
    ]);
    expect(chips(query(panel, ".facts"))).toEqual(["Batch 7", "Prototype"]);
  });

  it("sends nothing on Cancel, nor when saved unchanged", async () => {
    const backend = taggingBackend();
    const panel = await mountPanel(backend, { path: "/run/benchy" });

    await click(panel, plus(panel));
    await click(panel, button(query(panel, ".tags-dialog"), "Spare parts"));
    await click(panel, query(panel, ".tags-dialog ha-button.cancel"));
    expect(queryAll(panel, ".tags-dialog")).toEqual([]);
    await click(panel, plus(panel));
    expect(chips(query(panel, ".tags-dialog"))).toEqual(["Gift"]);
    await click(panel, query(panel, ".tags-dialog ha-button.save"));

    expect(queryAll(panel, ".tags-dialog")).toEqual([]);
    expect(backend.sent(UPDATE)).toEqual([]);
  });

  it("keeps the dialog open with its Tags and says so when they could not be saved", async () => {
    const backend = recordedBackend().reply(UPDATE, () => {
      throw new WsError("invalid_format");
    });
    const panel = await mountPanel(backend, { path: "/run/benchy" });
    await click(panel, plus(panel));

    await click(panel, button(query(panel, ".tags-dialog"), "Spare parts"));
    await click(panel, query(panel, ".tags-dialog ha-button.save"));

    const dialog = query(panel, ".tags-dialog");
    expect(text(query(dialog, ".error"))).toBe("This change could not be saved.");
    expect(chips(dialog)).toEqual(["Gift", "Spare parts"]);
    expect(chips(query(panel, ".facts"))).toEqual(["Gift"]);
  });
});

describe("The Tag field", () => {
  const suggestions = (dialog: Element) => queryAll(dialog, ".suggestion").map(text);
  /** The Tag field of Benchy's dialog, which carries "Gift". */
  const openField = async (backend = taggingBackend()) => {
    const panel = await mountPanel(backend, { path: "/run/benchy" });
    const dialog = await editRun(panel);
    const input = query(dialog, ".tag-input input") as HTMLInputElement;
    return { panel, dialog, input };
  };
  const focus = async (panel: Element, input: HTMLElement) => {
    input.focus();
    await settle(panel);
  };

  it("suggests every Tag the Run doesn't carry once it has the focus", async () => {
    const { panel, dialog, input } = await openField();
    expect(suggestions(dialog)).toEqual([]);

    await focus(panel, input);

    expect(suggestions(dialog)).toEqual(["Cosplay helmet", "Spare parts"]);
  });

  it("keeps suggesting the remaining Tags after one is added", async () => {
    const { panel, dialog, input } = await openField();
    await focus(panel, input);

    await click(panel, button(dialog, "Cosplay helmet"));
    expect(suggestions(dialog)).toEqual(["Spare parts"]);
    await fill(panel, input, "new");
    await press(panel, input, "Enter");

    expect(chips(dialog)).toEqual(["Cosplay helmet", "Gift", "new"]);
    expect(suggestions(dialog)).toEqual(["Spare parts"]);
  });

  it("closes its suggestions on Escape, leaving the next Escape to the dialog", async () => {
    const { panel, dialog, input } = await openField();
    await fill(panel, input, "s");

    expect(await press(panel, input, "Escape")).toBe(true);
    expect(suggestions(dialog)).toEqual([]);
    expect(input.value).toBe("");
    expect(queryAll(panel, ".run-dialog")).toHaveLength(1);
    expect(await press(panel, input, "Escape")).toBe(false);

    await click(panel, input);
    expect(suggestions(dialog)).toEqual(["Cosplay helmet", "Spare parts"]);
  });

  it("clears on Escape a name the Run already carries, without closing the dialog", async () => {
    const { panel, input } = await openField();
    await fill(panel, input, "gift");

    expect(await press(panel, input, "Escape")).toBe(true);
    expect(input.value).toBe("");
  });

  it("saves the dialog on Enter with nothing typed or picked, but not after typing a name", async () => {
    const backend = taggingBackend();
    const { panel, input } = await openField(backend);

    await fill(panel, input, "Batch 7");
    await press(panel, input, "Enter");
    expect(backend.sent("coinop/runs/update")).toEqual([]);
    await press(panel, input, "Enter");

    expect(backend.sent("coinop/runs/update")).toEqual([
      { type: "coinop/runs/update", run_id: "benchy", tags: ["Batch 7", "Gift"] },
    ]);
    expect(queryAll(panel, ".run-dialog")).toEqual([]);
  });

  it("picks a suggestion with the arrow keys and Enter, which doesn't save the dialog", async () => {
    const backend = taggingBackend();
    const { panel, dialog, input } = await openField(backend);

    await fill(panel, input, "s");
    await press(panel, input, "ArrowDown");
    await press(panel, input, "ArrowDown");
    expect(text(query(dialog, ".suggestion.active"))).toBe("Spare parts");
    await press(panel, input, "Enter");

    expect(chips(dialog)).toEqual(["Gift", "Spare parts"]);
    expect(backend.sent("coinop/runs/update")).toEqual([]);
  });

  it("closes its suggestions when focus leaves it", async () => {
    const { panel, dialog, input } = await openField();
    await fill(panel, input, "s");

    input.dispatchEvent(new FocusEvent("focusout", { bubbles: true, composed: true }));
    await settle(panel);

    expect(suggestions(dialog)).toEqual([]);
  });
});

describe("The Tag filter", () => {
  it("closes on a click outside it", async () => {
    const panel = await mountPanel(recordedBackend(), { path: "/runs" });
    const details = query(panel, "details.tag-filter") as HTMLDetailsElement;
    details.open = true;

    await click(panel, query(panel, ".name-filter"));

    expect(details.open).toBe(false);
  });
});

describe("Tagging the selected Runs", () => {
  const TAG = "coinop/runs/tag";
  const pick = async (panel: Element, ...names: string[]) => {
    for (const name of names) {
      const tile = queryAll(panel, ".pick-tile").find(
        (candidate) => text(query(candidate, ".strong")) === name,
      );
      if (!tile) throw new Error(`no Run "${name}"`);
      await click(panel, query(tile, "input.pick"));
    }
  };
  /** Selects Benchy (Gift) and Helmet (Cosplay helmet, Gift) and opens "Tags…". */
  const openTags = async (backend = recordedBackend().reply(TAG, () => ({}))) => {
    const panel = await mountPanel(backend, { path: "/runs" });
    await pick(panel, "Benchy", "Helmet");
    await click(panel, query(panel, ".basket .tags"));
    return { backend, panel, dialog: query(panel, ".runs-tags-dialog") };
  };
  const box = (dialog: Element, tag: string) => {
    const found = queryAll(dialog, ".current .check").find((check) => text(check).startsWith(tag));
    if (!found) throw new Error(`no Tag "${tag}"`);
    return query(found, "input") as HTMLInputElement;
  };
  /** The states a box shows after each of three clicks. */
  const threeClicks = async (panel: Element, input: HTMLInputElement) => {
    const states = [];
    for (let step = 0; step < 3; step++) {
      await click(panel, input);
      states.push(state(input));
    }
    return states;
  };
  const state = (input: HTMLInputElement) =>
    `${input.indeterminate ? "dash" : ""}${input.checked ? "ticked" : ""}` || "empty";

  it("opens from the basket with each Tag of the selection ticked or dashed", async () => {
    const { panel, dialog } = await openTags();

    expect(text(query(panel, ".basket .actions"))).toBe("Cost Statement… Tags… Merge Clear Delete");
    expect(dialog).toHaveProperty("label", "Tags of 2 Runs");
    expect(queryAll(dialog, ".current .check").map(text)).toEqual([
      "Cosplay helmet 1 of 2",
      "Gift",
    ]);
    expect(state(box(dialog, "Cosplay helmet"))).toBe("dash");
    expect(state(box(dialog, "Gift"))).toBe("ticked");
    expect(text(dialog)).toContain("On the selected Runs");
    expect(text(dialog)).toContain("Add to every selected Run");
    expect(queryAll(dialog, "coinop-tag-input")).toHaveLength(1);
  });

  it("sends the Tags ticked, unticked and added for every selected Run in one go", async () => {
    const { backend, panel, dialog } = await openTags();

    await click(panel, box(dialog, "Cosplay helmet"));
    await click(panel, box(dialog, "Gift"));
    const input = query(dialog, ".tag-input input");
    await fill(panel, input, "Spare parts");
    await press(panel, input, "Enter");
    expect([state(box(dialog, "Cosplay helmet")), state(box(dialog, "Gift"))]).toEqual([
      "ticked",
      "empty",
    ]);
    expect(backend.sent(TAG)).toEqual([]);
    await click(panel, query(dialog, "ha-button.save"));

    expect(backend.sent(TAG)).toEqual([
      {
        type: TAG,
        run_ids: ["benchy", "helmet"],
        add: ["Cosplay helmet", "Spare parts"],
        remove: ["Gift"],
      },
    ]);
    expect(queryAll(panel, ".runs-tags-dialog")).toEqual([]);
    expect(text(query(panel, ".basket"))).toMatch(/^2 Runs/);
  });

  it("cycles a dashed Tag through ticked and empty back to the dash, which sends nothing", async () => {
    const { backend, panel, dialog } = await openTags();
    const cosplay = box(dialog, "Cosplay helmet");

    const states = await threeClicks(panel, cosplay);
    await click(panel, query(dialog, "ha-button.save"));

    expect(states).toEqual(["ticked", "empty", "dash"]);
    expect(backend.sent(TAG)).toEqual([]);
    expect(queryAll(panel, ".runs-tags-dialog")).toEqual([]);
  });

  it("toggles a Tag on every Run between ticked and empty", async () => {
    const { panel, dialog } = await openTags();
    const gift = box(dialog, "Gift");

    const states = await threeClicks(panel, gift);

    expect(states).toEqual(["empty", "ticked", "empty"]);
  });

  it("keeps its changes open when the save is refused", async () => {
    const { panel, dialog } = await openTags(
      recordedBackend().reply(TAG, () => {
        throw new WsError("not_found");
      }),
    );

    await click(panel, box(dialog, "Gift"));
    await click(panel, query(dialog, "ha-button.save"));

    expect(text(query(panel, ".runs-tags-dialog"))).toContain("This change could not be saved.");
    expect(state(box(dialog, "Gift"))).toBe("empty");
  });
});
