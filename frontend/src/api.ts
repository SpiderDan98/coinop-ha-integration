// Coin-op's websocket commands (custom_components/coinop/websocket/). Amounts,
// subtotals and totals arrive rounded to the currency; the panel only formats them.
import type { HomeAssistant, Message } from "./hass";
import type { Key } from "./localize";

export const OUTCOMES = ["completed", "cancelled", "failed", "unknown"] as const;
export const KINDS = ["electricity", "water", "material", "other"] as const;
/** What a Device Type has; the panel shows a part only for these. */
export const CAPABILITIES = [
  "job",
  "images",
  "material",
  "part_count",
  "average_power",
  "program",
  "doses",
  "water",
  "program_consumption",
  "per_run_meters",
] as const;
export const DOSE_SOURCES = ["program_default", "default_row", "stock_input"] as const;
/** What an open Run's Projected Total can include, in the order the Run page names them. */
export const PROJECTED_PARTS = [
  "electricity",
  "water",
  "material",
  "drying",
  "running_hours",
] as const;
export type Outcome = (typeof OUTCOMES)[number];
export type Kind = (typeof KINDS)[number];
/** The kinds to show: Water only where one of the Devices has water or something counts it. */
export const shownKinds = (devices: Device[] | undefined, counted: { kind?: Kind | null }[]) => {
  const water =
    devices?.some((device) => device.capabilities.includes("water")) ||
    counted.some(({ kind }) => kind === "water");
  return KINDS.filter((kind) => kind !== "water" || water);
};
export type Method = "measured" | "from_history" | "estimated" | "program_default" | "entered";
/** Running hours are the Run's running time without pauses. */
export type QuantityBasis = "entered" | "running_hours";

/** Fetched with `hass.fetchWithAuth`: the image views need authentication. */
export interface RunImage {
  id: string;
  kind: "thumbnail" | "snapshot" | "upload";
  created: string;
  url: string;
  tile_url: string;
}

export interface RunSummary {
  id: string;
  device_id: string;
  device_name: string;
  name: string | null;
  /** The Program it ran; always null for a Device Type without Programs. */
  program: string | null;
  started: string;
  ended: string | null;
  outcome: Outcome | null;
  finalised: boolean;
  running_seconds: number;
  total: number;
  /** An open Run's cost so far plus the rest still to come; null without a projection. */
  projected_total: number | null;
  projected_end: string | null;
  /** Null for a Device Type without Part Count. */
  part_count: number | null;
  cost_per_part: number | null;
  /** Open Flags; a cleared Flag is gone. */
  flags: string[];
  /** Alphabetical. */
  tags: string[];
  cover: RunImage | null;
}

export interface LineItem {
  id: string;
  kind: Kind;
  label: string | null;
  quantity: number | null;
  unit: string;
  unit_price: number;
  amount: number;
  method: Method | null;
  /** The Line Item Template it was copied from; the template may be gone since. */
  template_id: string | null;
  /** Running hours make the quantity computed, live until the Run is final. */
  basis: QuantityBasis | null;
  segments: { start: string; end: string; kwh: number; unit_price: number }[];
  /** Material Line Items: their Material, and a copy of it as it was when priced. */
  material_id: string | null;
  material: Pick<Material, "name" | "type" | "density" | "diameter" | "price_per_gram"> | null;
  /** Follows the printer's Material used input; `length` (mm) is the measured length. */
  measured: boolean;
  length: number | null;
  /** The Slots the measured total was attributed through, as their entities reported them. */
  slots: { number: number; type: string; colour: string | null }[];
  /** Split across several Materials: this Line Item's estimated share of the measured total. */
  share: number | null;
  /** A Dose's Line Item: its Dose and where its amount came from. */
  dose_id?: string;
  dose_source?: (typeof DOSE_SOURCES)[number];
  /** What Coin-op computed, kept while the user's override counts instead. */
  computed: Pick<LineItem, "quantity" | "unit_price" | "amount"> | null;
  /** Computed values update live until the Run is final. */
  locked: boolean;
  deletable: boolean;
}

