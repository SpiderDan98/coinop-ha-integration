// The Runs tab's list: filters and the Runs as gallery or table, as this browser last
// chose. Filter and selection belong to the Runs tab, which keeps the filter in the URL.
import { mdiCloseBox, mdiMagnify, mdiTableLarge, mdiViewGridOutline } from "@mdi/js";
import { LitElement, css, html, nothing, unsafeCSS, type PropertyValues } from "lit";
import { customElement, property, state } from "lit/decorators.js";
import { live } from "lit/directives/live.js";
import { repeat } from "lit/directives/repeat.js";
import type { Device, RunSummary } from "./api";
import { formatter, type Format } from "./format";
import { followLink, inNewTab, navigate, type HomeAssistant } from "./hass";
import { localize, type Localize } from "./localize";
import { LongPress } from "./long-press";
import { Pagination, pagerStyles } from "./pagination";
import {
  DEFAULT_SORT,
  NO_FILTER,
  OUTCOME_FILTERS,
  matches,
  programmed,
  selectable,
  sorted,
  type Filter,
} from "./runs-query";
import "./run-image";
import { deviceName, flagLabel, outcomeChip, runCount, runName } from "./run-parts";
import { runTile, tileStyles } from "./run-tile";
import { RunsTotal } from "./runs-total";
import { shared } from "./styles";
import { table, tableStyles } from "./table";
import { sortTags, tagChip } from "./tag-input";

const VIEWS = ["gallery", "table"] as const;
const VIEW_KEY = "coinop-runs-view";
// Programs are trimmed, so a blank value can't be one.
const NO_PROGRAM = " ";

/** The view this browser last chose; the gallery without one. */
function storedView() {
  try {
    return VIEWS.find((view) => view === localStorage.getItem(VIEW_KEY)) ?? "gallery";
  } catch {
    return "gallery";
  }
}

@customElement("coinop-run-list")
export class RunList extends LitElement {
  @property({ attribute: false }) hass!: HomeAssistant;
  @property({ attribute: false }) runs: RunSummary[] = [];
  /** Current Devices; Runs of any other Device are shown as removed. */
  @property({ attribute: false }) devices?: Device[];
  /** Every Tag there is, offered in the Tag filter. */
  @property({ attribute: false }) tags: string[] = [];
  /** Where Run pages live, e.g. "/coinop". */
  @property({ attribute: false }) basePath = "";
  @property({ type: Boolean, reflect: true }) narrow = false;
  @property({ attribute: false }) filter = NO_FILTER;
  @property({ attribute: false }) sort = DEFAULT_SORT;
  @property({ attribute: false }) selected: ReadonlySet<string> = new Set();

  @state() private view = storedView();
  private readonly total = new RunsTotal(this);
  private readonly pages = new Pagination(this);
  private all: RunSummary[] = [];
  private shown: RunSummary[] = [];
  /** The Run last picked or unpicked, where a Shift+click range starts. */
  private anchor?: string;

  constructor() {
    super();
    new LongPress(this, "data-pick", (id) => {
      const run = this.shown.find((candidate) => candidate.id === id);
      if (run) this.pick(run, !this.selected.has(id), false);
    });
  }

  override connectedCallback() {
    super.connectedCallback();
    document.addEventListener("click", this.closeTagFilter);
    this.addEventListener("mousedown", this.keepTextUnselected);
  }

  override disconnectedCallback() {
    super.disconnectedCallback();
    document.removeEventListener("click", this.closeTagFilter);
    this.removeEventListener("mousedown", this.keepTextUnselected);
  }

  // Shift+click on a Run picks a range; left alone, the browser would select text too.
  private keepTextUnselected = (event: MouseEvent) => {
    const onRun = event
      .composedPath()
      .some((node) => node instanceof Element && node.hasAttribute("data-pick"));
    if (event.shiftKey && onRun) event.preventDefault();
  };

  private closeTagFilter = (event: Event) => {
    const details = this.renderRoot.querySelector<HTMLDetailsElement>("details.tag-filter");
    if (details?.open && !event.composedPath().includes(details)) details.open = false;
  };

