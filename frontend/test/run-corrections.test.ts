import { describe, expect, it } from "vitest";
import type { Message } from "../src/hass";
import { recorded, recordedBackend } from "./fake-hass";
import { click, fill, mountPanel, query, queryAll, text } from "./render";

const UPDATE = "coinop/runs/update";
const SUBSCRIBE = "coinop/runs/subscribe";
const [started] = recorded.changes;

const edit = async (panel: Element) => {
  await click(panel, query(panel, ".facts ha-icon-button.edit"));
  return query(panel, ".run-dialog");
};
const field = (dialog: HTMLElement, name: string) =>
  query(dialog, `[name=${name}]`) as HTMLInputElement;
const save = (panel: Element) => click(panel, query(panel, ".run-dialog ha-button.save"));
const facts = (panel: Element) => text(query(panel, ".facts dl"));

/** Answers corrections with the recorded Run plus what was changed. */
const correcting = (options?: Parameters<typeof recordedBackend>[0]) =>
  recordedBackend(options).reply(UPDATE, (msg) => {
    const changes: Partial<Message> = { ...msg };
    delete changes.type;
    return { run: { ...recorded.run(String(msg.run_id)), ...changes } };
  });

describe("Correcting a Run", () => {
  it("names every kind of Flag", async () => {
    const flags = [
      "consumption_gap",
      "meter_reset",
      "price_gap",
      "usage_missing",
      "spoolman_unreachable",
      "spoolman_no_price",
    ];
    const run = { ...recorded.run("benchy"), flags };
    for (const [language, labels] of [
      [
        "en",
        "The energy meter or power sensor reported nothing for part of the Run|" +
          "The energy meter was reset during the Run|" +
          "The electricity price was unavailable for part of the Run|" +
          "No material usage was reported: enter the quantity|" +
          "Spoolman couldn't be reached at the end of the Run: the last price read applies|" +
          "Spoolman has no price for the Filament: enter the unit price",
      ],
      [
        "de",
        "Der Energiezähler oder Leistungssensor hat während eines Teils des Laufs nichts gemeldet|" +
          "Der Energiezähler wurde während des Laufs zurückgesetzt|" +
          "Der Strompreis war während eines Teils des Laufs nicht verfügbar|" +
          "Es wurde kein Materialverbrauch gemeldet: Menge eintragen|" +
          "Spoolman war am Ende des Laufs nicht erreichbar: Es gilt der zuletzt gelesene Preis|" +
          "Spoolman hat keinen Preis für das Filament: Stückpreis eintragen",
      ],
    ]) {
      const backend = recordedBackend({ language }).reply("coinop/runs/get", () => ({ run }));
      const panel = await mountPanel(backend, { path: "/run/benchy" });

      expect(queryAll(panel, ".flag .text").map(text).join("|")).toBe(labels);
      panel.remove();
    }
  });

  it("saves the fields changed in the dialog, in one correction", async () => {
    const backend = correcting();
    const panel = await mountPanel(backend, { path: "/run/benchy" });
    const dialog = await edit(panel);
    expect(text(query(dialog, "h2"))).toBe("Edit Run");

    await fill(panel, field(dialog, "name"), "Benchy XL");
    await fill(panel, field(dialog, "note"), "Printed for a friend");
    await fill(panel, field(dialog, "outcome"), "failed");
    expect(backend.sent(UPDATE)).toEqual([]);
    await save(panel);

    expect(backend.sent(UPDATE)).toEqual([
      {
        type: UPDATE,
        run_id: "benchy",
        name: "Benchy XL",
        note: "Printed for a friend",
        outcome: "failed",
      },
    ]);
    expect(queryAll(panel, ".run-dialog")).toHaveLength(0);
    expect(text(query(panel, ".runbar"))).toMatch(/^Failed/);
    expect(text(query(panel, ".facts h3"))).toBe("Benchy XL");
    expect(facts(panel)).toContain("Note Printed for a friend");
  });

  it("sends nothing when the dialog is cancelled or nothing was changed", async () => {
    const backend = correcting();
    const panel = await mountPanel(backend, { path: "/run/benchy" });

    const dialog = await edit(panel);
    await fill(panel, field(dialog, "name"), "Benchy XL");
    await click(panel, query(dialog, "ha-button.cancel"));
    expect(queryAll(panel, ".run-dialog")).toHaveLength(0);
    expect(field(await edit(panel), "name").value).toBe("Benchy");
    await save(panel);

    expect(backend.sent(UPDATE)).toEqual([]);
    expect(queryAll(panel, ".run-dialog")).toHaveLength(0);
  });

  it("shows the stored fields, and in the dialog says times never recalculate costs", async () => {
    const panel = await mountPanel(correcting(), { path: "/run/benchy" });

    expect(text(query(panel, ".facts h3"))).toBe("Benchy");
    expect(facts(panel)).toBe(
      "Device Kobra Started Jan 12, 2026, 10:00 AM Ended Jan 12, 2026, 11:15 AM " +
        "Running time 1 h 15 min Part Count 4 Tags Gift Note Four on one plate",
    );
    expect(queryAll(panel, ".facts input, .facts select, .facts textarea")).toHaveLength(0);

    const dialog = await edit(panel);
    expect(field(dialog, "name").value).toBe("Benchy");
    expect(field(dialog, "note").value).toBe("Four on one plate");
    expect(field(dialog, "part_count").value).toBe("4");
    expect(field(dialog, "started").value).toBe("2026-01-12T10:00");
    expect(text(query(dialog, ".times-hint"))).toBe("Changing these doesn't recalculate costs.");
  });

  it("enters times in Home Assistant's time zone", async () => {
    const backend = correcting({ timeZone: "Europe/Berlin" });
    const panel = await mountPanel(backend, { path: "/run/benchy" });
    const dialog = await edit(panel);
    expect(field(dialog, "ended").value).toBe("2026-01-12T12:15");

    await fill(panel, field(dialog, "started"), "2026-01-12T10:30");
    await save(panel);

    expect(backend.sent(UPDATE)).toEqual([
      { type: UPDATE, run_id: "benchy", started: "2026-01-12T09:30:00.000Z" },
    ]);
  });

  it("divides the total by the Part Count", async () => {
    const backend = correcting();
    const panel = await mountPanel(backend, { path: "/run/benchy" });
    expect(text(query(panel, ".totals"))).toBe("Total €0.86 Cost per part (4) €0.22");

    backend.reply(UPDATE, () => ({
      run: { ...recorded.run("benchy"), part_count: 2, cost_per_part: 0.43 },
    }));
    await fill(panel, field(await edit(panel), "part_count"), "2");
    await save(panel);

    expect(backend.sent(UPDATE)).toEqual([{ type: UPDATE, run_id: "benchy", part_count: 2 }]);
    expect(text(query(panel, ".totals"))).toBe("Total €0.86 Cost per part (2) €0.43");
  });

  it("keeps the Part Count a whole number of at least one", async () => {
    const backend = correcting();
    const panel = await mountPanel(backend, { path: "/run/benchy" });
    const count = field(await edit(panel), "part_count");

    for (const wrong of ["0", "1.5"]) {
      await fill(panel, count, wrong);
      await save(panel);
      expect(count.getAttribute("aria-invalid")).toBe("true");
    }

    expect(backend.sent(UPDATE)).toEqual([]);
    expect(facts(panel)).toContain("Part Count 4");
  });

  it("locks times and Outcome of an open Run and offers End Run now", async () => {
    const backend = correcting().subscription(SUBSCRIBE, () => [
      { runs: [...recorded.snapshot.runs, started.run] },
    ]);
    backend.reply("coinop/runs/end", () => ({
      run: { ...recorded.run("print-live"), ended: "2026-01-15T10:45:00+00:00" },
    }));
    const panel = await mountPanel(backend, { path: "/run/print-live" });

    const dialog = await edit(panel);
    for (const name of ["started", "ended", "outcome"]) {
      expect(field(dialog, name).hasAttribute("disabled")).toBe(true);
    }
    expect(field(dialog, "name").hasAttribute("disabled")).toBe(false);
    expect(text(query(dialog, ".times-hint"))).toBe(
      "Start, end and Outcome can be changed once the Run is final.",
    );
    await click(panel, query(dialog, "ha-button.cancel"));

    await click(panel, query(panel, "ha-button.end-run"));

    expect(backend.calls.at(-1)).toEqual({ type: "coinop/runs/end", run_id: "print-live" });
    expect(queryAll(panel, "ha-button.end-run")).toHaveLength(0);
  });

  it("lists open Flags until they are marked checked", async () => {
    const backend = correcting().reply("coinop/runs/clear_flag", () => ({
      run: { ...recorded.run("helmet"), flags: [] },
    }));
    const panel = await mountPanel(backend, { path: "/run/helmet" });
    expect(text(query(panel, ".flags"))).toBe(
      "⚑ The Device reported a fault Mark checked ⚑ No Material was known for the usage: pick the Material Mark checked",
    );

    await click(panel, query(panel, ".flag ha-button"));

    expect(backend.calls.at(-1)).toEqual({
      type: "coinop/runs/clear_flag",
      run_id: "helmet",
      flag: "fault",
    });
    expect(queryAll(panel, ".flag")).toHaveLength(0);
  });

  describe("of a washing machine", () => {
    const washing = (options?: Parameters<typeof recordedBackend>[0]) =>
      recordedBackend(options)
        .reply("coinop/devices/list", () => ({ devices: [recorded.washer] }))
        .reply("coinop/runs/get", () => ({ run: recorded.wash }))
        .reply(UPDATE, (msg) => ({ run: { ...recorded.wash, program: msg.program } }));

    it("shows its Program and saves a correction", async () => {
      const backend = washing();
      const panel = await mountPanel(backend, { path: "/run/wash" });
      expect(text(query(panel, ".facts .program"))).toBe("Cotton 60°");
      const program = field(await edit(panel), "program");
      expect(program.value).toBe("Cotton 60°");
      expect(text(program.closest("label") as Element)).toBe("Program");

      await fill(panel, program, "  Eco 40-60 ");
      await save(panel);

      expect(backend.sent(UPDATE)).toEqual([
        { type: UPDATE, run_id: "wash", program: "Eco 40-60" },
      ]);
      expect(text(query(panel, ".facts .program"))).toBe("Eco 40-60");
    });

    it("clears the Program when the field is emptied", async () => {
      const backend = washing();
      const panel = await mountPanel(backend, { path: "/run/wash" });

      await fill(panel, field(await edit(panel), "program"), " ");
      await save(panel);

      expect(backend.sent(UPDATE)).toEqual([{ type: UPDATE, run_id: "wash", program: null }]);
      expect(text(query(panel, ".facts .program"))).toBe("None");
    });

    it("names the Program in German", async () => {
      const panel = await mountPanel(washing({ language: "de" }), { path: "/run/wash" });
      const dialog = await edit(panel);

      expect(text(field(dialog, "program").closest("label") as Element)).toBe("Programm");
      expect(text(query(dialog, ".program .hint"))).toBe(
        "Ein anderes Programm wendet seine Vorgaben auf die Kosten an, die aus Vorgaben stammen und nicht überschrieben sind.",
      );
    });

    it("hints that changing the Program re-applies its defaults", async () => {
      const panel = await mountPanel(washing(), { path: "/run/wash" });

      expect(text(query(await edit(panel), ".program .hint"))).toBe(
        "Changing the Program re-applies its defaults to the costs that came from defaults and aren't overridden.",
      );
    });
  });

  it("has no Program for a printer's Run", async () => {
    const panel = await mountPanel(correcting(), { path: "/run/benchy" });

    expect(queryAll(panel, ".facts .program")).toHaveLength(0);
    expect(queryAll(await edit(panel), "[name=program]")).toHaveLength(0);
  });

  it("keeps the dialog open when a correction could not be saved", async () => {
    const backend = correcting().reply(UPDATE, () => Promise.reject(new Error("invalid_format")));
    const panel = await mountPanel(backend, { path: "/run/benchy" });
    const dialog = await edit(panel);

    await fill(panel, field(dialog, "ended"), "2026-01-01T10:00");
    await save(panel);

    expect(text(query(panel, ".run-dialog .error"))).toBe("This change could not be saved.");
    expect(field(dialog, "ended").value).toBe("2026-01-01T10:00");
    expect(facts(panel)).toContain("Ended Jan 12, 2026, 11:15 AM");
  });
});