export interface RunDetail extends RunSummary {
  job_name: string | null;
  /** Coin-op learnt of the end only after the Status input or Coin-op itself was away. */
  end_reconstructed: boolean;
  /** Found in recorder history for an end reported without an open Run. */
  start_reconstructed: boolean;
  note: string | null;
  /** The printer's measured total, which corrections of split Line Items never change. */
  usage: { at: string; value: number; unit: "mm" | "g" } | null;
  line_items: LineItem[];
  /** Thumbnail, Snapshot, then uploads by time. */
  images: RunImage[];
  /** How many photos a Run takes, of which media types and how large. */
  uploads: { limit: number; types: string[]; max_bytes: number };
  projected_parts: (typeof PROJECTED_PARTS)[number][];
  /** The parts that apply but can't be projected yet, such as drying before its power
   * is learned: those with a `projected_pending.<part>` note in the translations. */
  projected_pending: Extract<
    (typeof PROJECTED_PARTS)[number],
    keyof { [K in Key as K extends `projected_pending.${infer Part}` ? Part : never]: unknown }
  >[];
  /** Whether a rest follows the Previous Run of the job the Run repeats. */
  projected_from_previous: boolean;
  subtotals: Record<Kind, number>;
}

export interface Device {
  id: string;
  name: string;
  /** The Device Type, which the Devices tab groups by: every key with a `device_type.<key>`
   * heading in the translations. */
  type: keyof { [K in Key as K extends `device_type.${infer Type}` ? Type : never]: unknown };
  /** Only an Other Device has one: the heading it is grouped under instead. */
  type_name?: string;
  capabilities: (typeof CAPABILITIES)[number][];
  /** The Device's subentry data as its flow wrote it; changed only by reconfiguring. */
  ha_settings: {
    status: { entity_id: string; attribute: string | null };
    /** Missing for a Device Type without job. */
    job?: {
      entity_id: string | null;
      attribute: string | null;
      /** Missing for Devices added before Material used existed. */
      material?: { entity_id: string; attribute: string | null; unit: string | null } | null;
      /** In Slot order; missing for Devices added before Slots existed. */
      slots?: string[];
      colour_attribute?: string | null;
      loaded_slot?: string | null;
      /** The Slot entities' attribute with the Material type, and the Material used
       * attribute with each Slot's part; missing for Devices added before them. */
      type_attribute?: string | null;
      slot_usage?: string[];
    };
    /** Missing for Devices added before images existed. */
    images?: { thumbnail: string | null; camera: string | null; snapshot: boolean };
    consumption:
      | { source: "estimate"; running_power: number; paused_power: number | null }
      /** From the Program Defaults' kWh; with none, its Runs get no Electricity Line Item. */
      | { source: "per_program" | "none" }
      | { source: "energy"; entity_id: string; attribute: string | null }
      | {
          source: "power";
          entity_id: string;
          attribute: string | null;
          /** Fills gaps in the power reports. */
          running_power: number | null;
        };
    /** Missing for a Device Type without Program. */
    program?: { entity_id: string | null; attribute: string | null };
    /** Missing for a Device Type without water. */
    water?:
      | { source: "per_program" | "none" }
      | { source: "meter" | "flow"; entity_id: string; attribute: string | null };
    /** Per kWh; missing for a Device added with electricity source none. */
    price?: NonNullable<Device["ha_settings"]["water_price"]>;
    /** Per m³; missing without water. */
    water_price?:
      | { source: "fixed"; value: number }
      | {
          source: "entity";
          entity_id: string;
          attribute: string | null;
          unit: string | null;
          factor: number | null;
        };
  };
  /** Coin-op's own settings for the Device, set in the Devices tab. */
  settings: {
    tags_for_new_runs: string[];
    automatic_templates: string[];
    default_material: string | null;
    /** What its Runs show as Cover Image unless the user picks one: the newest of this kind. */
    cover_kind: RunImage["kind"];
    /** In order; each Dose becomes a Material Line Item on Runs that dose it. */
    doses: {
      id: string;
      material_id: string;
      /** An entity reporting how much is left in g or ml; an attribute names its unit. */
      stock?: { entity_id: string; attribute: string | null; unit: string | null };
    }[];
    /** The amount per Dose id in its Material's unit; a missing one is not dosed. The
     * kWh and litres a Run takes when not measured; missing ones are not set. A Run
     * uses the row of its Program, else the Default row. */
    program_defaults: {
      default: { doses: Record<string, number>; kwh?: number; litres?: number };
      programs: Record<string, Device["settings"]["program_defaults"]["default"]>;
    };
  };
  /** What its Program input offers, then the other Programs its Runs had. */
  known_programs: string[];
}