  protected override willUpdate(changed: PropertyValues<this>) {
    const inputs = ["runs", "filter", "sort", "devices", "hass"] as const;
    if (!inputs.some((name) => changed.has(name))) return;
    if (changed.has("filter") || changed.has("sort")) this.pages.reset();
    const t = localize(this.hass);
    const format = formatter(this.hass);
    this.all = sorted(this.runs, this.sort, t, this.devices);
    this.shown = this.all.filter((run) => matches(run, this.filter, t, format, this.devices));
    this.total.load(this.hass, this.shown);
  }

  private setFilter(changes: Partial<Filter>) {
    this.dispatchEvent(
      new CustomEvent("filter-changed", { detail: { ...this.filter, ...changes } }),
    );
  }

  private select(selected: Set<string>) {
    this.dispatchEvent(new CustomEvent("selection-changed", { detail: selected }));
  }

  private show(view: (typeof VIEWS)[number]) {
    this.view = view;
    try {
      localStorage.setItem(VIEW_KEY, view);
    } catch {
      // Private mode or storage switched off: the choice lasts until the page is left.
    }
  }

  /** Picks or unpicks a Run, or with `range` every final Run shown from the anchor to it. */
  private pick(run: RunSummary, on: boolean, range: boolean) {
    const from = range ? this.shown.findIndex((candidate) => candidate.id === this.anchor) : -1;
    const to = this.shown.indexOf(run);
    const runs =
      from < 0 || to < 0
        ? [run]
        : this.shown.slice(Math.min(from, to), Math.max(from, to) + 1).filter(selectable);
    this.anchor = run.id;
    const selected = new Set(this.selected);
    for (const { id } of runs) {
      if (on) selected.add(id);
      else selected.delete(id);
    }
    this.select(selected);
  }

  /** Selects every final Run the filter shows, or clears them if all are selected. */
  private selectAll(runs: RunSummary[]) {
    const ids = runs.filter(selectable).map((run) => run.id);
    const selected = new Set(this.selected);
    const all = ids.every((id) => selected.has(id));
    for (const id of ids) {
      if (all) selected.delete(id);
      else selected.add(id);
    }
    this.select(selected);
  }

  // Options are rendered after their select, so an option added in this render (a month
  // picked in the chart) can only be chosen once it exists.
  protected override updated() {
    const values = {
      ".device-filter": this.filter.deviceId,
      ".month-filter": this.filter.month,
      ".outcome-filter": this.filter.outcome,
      ".program-filter": this.filter.noProgram ? NO_PROGRAM : this.filter.program,
    };
    for (const [selector, value] of Object.entries(values)) {
      const select = this.renderRoot.querySelector<HTMLSelectElement>(selector);
      if (select) select.value = value;
    }
  }

  override render() {
    const t = localize(this.hass);
    const format = formatter(this.hass);
    const { all, shown: runs } = this;
    const total = this.total.cost;
    return html`
      <div class="head row between">
        <span class="muted"
          >${runCount(runs.length, t)}${total === undefined ? nothing : ` · ${format.money(total)}`}</span
        >
        ${
          runs.some(selectable)
            ? html`<ha-button
                class="small select-all"
                appearance="plain"
                @click=${() => this.selectAll(runs)}
              >
                ${t("runs.select_all")}
              </ha-button>`
            : nothing
        }
        ${this.renderToggle(t)}
      </div>
      ${all.length ? this.renderFilters(all, t, format) : ""}
      ${
        !runs.length
          ? html`<p class="muted empty">${t(all.length ? "runs.no_match" : "runs.empty")}</p>`
          : this.view === "table"
            ? this.renderTable(runs, t, format)
            : html`<div class="gallery">
                  ${repeat(
                    this.pages.of(runs),
                    (run) => run.id,
                    (run) =>
                      runTile(
                        run,
                        {
                          hass: this.hass,
                          devices: this.devices,
                          basePath: this.basePath,
                          t,
                          format,
                        },
                        selectable(run)
                          ? {
                              selected: this.selected.has(run.id),
                              picking: this.selected.size > 0,
                              toggle: (on, range) => this.pick(run, on, range),
                            }
                          : undefined,
                      ),
                  )}
                </div>
                ${this.pages.controls(runs.length, t)}`
      }
    `;
  }