describe("Deleting a Run", () => {
  const deleting = () =>
    correcting()
      .reply("coinop/runs/delete_preview", () => recorded.deletePreview)
      .reply("coinop/runs/delete", () => recorded.deletePreview);

  it("says how much the sensor totals drop before deleting", async () => {
    const backend = deleting();
    const panel = await mountPanel(backend, { path: "/run/helmet" });

    await click(panel, query(panel, "ha-button.delete-run"));

    expect(backend.calls.at(-1)).toEqual({
      type: "coinop/runs/delete_preview",
      run_ids: ["helmet"],
    });
    expect(text(query(panel, ".dialog"))).toBe(
      "Delete “Helmet”? The sensor totals drop at once by: " +
        "Total cost €0.30 Energy in Runs 1.08 kWh Material used 0 g Runs 1 Flagged Runs 1 " +
        "Sensor history is not rewritten. This cannot be undone. Cancel Delete",
    );
  });

  it("deletes only when confirmed and then returns to all Runs", async () => {
    const backend = deleting();
    const panel = await mountPanel(backend, { path: "/run/helmet" });
    await click(panel, query(panel, "ha-button.delete-run"));

    await click(panel, query(panel, ".dialog ha-button.cancel"));
    expect(queryAll(panel, ".dialog")).toHaveLength(0);
    expect(backend.sent("coinop/runs/delete")).toEqual([]);

    await click(panel, query(panel, "ha-button.delete-run"));
    await click(panel, query(panel, ".dialog ha-button.confirm"));
    expect(backend.sent("coinop/runs/delete")).toEqual([
      { type: "coinop/runs/delete", run_ids: ["helmet"] },
    ]);
    expect(location.pathname).toBe("/coinop/runs");
  });

  it("is offered only once the Run is final", async () => {
    const backend = deleting().subscription(SUBSCRIBE, () => [
      { runs: [...recorded.snapshot.runs, started.run] },
    ]);
    const panel = await mountPanel(backend, { path: "/run/print-live" });

    expect(query(panel, "ha-button.delete-run").hasAttribute("disabled")).toBe(true);
  });

  it("is in German when Home Assistant is", async () => {
    const german = recordedBackend({ language: "de" }).reply(
      "coinop/runs/delete_preview",
      () => recorded.deletePreview,
    );
    const panel = await mountPanel(german, { path: "/run/helmet" });

    await click(panel, query(panel, "ha-button.delete-run"));

    expect(text(query(panel, ".dialog"))).toContain(
      "Gesamtkosten 0,30 € Energie in Läufen 1,08 kWh Materialverbrauch 0 g Läufe 1",
    );
  });
});