export type RunChange = "started" | "created" | "updated" | "ended" | "deleted";
export type RunsEvent = { runs: RunSummary[] } | { change: RunChange; run: RunSummary };

/** What Runs add up to; also how much the sensor totals fall when they are deleted. */
export interface Totals {
  cost: number;
  electricity_cost: number;
  water_cost: number;
  material_cost: number;
  other_cost: number;
  material_grams: number;
  energy_kwh: number;
  water_litres: number;
  runs: number;
  running_hours: number;
  flagged_runs: number;
}

export type Dimension = "kind" | "device" | "month" | "material" | "outcome" | "tag" | "program";

/**
 * One group's values along the dimensions asked for, then its totals. Cost, grams and
 * kWh sum the group's Line Items; a Run counts once in every group holding one of its
 * Line Items, so Material and Tag groups overlap. `month` is "YYYY-MM" of the Run's
 * start in HA's time zone; `null` is "none" (no Material, no Tag, no Program, Run still
 * open).
 */
export type Group = Totals &
  Partial<{
    kind: Kind;
    device_id: string;
    device_name: string;
    month: string;
    material_id: string | null;
    material_name: string | null;
    outcome: Outcome | null;
    tag: string | null;
    program: string | null;
  }>;

/** Only combinations that have Line Items; no Runs, no groups. `only` limits them to some
 * Runs and to the Line Items of some Materials (`null` for none). */
export const getAggregates = async (
  hass: HomeAssistant,
  groupBy: Dimension[],
  only: { run_ids?: string[]; material_ids?: (string | null)[] } = {},
) =>
  (
    await hass.callWS<{ groups: Group[] }>({
      type: "coinop/aggregates/get",
      group_by: groupBy,
      ...only,
    })
  ).groups;

/** `getAggregates` of every named grouping at once. */
export async function getGroupings<const G extends Record<string, Dimension[]>>(
  hass: HomeAssistant,
  groupings: G,
) {
  const names = Object.keys(groupings) as (keyof G)[];
  const groups = await Promise.all(names.map((name) => getAggregates(hass, groupings[name])));
  return Object.fromEntries(names.map((name, index) => [name, groups[index]])) as Record<
    keyof G,
    Group[]
  >;
}

/** All Runs first, then each change; resolves to the unsubscribe function. */
export const subscribeRuns = (hass: HomeAssistant, onEvent: (event: RunsEvent) => void) =>
  hass.connection.subscribeMessage(onEvent, { type: "coinop/runs/subscribe" });

export const getRun = async (hass: HomeAssistant, runId: string) =>
  (await hass.callWS<{ run: RunDetail }>({ type: "coinop/runs/get", run_id: runId })).run;

const runResult = async (hass: HomeAssistant, msg: Message) =>
  (await hass.callWS<{ run: RunDetail }>(msg)).run;

/** Start, end and Outcome only once the Run is finalised; no change recomputes a cost. */
export const updateRun = (
  hass: HomeAssistant,
  runId: string,
  changes: Partial<
    Pick<
      RunDetail,
      "name" | "note" | "started" | "ended" | "outcome" | "part_count" | "program" | "tags"
    >
  >,
) => runResult(hass, { type: "coinop/runs/update", run_id: runId, ...changes });

/** A Run made by hand, final at once. */
export const createRun = (
  hass: HomeAssistant,
  run: Pick<RunDetail, "device_id" | "name" | "started" | "ended" | "outcome" | "tags"> &
    Partial<Pick<RunDetail, "program">>,
) => runResult(hass, { type: "coinop/runs/create", ...run });

export const clearFlag = (hass: HomeAssistant, runId: string, flag: string) =>
  runResult(hass, { type: "coinop/runs/clear_flag", run_id: runId, flag });

/** End Run now: the open Run ends as Unknown and is finalised. */
export const endRun = (hass: HomeAssistant, runId: string) =>
  runResult(hass, { type: "coinop/runs/end", run_id: runId });