  private renderToggle(t: Localize) {
    const icons = { gallery: mdiViewGridOutline, table: mdiTableLarge };
    return html`<div class="view-toggle" role="group" aria-label=${t("runs.view")}>
      ${VIEWS.map(
        (view) =>
          html`<button
            class="show-${view}"
            aria-pressed=${this.view === view ? "true" : "false"}
            aria-label=${t(`runs.view_${view}`)}
            title=${t(`runs.view_${view}`)}
            @click=${() => this.show(view)}
          >
            <ha-svg-icon .path=${icons[view]}></ha-svg-icon>
          </button>`,
      )}
    </div>`;
  }

  private renderTable(runs: RunSummary[], t: Localize, format: Format) {
    return table({
      name: "runs",
      columns: this.narrow
        ? [
            {},
            { label: t("run.name"), sort: "name" },
            { label: t("run.total"), num: true, sort: "total" },
          ]
        : [
            {},
            {},
            { label: t("run.name"), sort: "name" },
            { label: t("run.device"), sort: "device" },
            { label: t("runs.start"), sort: "start" },
            { label: t("runs.duration"), num: true, sort: "duration" },
            { label: t("run.outcome") },
            { label: t("run.tags") },
            { label: t("runs.flags") },
            { label: t("run.total"), num: true, sort: "total" },
            { label: t("runs.per_part"), num: true, sort: "per_part" },
          ],
      sort: this.sort,
      onSort: (sort) => this.dispatchEvent(new CustomEvent("sort-changed", { detail: sort })),
      rows: repeat(
        this.pages.of(runs),
        (run) => run.id,
        (run) => this.renderRow(run, t, format),
      ),
      pager: this.pages.controls(runs.length, t),
    });
  }

  private renderRow(run: RunSummary, t: Localize, format: Format) {
    const path = `${this.basePath}/run/${run.id}`;
    const selected = this.selected.has(run.id);
    const pickable = selectable(run);
    // While Runs are picked a click picks this one too, unless it asks for a new tab.
    const picks = (event: MouseEvent) => pickable && this.selected.size > 0 && !inNewTab(event);
    const pick = html`<td class="pick-cell">
      ${
        pickable
          ? html`<input
              type="checkbox"
              class="pick"
              aria-label=${t("runs.select", { name: runName(run, t) })}
              .checked=${selected}
              @click=${(event: MouseEvent) =>
                this.pick(run, (event.target as HTMLInputElement).checked, event.shiftKey)}
            />`
          : nothing
      }
    </td>`;
    const name = html`<a
      href=${path}
      @click=${(event: MouseEvent) => picks(event) || followLink(event)}
      >${runName(run, t)}</a
    >`;
    // The whole row opens the Run, or picks it in the checkbox cell or while Runs are picked.
    const open = (event: MouseEvent) => {
      const within = (test: (target: EventTarget) => boolean) => event.composedPath().some(test);
      if (within((target) => target instanceof HTMLInputElement)) return;
      const inCell = within(
        (target) => target instanceof HTMLElement && target.classList.contains("pick-cell"),
      );
      if (picks(event) || (pickable && inCell)) {
        event.preventDefault();
        this.pick(run, !selected, event.shiftKey);
      } else if (!inCell && !within((target) => target instanceof HTMLAnchorElement))
        navigate(path);
    };
    const data = pickable ? run.id : nothing;
    if (this.narrow)
      return html`<tr class="run ${selected ? "selected" : ""}" data-pick=${data} @click=${open}>
        ${pick}
        <td class="name">
          <div class="strong">${name}</div>
          <div class="muted small">
            ${deviceName(run, this.devices, t)} · ${format.date(run.started)}
          </div>
        </td>
        <td class="num">${format.money(run.total)}</td>
      </tr>`;
    return html`<tr class="run ${selected ? "selected" : ""}" data-pick=${data} @click=${open}>
      ${pick}
      <td class="cover">
        <coinop-run-image .hass=${this.hass} .src=${run.cover?.tile_url}></coinop-run-image>
      </td>
      <td class="name strong">${name}</td>
      <td>${deviceName(run, this.devices, t)}</td>
      <td class="nowrap">${format.dateTime(run.started)}</td>
      <td class="num">${format.duration(run.running_seconds)}</td>
      <td>${outcomeChip(run, t)}</td>
      <td><div class="tags">${run.tags.map(tagChip)}</div></td>
      <td class="nowrap">
        ${
          run.flags.length
            ? html`<span title=${run.flags.map((flag) => flagLabel(flag, t)).join("\n")}
                >⚑ ${run.flags.length}</span
              >`
            : nothing
        }
      </td>
      <td class="num">${format.money(run.total)}</td>
      <td class="num">
        ${run.part_count !== null && run.cost_per_part !== null && run.part_count > 1 ? format.money(run.cost_per_part) : nothing}
      </td>
    </tr>`;
  }