describe("Gallery tiles", () => {
  it("show the cost per part when a Run made several parts, and open Flags", async () => {
    const panel = await mountPanel(recordedBackend());
    const [, helmet, benchy] = queryAll(panel, ".tile");

    expect(text(benchy)).toContain("€0.22 per part × 4");
    expect(text(helmet)).not.toContain("per part");
    expect(text(query(helmet, ".tile-flags"))).toBe("⚑ 2");
    expect(queryAll(benchy, ".tile-flags")).toHaveLength(0);
  });
});

describe("A reconstructed start or end", () => {
  const hints = async (run: object, language = "en") => {
    const backend = recordedBackend({ language }).reply("coinop/runs/get", () => ({ run }));
    const panel = await mountPanel(backend, { path: "/run/benchy" });
    const dialog = await edit(panel);
    const shown = ["started", "ended"].map((name) =>
      text(query(dialog, `.field.${name}`)).includes(
        language === "en" ? "reconstructed" : "rekonstruiert",
      ),
    );
    panel.remove();
    return { dialog, shown };
  };

  it("is shown under its field in the Run's dialog", async () => {
    const run = recorded.run("benchy");
    expect((await hints(run)).shown).toEqual([false, false]);
    expect((await hints({ ...run, start_reconstructed: true })).shown).toEqual([true, false]);
    expect((await hints({ ...run, end_reconstructed: true })).shown).toEqual([false, true]);
  });

  it("is told in German", async () => {
    const run = { ...recorded.run("benchy"), start_reconstructed: true, end_reconstructed: true };
    const { dialog } = await hints(run, "de");
    expect(queryAll(dialog, ".field .hint").map(text)).toEqual(
      expect.arrayContaining(["Start rekonstruiert", "Ende rekonstruiert"]),
    );
  });
});