/** Multipart, as the websocket caps messages; a refusal throws its `code`. */
export const uploadImages = async (hass: HomeAssistant, runId: string, files: File[]) => {
  const body = new FormData();
  for (const file of files) body.append("file", file);
  const response = await hass.fetchWithAuth(`/api/coinop/runs/${runId}/images`, {
    method: "POST",
    body,
  });
  const result = (await response.json().catch(() => ({}))) as {
    images?: RunImage[];
    code?: string;
  };
  if (!response.ok || !result.images) throw new Error(result.code ?? "failed");
  return result.images;
};

/** Until that image is deleted; then the Cover Image falls back to the rule. */
export const setCover = (hass: HomeAssistant, runId: string, imageId: string) =>
  runResult(hass, { type: "coinop/images/set_cover", run_id: runId, image_id: imageId });

export const deleteImage = (hass: HomeAssistant, runId: string, imageId: string) =>
  runResult(hass, { type: "coinop/images/delete", run_id: runId, image_id: imageId });

type Entered = Partial<
  Pick<LineItem, "label" | "unit" | "quantity" | "unit_price" | "amount" | "material_id">
>;

/** An amount back-computes the unit price; a computed Line Item becomes manual.
 * A new Material re-prices the Line Item and reweighs its measured length; between a
 * Material bought by the piece and one by weight only the unit changes. */
export const updateLineItem = (
  hass: HomeAssistant,
  runId: string,
  lineItemId: string,
  changes: Entered,
) =>
  runResult(hass, {
    type: "coinop/line_items/update",
    run_id: runId,
    line_item_id: lineItemId,
    ...changes,
  });

export const resetLineItem = (hass: HomeAssistant, runId: string, lineItemId: string) =>
  runResult(hass, { type: "coinop/line_items/reset", run_id: runId, line_item_id: lineItemId });

/** A Material Line Item names its Material and counts g or ml (pcs for one bought by
 * the piece) at its current price; an Electricity one counts kWh and a Water one litres,
 * one of each per Run. */
export const addLineItem = (hass: HomeAssistant, runId: string, item: Entered & { kind: Kind }) =>
  runResult(hass, { type: "coinop/line_items/add", run_id: runId, ...item });

/** A copy of the template; `quantity` replaces an entered default quantity. */
export const addTemplateLineItem = (
  hass: HomeAssistant,
  runId: string,
  templateId: string,
  quantity?: number,
) =>
  runResult(hass, {
    type: "coinop/line_items/add_template",
    run_id: runId,
    template_id: templateId,
    ...(quantity === undefined ? {} : { quantity }),
  });

/** Computed Line Items have no label of their own, so they need `label`. */
export const saveAsTemplate = async (
  hass: HomeAssistant,
  runId: string,
  lineItemId: string,
  label?: string,
) =>
  (
    await hass.callWS<{ template: LineItemTemplate }>({
      type: "coinop/line_items/save_as_template",
      run_id: runId,
      line_item_id: lineItemId,
      ...(label === undefined ? {} : { label }),
    })
  ).template;

export const deleteLineItem = (hass: HomeAssistant, runId: string, lineItemId: string) =>
  runResult(hass, { type: "coinop/line_items/delete", run_id: runId, line_item_id: lineItemId });

export const previewDelete = async (hass: HomeAssistant, runIds: string[]) =>
  (await hass.callWS<{ drop: Totals }>({ type: "coinop/runs/delete_preview", run_ids: runIds }))
    .drop;

export const deleteRuns = (hass: HomeAssistant, runIds: string[]) =>
  hass.callWS<{ drop: Totals }>({ type: "coinop/runs/delete", run_ids: runIds });

export const previewMerge = (hass: HomeAssistant, runIds: string[]) =>
  hass.callWS<
    Pick<RunSummary, "started" | "outcome" | "running_seconds" | "total"> & {
      ended: string;
      material_grams: number;
    }
  >({ type: "coinop/runs/merge_preview", run_ids: runIds });

/** Into the earliest, which comes back; the others are deleted. */
export const mergeRuns = (hass: HomeAssistant, runIds: string[]) =>
  runResult(hass, { type: "coinop/runs/merge", run_ids: runIds });

/** Removes, then adds Tags on every Run; Tags to add that don't exist yet are created. */
export const tagRuns = (
  hass: HomeAssistant,
  runIds: string[],
  { add, remove }: { add: string[]; remove: string[] },
) => hass.callWS<Record<string, never>>({ type: "coinop/runs/tag", run_ids: runIds, add, remove });