  private renderFilters(runs: RunSummary[], t: Localize, format: Format) {
    const devices = new Map(this.devices?.map((device) => [device.id, device.name]));
    for (const run of runs) {
      if (!devices.has(run.device_id)) devices.set(run.device_id, deviceName(run, this.devices, t));
    }
    const months = [
      ...new Set([this.filter.month, ...runs.map((run) => format.month(run.started))]),
    ]
      .filter(Boolean)
      .sort()
      .reverse();
    const value = (event: Event) => (event.target as HTMLInputElement | HTMLSelectElement).value;
    return html`<div class="filters row">
      <div class="search">
        <ha-svg-icon .path=${mdiMagnify}></ha-svg-icon>
        <input
          type="search"
          class="name-filter"
          placeholder=${t("runs.search")}
          aria-label=${t("runs.search")}
          .value=${this.filter.name}
          @input=${(event: Event) => this.setFilter({ name: value(event) })}
        />
      </div>
      ${
        devices.size > 1 || this.filter.deviceId
          ? html`<select
              class="device-filter"
              aria-label=${t("runs.filter_device")}
              @change=${(event: Event) => this.setFilter({ deviceId: value(event) })}
            >
              <option value="">${t("runs.all_devices")}</option>
              ${[...devices].map(([id, name]) => html`<option value=${id}>${name}</option>`)}
            </select>`
          : nothing
      }
      ${
        months.length > 1 || this.filter.month
          ? html`<select
              class="month-filter"
              aria-label=${t("runs.filter_month")}
              @change=${(event: Event) => this.setFilter({ month: value(event) })}
            >
              <option value="">${t("runs.all_months")}</option>
              ${months.map(
                (month) => html`<option value=${month}>${format.monthName(month)}</option>`,
              )}
            </select>`
          : nothing
      }
      <select
        class="outcome-filter"
        aria-label=${t("runs.filter_outcome")}
        @change=${(event: Event) => this.setFilter({ outcome: value(event) as Filter["outcome"] })}
      >
        <option value="">${t("runs.any_outcome")}</option>
        ${OUTCOME_FILTERS.map(
          (outcome) =>
            html`<option value=${outcome}>
              ${t(outcome === "failed_cancelled" ? "runs.failed_cancelled" : `outcome.${outcome}`)}
            </option>`,
        )}
      </select>
      ${this.renderProgramFilter(runs, t)} ${this.renderTagFilter(runs, t)}
      <label class="flagged-filter">
        <input
          type="checkbox"
          .checked=${this.filter.flagged}
          @change=${(event: Event) =>
            this.setFilter({ flagged: (event.target as HTMLInputElement).checked })}
        />⚑ ${t("runs.flagged_only")}
      </label>
    </div>`;
  }

  private renderProgramFilter(runs: RunSummary[], t: Localize) {
    const { program, noProgram } = this.filter;
    if (!program && !noProgram && !runs.some((run) => programmed(run, this.devices)))
      return nothing;
    const programs = [...new Set([program, ...runs.map((run) => run.program ?? "")])]
      .filter(Boolean)
      .sort((a, b) => a.localeCompare(b));
    return html`<select
      class="program-filter"
      aria-label=${t("runs.filter_program")}
      @change=${(event: Event) => {
        const value = (event.target as HTMLSelectElement).value;
        this.setFilter(
          value === NO_PROGRAM
            ? { program: "", noProgram: true }
            : { program: value, noProgram: false },
        );
      }}
    >
      <option value="">${t("runs.all_programs")}</option>
      ${programs.map((name) => html`<option .value=${name}>${name}</option>`)}
      <option .value=${NO_PROGRAM}>${t("runs.no_program")}</option>
    </select>`;
  }

