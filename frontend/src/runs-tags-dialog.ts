// A dashed Tag stays on each Run as it is, so one save can't drop it from some by mistake.
import { LitElement, css, html, nothing } from "lit";
import { customElement, property, state } from "lit/decorators.js";
import { tagRuns, type RunSummary } from "./api";
import { formDialog } from "./dialog";
import { checkbox, field } from "./fields";
import type { HomeAssistant } from "./hass";
import { localize } from "./localize";
import { shared } from "./styles";
import { sortTags } from "./tag-input";

@customElement("coinop-runs-tags-dialog")
export class RunsTagsDialog extends LitElement {
  @property({ attribute: false }) hass!: HomeAssistant;
  @property({ attribute: false }) runs: RunSummary[] = [];
  @property({ attribute: false }) catalog: string[] = [];

  /** The Tags whose box was clicked, with what they are now. */
  @state() private choices: ReadonlyMap<string, boolean | "dash"> = new Map();
  @state() private added: string[] = [];
  @state() private busy = false;
  @state() private failed = false;

  /** Each Tag on a selected Run; `count` of them carry it. */
  private entries() {
    const counts = new Map<string, number>();
    for (const tag of this.runs.flatMap((run) => run.tags))
      counts.set(tag, (counts.get(tag) ?? 0) + 1);
    return sortTags([...counts.keys()]).map((tag) => {
      const count = counts.get(tag) ?? 0;
      return { tag, count, partial: count < this.runs.length };
    });
  }

  private choice({ tag, partial }: ReturnType<typeof this.entries>[number]) {
    return this.choices.get(tag) ?? (partial ? "dash" : true);
  }

  /** On some Runs: dash, ticked, empty, dash; on every Run: ticked, empty. */
  private cycle(entry: ReturnType<typeof this.entries>[number]) {
    const current = this.choice(entry);
    const next = current === true ? false : current === false && entry.partial ? "dash" : true;
    this.choices = new Map([...this.choices, [entry.tag, next]]);
  }

  private changes() {
    const entries = this.entries();
    const ticked = entries.filter((entry) => entry.partial && this.choice(entry) === true);
    const add = sortTags([...new Set([...ticked.map(({ tag }) => tag), ...this.added])]);
    const remove = entries
      .filter((entry) => this.choice(entry) === false && !add.includes(entry.tag))
      .map(({ tag }) => tag);
    return { add, remove };
  }

  override render() {
    const t = localize(this.hass);
    const total = this.runs.length;
    return formDialog({
      t,
      title: total === 1 ? t("runs_tags.title_one") : t("runs_tags.title", { count: total }),
      name: "runs-tags-dialog",
      busy: this.busy,
      error: this.failed && t("run.save_failed"),
      onCancel: () => this.close(),
      onSubmit: () => void this.save(),
      content: html`${field(
        t("runs_tags.current"),
        html`<div class="current">
          ${this.entries().map((entry) => {
            const { tag, count, partial } = entry;
            const choice = this.choice(entry);
            return checkbox({
              label: html`${tag}${
                partial
                  ? html` <span class="muted small"
                      >${t("runs_tags.count", { count, total })}</span
                    >`
                  : nothing
              }`,
              checked: choice === true,
              indeterminate: choice === "dash",
              onChange: () => this.cycle(entry),
            });
          })}
        </div>`,
        { group: true, hint: t("runs_tags.hint") },
      )}
      ${field(
        t("runs_tags.add"),
        html`<coinop-tag-input
          .hass=${this.hass}
          .tags=${this.added}
          .catalog=${this.catalog}
          .label=${t("runs_tags.add")}
          @tags-change=${(event: CustomEvent<string[]>) => (this.added = event.detail)}
        ></coinop-tag-input>`,
        { group: true },
      )}`,
    });
  }

  private async save() {
    const { add, remove } = this.changes();
    if (!add.length && !remove.length) return this.close();
    this.busy = true;
    this.failed = false;
    try {
      await tagRuns(
        this.hass,
        this.runs.map((run) => run.id),
        { add, remove },
      );
      this.close();
    } catch {
      this.failed = true;
    } finally {
      this.busy = false;
    }
  }

  private close() {
    this.dispatchEvent(new Event("close"));
  }

  static override styles = [
    shared,
    css`
      .current {
        display: flex;
        flex-direction: column;
        gap: 4px;
      }
    `,
  ];
}

declare global {
  interface HTMLElementTagNameMap {
    "coinop-runs-tags-dialog": RunsTagsDialog;
  }
}