export const STATEMENT_DETAILS = ["detailed", "compact"] as const;
export const STATEMENT_LANGUAGES = ["en", "de"] as const;

/** The only option with a server-side default: the hub's Markup in %. */
export const getStatementDefaults = (hass: HomeAssistant) =>
  hass.callWS<{ markup: number }>({ type: "coinop/cost_statement/defaults" });

/** The signed path to download the PDF from, briefly; a null title means the default. */
export const createStatement = async (
  hass: HomeAssistant,
  runIds: string[],
  options: {
    title: string | null;
    note: string | null;
    detail: (typeof STATEMENT_DETAILS)[number];
    /** Each Run's Cover Image, in a Detailed statement. */
    images: boolean;
    language: (typeof STATEMENT_LANGUAGES)[number];
    markup: number;
  },
) =>
  (
    await hass.callWS<{ path: string }>({
      type: "coinop/cost_statement/create",
      run_ids: runIds,
      ...options,
    })
  ).path;
/** Names a Tag doesn't exist under yet are created. */
export const updateDeviceSettings = async (
  hass: HomeAssistant,
  deviceId: string,
  settings: Partial<Device["settings"]>,
) =>
  (
    await hass.callWS<{ settings: Device["settings"] }>({
      type: "coinop/devices/update_settings",
      device_id: deviceId,
      settings,
    })
  ).settings;

/** The mean measured kWh and litres of the Device's Completed Runs and how many Runs
 * that is, per Program row; the Default row's from Runs whose Program has no row. */
export const getMeasuredSuggestions = async (hass: HomeAssistant, deviceId: string) => {
  type Row = Partial<Record<"kwh" | "litres", { mean: number; runs: number }>>;
  return (
    await hass.callWS<{ suggestions: { default: Row; programs: Record<string, Row> } }>({
      type: "coinop/devices/measured_suggestions",
      device_id: deviceId,
    })
  ).suggestions;
};

/** A name another Tag has, ignoring case, is that Tag; resolves to the resulting Tag. */
export const createTag = async (hass: HomeAssistant, name: string) =>
  (await hass.callWS<{ tag: string }>({ type: "coinop/tags/create", name })).tag;

/** Renaming to another Tag's name merges both; resolves to the resulting Tag. */
export const renameTag = async (hass: HomeAssistant, tag: string, name: string) =>
  (await hass.callWS<{ tag: string }>({ type: "coinop/tags/rename", tag, name })).tag;

/** Removes the Tag from every Run and Device. */
export const deleteTag = (hass: HomeAssistant, tag: string) =>
  hass.callWS<Record<string, never>>({ type: "coinop/tags/delete", tag });

/** Current Devices only; a Run whose `device_id` isn't listed belongs to a removed Device. */
export const listDevices = async (hass: HomeAssistant) =>
  (await hass.callWS<{ devices: Device[] }>({ type: "coinop/devices/list" })).devices;

export const MATERIAL_FORMS = [
  "filament",
  "resin",
  "detergent",
  "fabric_softener",
  "laundry_additive",
  "dishwasher_product",
  "beverage_ingredient",
  "other",
] as const;
export type MaterialForm = (typeof MATERIAL_FORMS)[number];
export const PACK_UNITS = ["g", "ml", "pcs"] as const;
export type PackUnit = (typeof PACK_UNITS)[number];

/** What a Material is made of; `update` takes any part of it. One bought by the
 * piece ("pcs") has no density. */
export interface MaterialFields {
  name: string;
  form: MaterialForm;
  type: string;
  density: number | null;
  vendor: string | null;
  colour: string | null;
  diameter: number | null;
  default_for_type: boolean;
  price: { source: "fixed"; pack_price: number; pack_size: number; pack_unit: PackUnit };
}

export interface Material extends Omit<MaterialFields, "price"> {
  id: string;
  archived: boolean;
  /** A Material from Spoolman keeps the last price per gram read; `pack_price` per
   * `pack_weight` g is what Spoolman prices it by now (null while it has no price). */
  price:
    | MaterialFields["price"]
    | {
        source: "spoolman";
        filament_id: number;
        per_gram: number | null;
        pack_price: number | null;
        pack_weight: number | null;
      };
  /** Exactly one is set: per piece when bought by the piece, else per gram. */
  price_per_gram: number | null;
  price_per_piece: number | null;
}