  private renderTagFilter(runs: RunSummary[], t: Localize) {
    const tags = sortTags([...new Set([...this.tags, ...runs.flatMap((run) => run.tags)])]);
    if (!tags.length && !this.filter.untagged) return nothing;
    const { tags: included, notTags: excluded } = this.filter;
    const chosen = [
      ...(this.filter.untagged ? [t("runs.no_tag")] : []),
      ...tags.filter((tag) => included.includes(tag)),
      ...tags.filter((tag) => excluded.includes(tag)).map((tag) => t("runs.not_tag", { tag })),
    ];
    // A Tag cycles: off, included, excluded, off.
    const toggle = (event: Event) => {
      const box = event.target as HTMLInputElement;
      if (box.classList.contains("no-tag")) return this.setFilter({ untagged: box.checked });
      const tag = box.value;
      const others = (list: string[]) => list.filter((name) => name !== tag);
      if (excluded.includes(tag)) this.setFilter({ notTags: others(excluded) });
      else if (included.includes(tag))
        this.setFilter({ tags: others(included), notTags: [...excluded, tag] });
      else this.setFilter({ tags: [...included, tag] });
    };
    return html`<details
      class="tag-filter"
      aria-label=${t("runs.filter_tags")}
      @keydown=${(event: KeyboardEvent) => {
        if (event.key === "Escape") (event.currentTarget as HTMLDetailsElement).open = false;
      }}
    >
      <summary>${chosen.length ? chosen.join(", ") : t("runs.all_tags")}</summary>
      <div class="options" @change=${toggle}>
        <label
          ><input type="checkbox" class="no-tag" .checked=${this.filter.untagged} />${t(
            "runs.no_tag",
          )}</label
        >
        ${tags.map((tag) => {
          const out = excluded.includes(tag);
          // live(): a click ticks the box before the filter decides, e.g. from excluded to off.
          return html`<label class=${out ? "excluded" : ""}
            ><input
              type="checkbox"
              class=${out ? "excluded" : ""}
              .value=${tag}
              .checked=${live(included.includes(tag) && !out)}
              aria-label=${out ? t("runs.tag_excluded", { tag }) : nothing}
            />${tag}</label
          >`;
        })}
        <p class="muted small hint">${t("runs.tag_filter_hint")}</p>
      </div>
    </details>`;
  }

