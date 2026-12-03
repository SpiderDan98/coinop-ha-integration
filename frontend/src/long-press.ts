// A long press by touch or pen on an element carrying `attribute`, reported with the
// attribute's value; the click and context menu the press would end in are swallowed.
import type { ReactiveController, ReactiveControllerHost } from "lit";

const DELAY_MS = 500;
const SLOP_PX = 10;

export class LongPress implements ReactiveController {
  private timer?: ReturnType<typeof setTimeout>;
  private value = "";
  private start = { x: 0, y: 0 };
  private fired = false;
  private readonly listeners = [
    ["pointerdown", this.down.bind(this)],
    ["pointermove", this.move.bind(this)],
    ["pointerup", this.cancel.bind(this)],
    ["pointercancel", this.cancel.bind(this)],
    ["contextmenu", this.menu.bind(this)],
    ["click", this.click.bind(this)],
  ] as const;

  constructor(
    private readonly host: ReactiveControllerHost & HTMLElement,
    private readonly attribute: string,
    private readonly press: (value: string) => void,
  ) {
    host.addController(this);
  }

  hostConnected() {
    for (const [type, listener] of this.listeners)
      this.host.addEventListener(type, listener as EventListener, { capture: true });
  }

  hostDisconnected() {
    for (const [type, listener] of this.listeners)
      this.host.removeEventListener(type, listener as EventListener, { capture: true });
    this.cancel();
  }

  private down(event: PointerEvent) {
    this.cancel();
    this.fired = false;
    if (event.pointerType === "mouse" || !event.isPrimary) return;
    const target = event
      .composedPath()
      .find(
        (node): node is Element => node instanceof Element && node.hasAttribute(this.attribute),
      );
    const value = target?.getAttribute(this.attribute);
    if (!value) return;
    this.value = value;
    this.start = { x: event.clientX, y: event.clientY };
    this.timer = setTimeout(() => this.fire(), DELAY_MS);
  }

  private move(event: PointerEvent) {
    if (Math.hypot(event.clientX - this.start.x, event.clientY - this.start.y) > SLOP_PX)
      this.cancel();
  }

  private fire() {
    this.cancel();
    this.fired = true;
    this.press(this.value);
  }

  private cancel() {
    clearTimeout(this.timer);
    this.timer = undefined;
  }

  // Some browsers open the context menu on a long press before the timer runs out.
  private menu(event: Event) {
    if (!this.fired && !this.timer) return;
    event.preventDefault();
    if (this.timer) this.fire();
  }

  private click(event: Event) {
    if (!this.fired) return;
    this.fired = false;
    event.preventDefault();
    event.stopPropagation();
  }
}