/** A Spoolman Filament an own Material can be merged into; `name` is the Material's
 * name it would give. */
export interface Filament {
  id: number;
  name: string;
  vendor: string | null;
  type: string | null;
  colour: string | null;
  price_per_gram: number | null;
}

/** Reading Spoolman brings the Materials up to date; `merges` are the own Materials with
 * the Filaments waiting to be merged into them, best match first. */
export type SpoolmanState = {
  status: "ok" | "unreachable" | "not_configured";
  merges: { material_id: string; candidates: Filament[] }[];
};

export interface MaterialType {
  type: string;
  form: MaterialForm;
  density: number | null;
  pack_unit: PackUnit;
}

export interface LineItemTemplate {
  id: string;
  label: string;
  unit: string;
  unit_price: number;
  /** Not used with running hours. */
  default_quantity: number;
  basis: QuantityBasis;
}

export type TemplateFields = Omit<LineItemTemplate, "id">;

/** Tags are alphabetical; Runs and Devices name them. */
export type Catalog = { materials: Material[]; tags: string[]; templates: LineItemTemplate[] };

/** Every catalogue in the first event; afterwards only the one that changed. */
export const subscribeCatalog = (hass: HomeAssistant, onEvent: (event: Partial<Catalog>) => void) =>
  hass.connection.subscribeMessage(onEvent, { type: "coinop/catalog/subscribe" });

export const getMaterialTypes = async (hass: HomeAssistant) =>
  (await hass.callWS<{ types: MaterialType[] }>({ type: "coinop/materials/types" })).types;

export const createMaterial = (hass: HomeAssistant, material: MaterialFields) =>
  hass.callWS<{ material: Material }>({ type: "coinop/materials/create", material });

export const readSpoolman = (hass: HomeAssistant) =>
  hass.callWS<SpoolmanState>({ type: "coinop/spoolman/read" });

/** Each pick merges its Material into the Filament, or keeps it own (null). Answers
 * `not_allowed` when a pick no longer waits, `spoolman_unreachable` without Spoolman. */
export const mergeSpoolman = (
  hass: HomeAssistant,
  picks: { material_id: string; filament_id: number | null }[],
) => hass.callWS<SpoolmanState>({ type: "coinop/spoolman/merge", picks });

/** A Material from Spoolman takes only `default_for_type`. */
export const updateMaterial = (
  hass: HomeAssistant,
  materialId: string,
  material: Partial<MaterialFields>,
) =>
  hass.callWS<{ material: Material }>({
    type: "coinop/materials/update",
    material_id: materialId,
    material,
  });

export const archiveMaterial = (hass: HomeAssistant, materialId: string) =>
  hass.callWS<{ material: Material }>({
    type: "coinop/materials/archive",
    material_id: materialId,
  });

export const restoreMaterial = (hass: HomeAssistant, materialId: string) =>
  hass.callWS<{ material: Material }>({
    type: "coinop/materials/restore",
    material_id: materialId,
  });

/** `deleted` is false when Runs use the Material: it was archived instead. */
export const deleteMaterial = async (hass: HomeAssistant, materialId: string) =>
  (
    await hass.callWS<{ deleted: boolean }>({
      type: "coinop/materials/delete",
      material_id: materialId,
    })
  ).deleted;

export const createTemplate = (hass: HomeAssistant, template: TemplateFields) =>
  hass.callWS<{ template: LineItemTemplate }>({ type: "coinop/templates/create", template });

/** Runs keep their copies; only Line Items added afterwards follow. */
export const updateTemplate = (
  hass: HomeAssistant,
  templateId: string,
  template: Partial<TemplateFields>,
) =>
  hass.callWS<{ template: LineItemTemplate }>({
    type: "coinop/templates/update",
    template_id: templateId,
    template,
  });

/** Runs keep their copies; Devices stop adding it automatically. */
export const deleteTemplate = (hass: HomeAssistant, templateId: string) =>
  hass.callWS<Record<string, never>>({
    type: "coinop/templates/delete",
    template_id: templateId,
  });