  static override styles = [
    shared,
    tileStyles,
    tableStyles,
    pagerStyles,
    css`
      .head {
        margin: 0 0 12px;
      }
      .gallery + .pager {
        margin-top: 8px;
      }
      .view-toggle {
        display: flex;
        border: 1px solid var(--outline-color, var(--divider-color, rgba(0, 0, 0, 0.12)));
        border-radius: 10px;
        overflow: hidden;
      }
      .view-toggle button {
        display: grid;
        place-items: center;
        width: 40px;
        height: 32px;
        padding: 0;
        border: 0;
        cursor: pointer;
        color: var(--secondary-text-color);
        background: var(--card-background-color, #fff);
        --mdc-icon-size: 20px;
      }
      .view-toggle button[aria-pressed="true"] {
        color: var(--primary-color);
        background: color-mix(in srgb, var(--primary-color, #03a9f4) 12%, transparent);
      }
      .view-toggle button:focus-visible {
        outline: 2px solid var(--primary-color);
        outline-offset: -2px;
      }
      tr.run {
        cursor: pointer;
      }
      tr.run:hover td {
        background: var(--secondary-background-color, #ededed);
      }
      tr.run.selected td {
        background: color-mix(in srgb, var(--primary-color, #03a9f4) 10%, transparent);
      }
      tr.run a {
        color: inherit;
      }
      .pick-cell {
        width: 20px;
      }
      /* A long press picks the Run: no link preview or text selection on top. */
      tr.run[data-pick] {
        -webkit-touch-callout: none;
      }
      @media (hover: none) {
        tr.run[data-pick] {
          user-select: none;
          -webkit-user-select: none;
        }
      }
      .pick-cell .pick {
        width: 18px;
        height: 18px;
        margin: 0;
        cursor: pointer;
      }
      .cover coinop-run-image {
        width: 56px;
        border-radius: 6px;
        overflow: hidden;
      }
      .nowrap {
        white-space: nowrap;
      }
      .runs .tags {
        display: flex;
        gap: 4px;
        flex-wrap: wrap;
      }
      .select-all {
        margin-left: auto;
      }
      .filters {
        margin-bottom: 12px;
      }
      /* Outlined like the search and filter controls above HA's data tables. */
      .filters input[type="search"],
      .filters select,
      .tag-filter summary,
      .flagged-filter {
        height: 40px;
        min-height: 0;
        font: inherit;
        color: inherit;
        background-color: var(--card-background-color, #fff);
        border: 1px solid var(--outline-color, var(--divider-color, rgba(0, 0, 0, 0.12)));
        border-radius: 10px;
        padding: 0 12px;
        max-width: 100%;
        box-sizing: border-box;
        box-shadow: none;
      }
      .filters select {
        padding-inline-end: 34px;
      }
      /* The tag filter opens like the selects beside it. */
      .tag-filter summary::after {
        content: "";
        position: absolute;
        inset-inline-end: 12px;
        top: 50%;
        translate: 0 -25%;
        border: 5px solid transparent;
        border-top-color: var(--secondary-text-color, #727272);
        border-bottom: 0;
      }
      .filters input[type="search"]:focus-visible,
      .filters select:focus-visible,
      .tag-filter summary:focus-visible {
        outline: none;
        border-color: var(--primary-color);
      }
      .search {
        position: relative;
        flex: 1 1 240px;
        max-width: 480px;
      }
      .search ha-svg-icon {
        position: absolute;
        inset-inline-start: 10px;
        top: 50%;
        translate: 0 -50%;
        --mdc-icon-size: 20px;
        color: var(--secondary-text-color);
        pointer-events: none;
      }
      .filters input[type="search"] {
        width: 100%;
        padding-inline-start: 38px;
      }
      .flagged-filter {
        display: flex;
        align-items: center;
        gap: 6px;
        cursor: pointer;
      }
      :host([narrow]) .search {
        flex-basis: 100%;
        max-width: none;
      }
      .tag-filter {
        position: relative;
      }
      .tag-filter summary {
        position: relative;
        display: block;
        line-height: 38px;
        padding-inline-end: 34px;
        cursor: pointer;
        max-width: 260px;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .tag-filter .options {
        position: absolute;
        z-index: 3;
        display: flex;
        flex-direction: column;
        gap: 4px;
        min-width: 180px;
        max-height: 320px;
        overflow-y: auto;
        margin-top: 4px;
        padding: 8px 10px;
        border: 1px solid var(--divider-color, rgba(0, 0, 0, 0.12));
        border-radius: 6px;
        background: var(--card-background-color, #fff);
        box-shadow: 0 2px 6px rgba(0, 0, 0, 0.15);
      }
      .tag-filter label {
        display: flex;
        gap: 6px;
        align-items: center;
        white-space: nowrap;
      }
      .tag-filter label.excluded {
        text-decoration: line-through;
        color: var(--secondary-text-color);
      }
      /* A crossed box, unlike the tick and the Tags dialog's dash. */
      .tag-filter input.excluded {
        appearance: none;
        flex: none;
        width: 13px;
        height: 13px;
        margin: 3px 3px 3px 4px;
        background-color: var(--error-color, #db4437);
        mask: url("data:image/svg+xml,${unsafeCSS(
            encodeURIComponent(
              `<svg xmlns="http://www.w3.org/2000/svg" viewBox="3 3 18 18"><path d="${mdiCloseBox}"/></svg>`,
            ),
          )}")
          center / contain no-repeat;
        cursor: pointer;
      }
      .tag-filter label:has(input.excluded:focus-visible) {
        outline: 2px solid var(--primary-color);
        outline-offset: 2px;
        border-radius: 4px;
      }
      .tag-filter .hint {
        margin: 4px 0 0;
        white-space: normal;
      }
    `,
  ];
}

declare global {
  interface HTMLElementTagNameMap {
    "coinop-run-list": RunList;
  }
}
