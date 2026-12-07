import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cssMedia, cssRule, cssRules, indexPage, stylesheet, stylesheets } from "./test/helpers";
import {
  APP_HEIGHT,
  chromeGivesWay,
  followVisualViewport,
  isCommandLine,
  isField,
  isPhone,
  isTextBox,
  KEYBOARD_GAP,
  KEYBOARD_MARGIN,
  PAN_SLACK,
  PHONE_VISIBLE,
  SHORT_HEIGHT,
  TAP_MS,
  TAP_SLOP,
  watchKeyboardFlags,
} from "./viewport";

/** iOS keyboard resize modes: pre-27 keeps `innerHeight` fixed; iOS 27 shrinks it with the keyboard. */
const IOS = [
  { ios: "an iOS before 27, which leaves the window as it is", shrinks: false },
  { ios: "iOS 27, which shrinks the window with the keyboard", shrinks: true },
] as const;

/** Sample user agents covering iPhone/iPod, iPad (mobile and desktop mode), and Android. */
const WEBKIT = "AppleWebKit/605.1.15 (KHTML, like Gecko)";
const AGENTS = {
  iPhone: `Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) ${WEBKIT} Version/26.0 Mobile/15E148 Safari/604.1`,
  iPod: `Mozilla/5.0 (iPod touch; CPU iPhone OS 15_8 like Mac OS X) ${WEBKIT} Version/15.6 Mobile/15E148 Safari/604.1`,
  iPad: `Mozilla/5.0 (iPad; CPU OS 18_7 like Mac OS X) ${WEBKIT} Version/26.0 Mobile/15E148 Safari/604.1`,
  mac: `Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) ${WEBKIT} Version/26.0 Safari/605.1.15`,
  android:
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36",
};

/** Simulated visual viewport and window dimension updates. */
type Change = Partial<Record<"height" | "offsetTop" | "offsetLeft" | "scale" | "innerWidth" | "innerHeight", number>>;

/**
 * Creates a fake `Window` and `VisualViewport` for testing mobile keyboard,
 * zoom, rotation, and scroll behavior with controllable animation frames (`frame()`).
 */
function fakeViewport(
  height: number,
  { scrolls = false, shrinks = false, width = 390, pointer = "coarse" as "coarse" | "fine" | null, agent = "" } = {},
) {
  const target = new EventTarget();
  const viewport = Object.assign(target, { height, offsetTop: 0, offsetLeft: 0, scale: 1 });
  const frames = new Map<number, FrameRequestCallback>();
  let requests = 0;
  const win = {
    visualViewport: viewport,
    document,
    navigator: { userAgent: agent },
    innerWidth: width,
    innerHeight: height,
    scrollX: 0,
    scrollY: 0,
    scrollTo: vi.fn((x: number, y: number) => {
      if (!scrolls) return;
      Object.assign(win, { scrollX: x, scrollY: y });
      Object.assign(viewport, { offsetTop: y, offsetLeft: x });
    }),
    matchMedia:
      pointer === null
        ? undefined
        : (query: string) => ({ media: query, matches: query === "(pointer: coarse)" && pointer === "coarse" }),
    requestAnimationFrame: vi.fn((callback: FrameRequestCallback) => {
      frames.set(++requests, callback);
      return requests;
    }),
    cancelAnimationFrame: vi.fn((request: number) => frames.delete(request)),
    getComputedStyle: (el: Element) => window.getComputedStyle(el),
  } as unknown as Window & {
    scrollY: number;
    scrollTo: ReturnType<typeof vi.fn>;
    requestAnimationFrame: ReturnType<typeof vi.fn>;
  };
  /** Flushes queued `requestAnimationFrame` callbacks. */
  const frame = () => {
    const due = [...frames.values()];
    frames.clear();
    for (const callback of due) callback(0);
  };
  let tall = height;
  /** Applies viewport/window updates and dispatches a `resize` or `scroll` event. */
  const change = (to: Change, event: "resize" | "scroll" = "resize") => {
    const { innerWidth, innerHeight, ...seen } = to;
    if (innerWidth !== undefined) Object.assign(win, { innerWidth });
    if (innerHeight !== undefined) Object.assign(win, { innerHeight });
    Object.assign(viewport, seen);
    viewport.dispatchEvent(new Event(event));
  };
  /** Simulates opening (`size > 0`) or closing (`size === 0`) the virtual keyboard. */
  const showKeyboard = (size: number, also: Change = {}) =>
    change({ height: tall - size, ...(shrinks ? { innerHeight: tall - size } : {}), ...also });
  /** Simulates device rotation to dimensions `w` x `h` with the keyboard closed. */
  const turn = (w: number, h: number) => {
    tall = h;
    change({ innerWidth: w, innerHeight: h, height: h });
  };
  return { viewport, win, change, showKeyboard, turn, frame };
}

const keyboard = () => document.documentElement.dataset.keyboard;
const short = () => document.documentElement.dataset.short;
const app = (name: string) => document.documentElement.style.getPropertyValue(name);

/** Cleanup callbacks registered by `follow()` and torn down in `afterEach`. */
const following: (() => void)[] = [];

/** Starts `followVisualViewport(win)` and registers cleanup for `afterEach`. */
function follow(win: Window): () => void {
  const stop = followVisualViewport(win);
  following.push(stop);
  return stop;
}

describe("following the visual viewport", () => {
  afterEach(() => {
    for (const stop of following.splice(0)) stop();
    document.documentElement.style.removeProperty(APP_HEIGHT);
    delete document.documentElement.dataset.keyboard;
    delete document.documentElement.dataset.short;
  });

  it("says the keyboard is up while the visible height is short of the window's by more than a keyboard", () => {
    const { win, change } = fakeViewport(800);
    const stop = follow(win);
    expect(keyboard()).toBeUndefined();
    change({ height: 800 - KEYBOARD_GAP }); // Toolbar-sized reduction: not a keyboard.
    expect(keyboard()).toBeUndefined();
    change({ height: 420 });
    expect(keyboard()).toBe("open");
    expect(app(APP_HEIGHT)).toBe("420px");
    change({ height: 800 });
    expect(keyboard()).toBeUndefined();

    // Pinch-zoom alone does not indicate an open keyboard.
    change({ height: 400, scale: 2 });
    expect(keyboard()).toBeUndefined();
    change({ height: 200, scale: 2 }); // Keyboard open while zoomed in.
    expect(keyboard()).toBe("open");
    stop();
    expect(keyboard()).toBeUndefined();
  });

  for (const { ios, shrinks } of IOS) {
    it(`says the keyboard is up against the window's full height, on ${ios}`, () => {
      const { win, change, showKeyboard } = fakeViewport(714, { shrinks });
      follow(win);
      showKeyboard(303);
      expect([keyboard(), app(APP_HEIGHT), win.innerHeight]).toEqual(["open", "411px", shrinks ? 411 : 714]);
      change({ offsetTop: 20 }, "scroll");
      expect([keyboard(), app(APP_HEIGHT)]).toEqual(["open", "431px"]);
      showKeyboard(0, { offsetTop: 0 });
      expect([keyboard(), app(APP_HEIGHT)]).toEqual([undefined, "714px"]);
      // Browser chrome expansion shrinks height slightly without triggering keyboard state.
      change({ height: 660, innerHeight: 660 });
      expect(keyboard()).toBeUndefined();
      // Baseline height uses max observed height at this width, so keyboard over bars still registers.
      change({ height: 660 - 303, ...(shrinks ? { innerHeight: 660 - 303 } : {}) });
      expect(keyboard()).toBe("open");
    });

    it(`measures the window anew once it is turned on its side, and back, on ${ios}`, () => {
      const { win, showKeyboard, turn } = fakeViewport(714, { shrinks });
      follow(win);
      showKeyboard(303);
      showKeyboard(0);
      // Rotating to landscape resets the baseline height for the new width.
      turn(844, 340);
      expect([keyboard(), app(APP_HEIGHT)]).toEqual([undefined, "340px"]);
      showKeyboard(190);
      expect([keyboard(), app(APP_HEIGHT)]).toEqual(["open", "150px"]);
      showKeyboard(0);
      expect(keyboard()).toBeUndefined();
      // Rotating back to portrait resets baseline height again.
      turn(390, 714);
      expect(keyboard()).toBeUndefined();
      showKeyboard(303);
      expect(keyboard()).toBe("open");
    });
  }

  it("says the app is short while what is visible is under SHORT_HEIGHT, whatever the width", () => {
    expect(SHORT_HEIGHT).toBe(600);
    // Portrait iPhone becomes short only when the keyboard opens.
    const phone = fakeViewport(714);
    const stopPhone = follow(phone.win);
    expect([short(), keyboard()]).toEqual([undefined, undefined]);
    phone.showKeyboard(303);
    expect([short(), keyboard(), app(APP_HEIGHT)]).toEqual(["", "open", "411px"]);
    // Visual viewport pan increases `--app-height` to `height + offsetTop`, while `data-short` stays based on visible height.
    phone.change({ offsetTop: 303 }, "scroll");
    expect([short(), keyboard(), app(APP_HEIGHT)]).toEqual(["", "open", "714px"]);
    phone.change({ offsetTop: 0 }, "scroll");
    phone.showKeyboard(0);
    expect([short(), keyboard()]).toEqual([undefined, undefined]);
    stopPhone();

    // Landscape iPad (desktop width) becomes short when the keyboard leaves < SHORT_HEIGHT visible.
    const side = fakeViewport(760, { width: 1180, shrinks: true });
    follow(side.win);
    expect(short()).toBeUndefined();
    side.showKeyboard(760 - (SHORT_HEIGHT - 1));
    expect([short(), keyboard(), app(APP_HEIGHT)]).toEqual(["", "open", `${SHORT_HEIGHT - 1}px`]);
    side.showKeyboard(760 - SHORT_HEIGHT);
    expect([short(), keyboard(), app(APP_HEIGHT)]).toEqual([undefined, "open", `${SHORT_HEIGHT}px`]);
    side.showKeyboard(360);
    expect([short(), keyboard()]).toEqual(["", "open"]);
    // Portrait iPad keeps ~780px visible with the keyboard open, so it is not short.
    side.turn(820, 1120);
    expect([short(), keyboard()]).toEqual([undefined, undefined]);
    side.showKeyboard(340);
    expect([short(), keyboard(), app(APP_HEIGHT)]).toEqual([undefined, "open", "780px"]);
    side.showKeyboard(0);

    // Pinch-zoom uses the unzoomed equivalent height.
    side.change({ scale: 2, height: 560 });
    expect([short(), app(APP_HEIGHT)]).toEqual([undefined, "1120px"]);
    side.change({ scale: 2, height: 250 }); // 500px unzoomed with keyboard open.
    expect([short(), keyboard(), app(APP_HEIGHT)]).toEqual(["", "open", "500px"]);
    for (const stop of following.splice(0)) stop();
    expect(short()).toBeUndefined();

    // Short desktop window sets `data-short` without `data-keyboard`, keeping chrome visible.
    const low = fakeViewport(500, { width: 1280, pointer: "fine" });
    follow(low.win);
    expect([short(), keyboard()]).toEqual(["", undefined]);
  });

  it("on a desktop, or where matchMedia cannot say what the pointer is, takes a shorter window for no keyboard", () => {
    for (const pointer of ["fine", null] as const) {
      const { win, change } = fakeViewport(900, { width: 1280, pointer });
      const stop = follow(win);
      change({ height: 600, innerHeight: 600 }); // Resizing a desktop window is not a virtual keyboard.
      expect(keyboard()).toBeUndefined();
      change({ height: 300 }); // Visual viewport shorter than layout viewport still counts as a keyboard.
      expect(keyboard()).toBe("open");
      stop();
    }
    // On coarse-pointer devices, shrinking `innerHeight` together with `visualViewport.height` counts as iOS 27's keyboard.
    const { win, change } = fakeViewport(900, { width: 1280 });
    follow(win);
    change({ height: 600, innerHeight: 600 });
    expect(keyboard()).toBe("open");
  });

  it("keeps the app's height at the visible height, as the keyboard opens and closes", () => {
    const { win, change } = fakeViewport(800);
    const stop = follow(win);
    expect(app(APP_HEIGHT)).toBe("800px");
    change({ height: 420.4 });
    expect(app(APP_HEIGHT)).toBe("420px");
    stop();
    expect(app(APP_HEIGHT)).toBe("");
    change({ height: 800 });
    expect(app(APP_HEIGHT)).toBe("");
  });

  it("pinched in, keeps the app as tall as what would be visible at no zoom, keyboard or not", () => {
    const { win, change } = fakeViewport(800);
    follow(win);
    change({ height: 400, scale: 2 });
    expect(app(APP_HEIGHT)).toBe("800px");
    change({ height: 210.2, scale: 2 });
    expect(app(APP_HEIGHT)).toBe("420px");
    change({ height: 420, scale: 1 });
    expect(app(APP_HEIGHT)).toBe("420px");
  });

  it("keeps the page at its top when the browser slides it to show the field, where that works", () => {
    const { win, change } = fakeViewport(800);
    follow(win);
    expect(win.scrollTo).not.toHaveBeenCalled();
    change({ offsetTop: 300 }, "scroll");
    expect(win.scrollTo).toHaveBeenCalledWith(0, 0);
    win.scrollTo.mockClear();
    win.scrollY = 40; // Layout viewport scrolled even when visual viewport offset is 0.
    change({ offsetTop: 0 }, "scroll");
    expect(win.scrollTo).toHaveBeenCalledWith(0, 0);
    win.scrollTo.mockClear();
    change({ scale: 2, offsetTop: 300 }, "scroll"); // Do not reset scroll while pinch-zoomed.
    expect(win.scrollTo).not.toHaveBeenCalled();
  });

  it("puts the page back at its top as the keyboard opens, where that works, and draws the app at the top either way", () => {
    // When `scrollTo(0, 0)` succeeds immediately (iOS 27), offset resets and height equals visible height.
    const ios = fakeViewport(714, { scrolls: true, shrinks: true });
    const stop = follow(ios.win);
    ios.showKeyboard(303, { offsetTop: 303 });
    expect(ios.win.scrollTo).toHaveBeenCalledWith(0, 0);
    expect([ios.viewport.offsetTop, app(APP_HEIGHT), keyboard()]).toEqual([0, "411px", "open"]);
    stop();
    // When `scrollTo` is ignored mid-animation, `--app-height` spans `height + offsetTop` so the bottom stays visible.
    const stuck = fakeViewport(714);
    follow(stuck.win);
    stuck.showKeyboard(303, { offsetTop: 303 });
    expect(stuck.win.scrollTo).toHaveBeenCalledWith(0, 0);
    expect([stuck.viewport.offsetTop, app(APP_HEIGHT), keyboard()]).toEqual([303, "714px", "open"]);
    expect(document.documentElement.style.getPropertyValue("--app-top")).toBe("");
    stuck.change({ offsetTop: 177, innerHeight: 537 }, "scroll"); // Mid-animation state.
    expect(app(APP_HEIGHT)).toBe("588px");
    stuck.change({ offsetTop: 0, innerHeight: 714 }, "scroll"); // Back at top with keyboard still open.
    expect(app(APP_HEIGHT)).toBe("411px");
    // Rapid reopen: resize arrives before scroll offset.
    stuck.showKeyboard(0);
    stuck.showKeyboard(303);
    expect(app(APP_HEIGHT)).toBe("411px");
    stuck.change({ offsetTop: 303 }, "scroll");
    expect(app(APP_HEIGHT)).toBe("714px");
    // Keyboard closing while a residual scroll offset remains (observed on iOS 26).
    stuck.showKeyboard(0, { offsetTop: 40 });
    expect([app(APP_HEIGHT), keyboard()]).toEqual(["754px", undefined]);
  });

  // Defers scroll-reset while a finger is down so user panning does not jitter; resets on final lift/cancel.
  describe("a finger on the screen", () => {
    /** Dispatches a synthetic document touch event with `fingers` active touches. */
    const touch = (type: "touchstart" | "touchend" | "touchcancel", fingers = 0) =>
      document.dispatchEvent(Object.assign(new Event(type), { touches: Array.from({ length: fingers }, () => ({})) }));

    it("leaves the page where the finger pans it, drawn to the foot of what is visible, until it lifts", () => {
      const { win, change, showKeyboard } = fakeViewport(714, { scrolls: true, shrinks: true });
      follow(win);
      showKeyboard(303);
      expect([app(APP_HEIGHT), keyboard()]).toEqual(["411px", "open"]);
      win.scrollTo.mockClear();
      touch("touchstart");
      for (const offsetTop of [40, 120, 303, 200]) {
        change({ offsetTop }, "scroll");
        expect([app(APP_HEIGHT), keyboard()]).toEqual([`${411 + offsetTop}px`, "open"]);
      }
      expect(win.scrollTo).not.toHaveBeenCalled();
      touch("touchend");
      expect(win.scrollTo.mock.calls).toEqual([[0, 0]]);
      expect([app(APP_HEIGHT), keyboard()]).toEqual(["411px", "open"]);
      // Post-lift momentum scroll still resets immediately.
      win.scrollTo.mockClear();
      change({ offsetTop: 60 }, "scroll");
      expect(win.scrollTo.mock.calls).toEqual([[0, 0]]);
    });

    it("puts the page back as the last finger lifts, or the touch is cancelled, and not before", () => {
      const { win, change, showKeyboard } = fakeViewport(714);
      follow(win);
      showKeyboard(303);
      win.scrollTo.mockClear();
      touch("touchstart");
      touch("touchstart"); // Second finger down.
      change({ offsetTop: 90 }, "scroll");
      touch("touchend", 1); // One finger still down.
      expect(win.scrollTo).not.toHaveBeenCalled();
      touch("touchend");
      expect(win.scrollTo.mock.calls).toEqual([[0, 0]]);
      // Cancelled gesture also resets; if `scrollTo` is ignored, `--app-height` reflects the remaining offset.
      win.scrollTo.mockClear();
      touch("touchstart");
      change({ offsetTop: 50 }, "scroll");
      expect(win.scrollTo).not.toHaveBeenCalled();
      touch("touchcancel");
      expect(win.scrollTo.mock.calls).toEqual([[0, 0]]);
      expect(app(APP_HEIGHT)).toBe("461px");
    });

    it("puts the page back with no touch down as before, and does nothing more for a touch that slid nothing", () => {
      const { win, change, showKeyboard } = fakeViewport(714);
      follow(win);
      showKeyboard(303);
      win.scrollTo.mockClear();
      change({ offsetTop: 70 }, "scroll"); // No touch active: resets immediately.
      expect(win.scrollTo.mock.calls).toEqual([[0, 0]]);
      change({ offsetTop: 0 }, "scroll");
      win.scrollTo.mockClear();
      touch("touchstart");
      touch("touchend"); // Tap at top: no scroll reset needed.
      expect(win.scrollTo).not.toHaveBeenCalled();
      // Pinch-zoomed panning is never reset.
      change({ scale: 2, height: 205, offsetTop: 120 }, "scroll");
      touch("touchstart");
      change({ scale: 2, height: 205, offsetTop: 150 }, "scroll");
      touch("touchend");
      expect(win.scrollTo).not.toHaveBeenCalled();
    });

    it("no longer listens for touches once stopped", () => {
      const { win, change, showKeyboard } = fakeViewport(714);
      const stop = follow(win);
      showKeyboard(303);
      touch("touchstart");
      change({ offsetTop: 40 }, "scroll");
      stop();
      win.scrollTo.mockClear();
      touch("touchend");
      expect(win.scrollTo).not.toHaveBeenCalled();
    });
  });

  /** Creates a 300px tall scrollable container with mocked layout metrics (scrolled 100px with `room` remaining). */
  function scrollBox({ overflowY = "auto", more = true, room = 500 } = {}): HTMLElement {
    const box = document.createElement("div");
    box.style.overflowY = overflowY;
    const [clientHeight, scrollTop] = [300, more ? 100 : 0];
    const scrollHeight = more ? clientHeight + scrollTop + room : clientHeight;
    Object.defineProperties(box, {
      clientHeight: { value: clientHeight },
      scrollTop: { value: scrollTop },
      scrollHeight: { value: scrollHeight },
    });
    document.body.append(box);
    return box;
  }

  /** Simulates tapping into and focusing `field`. */
  function tapInto(field: HTMLElement) {
    document.dispatchEvent(new Event("touchend"));
    field.focus();
  }

  /** Flushes queued 0ms macrotasks under either fake or real timers. */
  async function aTask() {
    if (vi.isFakeTimers()) vi.advanceTimersByTime(0);
    else await new Promise((done) => setTimeout(done, 0));
  }

  /**
   * Simulates browser focus transfer timing: `focusout` fires while `activeElement`
   * is `document.body` (with `relatedTarget: next`) before the next field receives focus.
   */
  function leaveAsABrowserDoes(field: HTMLElement, next: HTMLElement | null) {
    const hush = (e: Event) => e.stopImmediatePropagation();
    window.addEventListener("focusout", hush, { capture: true });
    field.blur();
    window.removeEventListener("focusout", hush, { capture: true });
    expect(document.activeElement).toBe(document.body);
    field.dispatchEvent(new FocusEvent("focusout", { bubbles: true, relatedTarget: next }));
  }

  // Restores full app height on the next macrotask after blur only if focus did not land on another field.
  describe("the focus coming and going, with the keyboard", () => {
    const fields: HTMLElement[] = [];
    const field = (tag = "input") => {
      const el = document.createElement(tag);
      document.body.append(el);
      fields.push(el);
      return el;
    };
    afterEach(() => {
      for (const el of fields.splice(0)) el.remove();
    });

    it("keeps the keyboard, and the app as it is, as the focus moves from one field to another", async () => {
      const { win, showKeyboard } = fakeViewport(714);
      follow(win);
      const one = field();
      const two = field();
      tapInto(one);
      showKeyboard(303);
      two.focus();
      await aTask();
      expect([app(APP_HEIGHT), keyboard()]).toEqual(["411px", "open"]);
      two.blur();
      await aTask();
      expect([app(APP_HEIGHT), keyboard()]).toEqual(["714px", undefined]);
    });

    // Verifies no height jump occurs between `focusout` (with body active) and `focus` on the next field.
    it("keeps the keyboard as a tap moves the focus to another field, in the order a browser has it", async () => {
      const { win, showKeyboard, frame } = fakeViewport(714);
      follow(win);
      const scrolled = vi.fn();
      const [one, two] = [field(), field()];
      one.scrollIntoView = two.scrollIntoView = scrolled;
      tapInto(one);
      showKeyboard(303);
      frame();
      scrolled.mockClear();
      const seen: (string | undefined)[][] = [];
      const look = () => seen.push([app(APP_HEIGHT), keyboard()]);

      document.dispatchEvent(new Event("touchend"));
      leaveAsABrowserDoes(one, two);
      look();
      await Promise.resolve(); // Microtask runs before `two` is focused.
      look();
      two.focus();
      look();
      await aTask();
      look();
      frame();
      look();
      expect(document.activeElement).toBe(two);
      expect(seen).toEqual(Array(5).fill(["411px", "open"]));
      expect(scrolled).not.toHaveBeenCalled();
    });

    it("keeps the keyboard where no field is named, but one has the focus a task on", async () => {
      const { win, showKeyboard } = fakeViewport(714);
      follow(win);
      const [one, two] = [field(), field()];
      tapInto(one);
      showKeyboard(303);
      leaveAsABrowserDoes(one, null); // Browser omits `relatedTarget`.
      await Promise.resolve();
      expect([app(APP_HEIGHT), keyboard()]).toEqual(["411px", "open"]);
      two.focus(); // Focused within the same macrotask.
      await aTask();
      expect([app(APP_HEIGHT), keyboard(), short()]).toEqual(["411px", "open", ""]);
    });

    // Macrotask deferral decides based on `document.activeElement`, regardless of `relatedTarget`.
    for (const named of [true, false]) {
      const said = named ? "the field named" : "no field named";
      it(`grows nothing between a focusout and the next focusin, ${said}, and decides a task on`, async () => {
        const { win, showKeyboard } = fakeViewport(714);
        follow(win);
        const [one, two] = [field(), field()];
        tapInto(one);
        showKeyboard(303);
        const seen: (string | undefined)[][] = [];
        const look = () => seen.push([app(APP_HEIGHT), keyboard()]);
        two.addEventListener("focusin", look);

        leaveAsABrowserDoes(one, named ? two : null);
        look();
        await Promise.resolve();
        look();
        two.focus();
        await aTask();
        look();
        expect(document.activeElement).toBe(two);
        expect(seen).toEqual(Array(4).fill(["411px", "open"]));

        // When focus does not move to another field, full height restores on the next macrotask.
        leaveAsABrowserDoes(two, named ? one : null);
        await Promise.resolve();
        expect([app(APP_HEIGHT), keyboard()]).toEqual(["411px", "open"]);
        await aTask();
        expect([app(APP_HEIGHT), keyboard(), short()]).toEqual(["714px", undefined, undefined]);
      });
    }

    // Never pre-shrinks on tap before `visualViewport` reports the keyboard resize.
    it("draws nothing ahead of the keyboard at a tap into a field, and follows the viewport as it comes", () => {
      const { win, change, showKeyboard } = fakeViewport(714);
      follow(win);
      showKeyboard(303);
      showKeyboard(0);
      tapInto(field());
      expect([app(APP_HEIGHT), keyboard(), short()]).toEqual(["714px", undefined, undefined]);
      showKeyboard(303, { offsetTop: 177 }); // Keyboard open with unresolved scroll offset.
      expect([app(APP_HEIGHT), keyboard(), short()]).toEqual(["588px", "open", ""]);
      change({ offsetTop: 0 }, "scroll");
      expect([app(APP_HEIGHT), keyboard()]).toEqual(["411px", "open"]);
    });

    it("grows the app a task after the focus leaves the fields for nothing, or for what is no field", async () => {
      const { win, showKeyboard } = fakeViewport(714);
      follow(win);
      const one = field();
      tapInto(one);
      showKeyboard(303);
      one.blur();
      await Promise.resolve();
      expect([app(APP_HEIGHT), keyboard()]).toEqual(["411px", "open"]);
      await aTask();
      expect([app(APP_HEIGHT), keyboard(), short()]).toEqual(["714px", undefined, undefined]);
      // Moving focus to a non-editable button also restores full height on the next macrotask.
      showKeyboard(0);
      tapInto(one);
      showKeyboard(303);
      const button = field("button");
      button.focus();
      expect([app(APP_HEIGHT), keyboard()]).toEqual(["411px", "open"]);
      await aTask();
      expect([app(APP_HEIGHT), keyboard()]).toEqual(["714px", undefined]);
    });

    it("knows a field from what is not one", () => {
      const input = document.createElement("input");
      expect(isField(input)).toBe(true);
      input.type = "checkbox";
      expect(isField(input)).toBe(false);
      expect(isField(document.createElement("textarea"))).toBe(true);
      expect(isField(document.createElement("select"))).toBe(true);
      expect(isField(document.createElement("button"))).toBe(false);
      expect(isField(null)).toBe(false);
    });
  });

  // Reveals focused fields in scrollable containers on the next frame when the keyboard opens, and immediately on focusin while open.
  describe("the field typed in, as the keyboard comes up", () => {
    const fields: HTMLElement[] = [];
    /** Creates an element inside a scrollable box (`box: null` places it on `document.body`) with a mocked `scrollIntoView`. */
    const field = (tag = "input", { box = scrollBox() }: { box?: HTMLElement | null } = {}) => {
      const el = document.createElement(tag);
      const scrolled = vi.fn();
      el.scrollIntoView = scrolled;
      (box ?? document.body).append(el);
      fields.push(box ?? el);
      return { el, scrolled };
    };
    afterEach(() => {
      for (const el of fields.splice(0)) el.remove();
    });

    it("is scrolled into view once the keyboard is up, a frame on, and not again while it stays up", () => {
      const { win, change, showKeyboard, frame } = fakeViewport(714, { scrolls: true, shrinks: true });
      follow(win);
      const { el, scrolled } = field();
      el.focus();
      showKeyboard(303);
      expect(keyboard()).toBe("open");
      expect(scrolled).not.toHaveBeenCalled(); // Waits one frame for compact chrome reflow.
      frame();
      expect(scrolled.mock.calls).toEqual([[{ block: "nearest" }]]);
      // Subsequent scroll/resize events while the keyboard stays open do not re-scroll.
      change({ offsetTop: 177 }, "scroll");
      change({ offsetTop: 0 }, "scroll");
      showKeyboard(303);
      frame();
      expect(scrolled).toHaveBeenCalledTimes(1);
      // Closing the keyboard schedules no animation frame.
      const asked = win.requestAnimationFrame.mock.calls.length;
      showKeyboard(0);
      expect(keyboard()).toBeUndefined();
      frame();
      expect([win.requestAnimationFrame.mock.calls.length, scrolled.mock.calls.length]).toEqual([asked, 1]);
      // Reopening the keyboard triggers a fresh reveal.
      showKeyboard(303);
      frame();
      expect(scrolled).toHaveBeenCalledTimes(2);
    });

    it("is not scrolled for text edited in place, the code editor's, nor for what is no field, nor pinched in", () => {
      const { win, change, showKeyboard, frame } = fakeViewport(714);
      follow(win);
      // `contentEditable` editors (CodeMirror) manage their own cursor scrolling.
      const { el: code, scrolled: codeScrolled } = field("div");
      Object.defineProperty(code, "isContentEditable", { value: true });
      code.tabIndex = 0;
      code.focus();
      expect(isField(document.activeElement)).toBe(true);
      showKeyboard(303);
      frame();
      expect(codeScrolled).not.toHaveBeenCalled();
      showKeyboard(0);
      // Non-editable elements (e.g. buttons) are skipped.
      const { el: button, scrolled: buttonScrolled } = field("button");
      button.focus();
      showKeyboard(303);
      frame();
      expect(buttonScrolled).not.toHaveBeenCalled();
      showKeyboard(0);
      // Zoomed views are left untouched.
      const { el, scrolled } = field();
      el.focus();
      change({ scale: 2, height: 357 });
      change({ scale: 2, height: 205 });
      expect(keyboard()).toBe("open");
      frame();
      expect(scrolled).not.toHaveBeenCalled();
      expect(win.requestAnimationFrame).not.toHaveBeenCalled();
    });

    it("is not scrolled where the keyboard has gone, or the focus moved, before the frame; nor once stopped", async () => {
      const { win, showKeyboard, frame } = fakeViewport(714);
      const stop = follow(win);
      const one = field();
      one.el.focus();
      showKeyboard(303);
      showKeyboard(0); // Closed before frame ran.
      frame();
      expect(one.scrolled).not.toHaveBeenCalled();
      showKeyboard(303);
      const two = field();
      two.el.focus(); // Focus moved while open: `two` scrolls immediately in `focusin`.
      expect([one.scrolled.mock.calls.length, two.scrolled.mock.calls.length]).toEqual([0, 1]);
      await new Promise((done) => setTimeout(done, 0));
      frame(); // Stale frame for `one` does not scroll either field.
      expect([one.scrolled.mock.calls.length, two.scrolled.mock.calls.length]).toEqual([0, 1]);
      showKeyboard(0);
      showKeyboard(303);
      stop(); // Stopping cancels any pending reveal frame.
      frame();
      expect(two.scrolled).toHaveBeenCalledTimes(1);
      expect(win.cancelAnimationFrame).toHaveBeenCalled();
    });

    // Scrolls immediately during `focusin` while the keyboard is open, before iOS measures the field for panning.
    it("is scrolled into view at once, in the focusin, as the focus comes to it while the keyboard is up", () => {
      const { win, showKeyboard, frame } = fakeViewport(748, { width: 1180 });
      follow(win);
      const one = field("textarea");
      one.el.focus();
      showKeyboard(428);
      frame();
      expect(one.scrolled).toHaveBeenCalledTimes(1);
      const asked = win.requestAnimationFrame.mock.calls.length;
      const two = field();
      two.el.focus();
      expect(two.scrolled.mock.calls).toEqual([[{ block: "nearest" }]]); // Synchronous scroll in `focusin`.
      expect(win.requestAnimationFrame).toHaveBeenCalledTimes(asked);
      frame();
      expect(two.scrolled).toHaveBeenCalledTimes(1);
      one.el.focus();
      expect([one.scrolled.mock.calls.length, two.scrolled.mock.calls.length]).toEqual([2, 1]);
    });

    it("is not scrolled at its focus in no box that scrolls, edited in place, pinched in, or with no keyboard", () => {
      const { win, change, showKeyboard, frame } = fakeViewport(748, { width: 1180 });
      follow(win);
      // Fields outside any scrollable container (like the fixed command line) are never scrolled into view.
      const command = field("input", { box: null });
      command.el.focus();
      showKeyboard(428);
      frame();
      const one = field();
      one.el.focus();
      expect(one.scrolled).toHaveBeenCalledTimes(1);
      command.el.focus();
      expect(command.scrolled).not.toHaveBeenCalled();
      // Non-overflowing or `overflow-y: hidden` containers are also skipped.
      for (const box of [scrollBox({ more: false }), scrollBox({ overflowY: "hidden" })]) {
        const { el, scrolled } = field("input", { box });
        el.focus();
        expect(scrolled).not.toHaveBeenCalled();
      }
      // `contentEditable` manages its own scrolling.
      const code = field("div");
      Object.defineProperty(code.el, "isContentEditable", { value: true });
      code.el.tabIndex = 0;
      code.el.focus();
      expect(document.activeElement).toBe(code.el);
      expect(code.scrolled).not.toHaveBeenCalled();
      // Zoomed views skip automatic scrolling.
      change({ scale: 2, height: 160 });
      expect(keyboard()).toBe("open");
      const pinched = field();
      pinched.el.focus();
      expect(pinched.scrolled).not.toHaveBeenCalled();
      // When the keyboard is closed, `focusin` does not scroll synchronously.
      change({ scale: 1, height: 748 });
      expect(keyboard()).toBeUndefined();
      const down = field();
      down.el.focus();
      expect(down.scrolled).not.toHaveBeenCalled();
    });
  });

  // Intercepts taps on fields that iOS would pan the page to center, calling `focus({ preventScroll: true })`
  // and placing the caret at the tap point (iPad 50px rule, command-line rule, and iPhone midpoint rule).
  describe("a tap into a field near the keyboard", () => {
    const made: HTMLElement[] = [];
    afterEach(() => {
      for (const el of made.splice(0)) el.remove();
      vi.useRealTimers();
    });

    /** Creates a field with mocked bounding rect (`bottom`, `height`), mocked `scrollIntoView`, and spied `focus`. */
    const field = (bottom: number, { tag = "input", box = null as HTMLElement | null, height = 40 } = {}) => {
      const el = document.createElement(tag);
      el.getBoundingClientRect = () => new DOMRect(0, bottom - height, 300, height);
      const scrolled = vi.fn();
      el.scrollIntoView = scrolled;
      (box ?? document.body).append(el);
      made.push(box ?? el);
      return { el, scrolled, focus: vi.spyOn(el, "focus") };
    };
    /** Creates a command-line input marked with `data-command-line` outside any scroll container. */
    const commandLine = (bottom: number) => {
      const made = field(bottom);
      made.el.dataset.commandLine = "";
      return made;
    };
    /** Summarizes whether a tap triggered `scrollIntoView`, `preventDefault()`, and `focus()`. */
    const done = (f: ReturnType<typeof field>, end: Event) => ({
      scrolled: f.scrolled.mock.calls.length > 0,
      prevented: end.defaultPrevented,
      focused: f.focus.mock.calls.length > 0,
    });
    const NOTHING = { scrolled: false, prevented: false, focused: false };

    const at = { clientX: 120, clientY: 300 };
    /** Dispatches `touchstart` on `el` with `others + 1` active touches. */
    const down = (el: HTMLElement, others = 0) =>
      el.dispatchEvent(
        Object.assign(new Event("touchstart", { bubbles: true }), { touches: Array(others + 1).fill(at) }),
      );
    /** Dispatches `touchend` on `el` with optional vertical drift `moved`, remaining touch count `left`, and `cancelable`. */
    const up = (el: HTMLElement, { moved = 0, left = 0, cancelable = true } = {}) => {
      const end = Object.assign(new Event("touchend", { bubbles: true, cancelable }), {
        touches: Array(left).fill(at),
        changedTouches: [{ clientX: at.clientX, clientY: at.clientY + moved }],
      });
      el.dispatchEvent(end);
      return end;
    };
    /** Dispatches a stationary `touchstart` + `touchend` tap on `el`. */
    const tap = (el: HTMLElement) => {
      down(el);
      return up(el);
    };

    /** Sets up a landscape iPad viewport (748px total, 320px visible with keyboard open). */
    function iPad(agent = AGENTS.iPad) {
      const made = fakeViewport(748, { width: 1180, agent });
      const stop = follow(made.win);
      field(150, { tag: "textarea" }).el.focus();
      made.showKeyboard(428);
      expect([keyboard(), made.viewport.height, made.win.innerHeight]).toEqual(["open", 320, 748]);
      return { ...made, stop };
    }

    /** Sets up a portrait iPhone iOS 27 viewport (714px) with keyboard initially closed. */
    function iPhone() {
      const made = fakeViewport(714, { shrinks: true, agent: AGENTS.iPhone });
      const stop = follow(made.win);
      expect([keyboard(), made.win.innerHeight]).toEqual([undefined, 714]);
      return { ...made, stop };
    }
    const TAKEN = { scrolled: false, prevented: true, focused: true };

    it("focuses a field in no box with no scrolling, its foot 16px above the keyboard, the tap's own prevented", () => {
      const { stop } = iPad();
      const low = field(304);
      const end = tap(low.el);
      expect(end.defaultPrevented).toBe(true);
      expect(low.focus.mock.calls).toEqual([[{ preventScroll: true }]]);
      expect(document.activeElement).toBe(low.el);
      expect(low.scrolled).not.toHaveBeenCalled();
      // Cleanup stops intercepting taps for both regular fields and the command line.
      stop();
      for (const other of [field(304), commandLine(304)]) {
        expect(tap(other.el).defaultPrevented).toBe(false);
        expect(other.focus).not.toHaveBeenCalled();
      }
    });

    // iPad (in either mobile or desktop UA mode) uses the 50px `KEYBOARD_MARGIN` rule rather than the iPhone midpoint rule.
    for (const [said, agent] of [
      ["an iPad", AGENTS.iPad],
      ["an iPad in its desktop mode, a Mac", AGENTS.mac],
    ]) {
      it(`leaves the tap alone into a field KEYBOARD_MARGIN clear, or the one typed in, on ${said}`, () => {
        iPad(agent);
        const clear = field(320 - KEYBOARD_MARGIN);
        expect(tap(clear.el).defaultPrevented).toBe(false);
        expect(clear.focus).not.toHaveBeenCalled();
        const low = field(320 - KEYBOARD_MARGIN, { tag: "textarea" }); // Below midpoint, but >= KEYBOARD_MARGIN clear.
        expect(done(low, tap(low.el))).toEqual(NOTHING);
        const near = field(320 - KEYBOARD_MARGIN + 1); // Within KEYBOARD_MARGIN: intercepted.
        expect(tap(near.el).defaultPrevented).toBe(true);
        expect(near.focus.mock.calls).toEqual([[{ preventScroll: true }]]);
        // Already focused: leave tap alone so native caret placement works.
        near.focus.mockClear();
        expect(tap(near.el).defaultPrevented).toBe(false);
        expect(near.focus).not.toHaveBeenCalled();
      });
    }

    it("leaves the tap alone where the page cannot pan: a window shrunk with its keyboard, or pinched in", () => {
      // Non-iPhone whose layout viewport shrinks with the keyboard cannot pan.
      const { win, change, showKeyboard } = fakeViewport(714, { shrinks: true });
      follow(win);
      field(150).el.focus();
      showKeyboard(303);
      expect([keyboard(), win.innerHeight]).toEqual(["open", 411]);
      const low = field(395);
      expect(tap(low.el).defaultPrevented).toBe(false);
      change({ innerHeight: 411 + PAN_SLACK }); // Within PAN_SLACK tolerance.
      expect(tap(low.el).defaultPrevented).toBe(false);
      expect(low.focus).not.toHaveBeenCalled();
      change({ innerHeight: 411 + PAN_SLACK + 1 }); // Exceeds PAN_SLACK: page can pan.
      expect(tap(low.el).defaultPrevented).toBe(true);
      for (const stop of following.splice(0)) stop();
      // Zoomed views are never intercepted.
      const pinched = iPad();
      pinched.change({ scale: 2, height: 160 });
      expect(keyboard()).toBe("open");
      const near = field(150);
      expect(tap(near.el).defaultPrevented).toBe(false);
      expect(near.focus).not.toHaveBeenCalled();
    });

    it("leaves the tap alone with the keyboard down, and into text edited in place or a select", () => {
      const { win, change } = fakeViewport(748, { width: 1180 });
      const stop = follow(win);
      change({ height: 748 - 100 }); // Toolbar-sized reduction: keyboard is not open.
      expect(keyboard()).toBeUndefined();
      const low = field(640);
      expect(tap(low.el).defaultPrevented).toBe(false);
      expect(low.focus).not.toHaveBeenCalled();
      stop();
      iPad();
      // `contentEditable` and `<select>` are left to native tap handling.
      const code = field(304, { tag: "div" });
      Object.defineProperty(code.el, "isContentEditable", { value: true });
      code.el.tabIndex = 0;
      const select = field(304, { tag: "select" });
      for (const { el, focus } of [code, select]) {
        expect(tap(el).defaultPrevented).toBe(false);
        expect(focus).not.toHaveBeenCalled();
      }
    });

    // When ancestors have enough scroll room, leave `touchend` alone so iOS hit-testing stays aligned and `focusin` scrolls clear.
    it("leaves the tap to iOS into a field its box has room to scroll clear, moving nothing till its focusin", () => {
      iPad();
      const low = field(300, { box: scrollBox({ room: 500 }) }); // Needs 30px; box has 500px.
      const end = tap(low.el);
      expect(done(low, end)).toEqual(NOTHING);
      expect(document.activeElement).not.toBe(low.el);
      low.el.focus(); // Native focus triggers `focusin` scroll.
      expect(low.scrolled.mock.calls).toEqual([[{ block: "nearest" }]]);
    });

    it("finishes the tap itself into a field its box has too little room for, scrolled as far as it goes", () => {
      iPad();
      const last = field(310, { box: scrollBox({ room: 10 }) }); // Needs 40px; box has 10px.
      expect(tap(last.el).defaultPrevented).toBe(true);
      expect(last.scrolled.mock.calls).toEqual([[{ block: "nearest" }]]);
      expect(last.focus.mock.calls).toEqual([[{ preventScroll: true }]]);
      expect(document.activeElement).toBe(last.el);
      expect(last.scrolled).toHaveBeenCalledTimes(1); // Synthetic focus suppresses duplicate `focusin` scroll.
      // Containers with zero remaining scroll room focus quietly without calling `scrollIntoView`.
      for (const box of [scrollBox({ room: 0 }), scrollBox({ more: false })]) {
        const stuck = field(310, { box });
        expect(tap(stuck.el).defaultPrevented).toBe(true);
        expect(stuck.scrolled).not.toHaveBeenCalled();
        expect(stuck.focus.mock.calls).toEqual([[{ preventScroll: true }]]);
      }
    });

    it("counts the room of every box the field scrolls in: two nested, which together have enough", () => {
      iPad();
      /** Creates nested scrollable containers with `inner` and `outer` remaining downward room. */
      const nested = (inner: number, outer: number) => {
        const out = scrollBox({ room: outer });
        const box = scrollBox({ room: inner });
        out.append(box);
        made.push(out);
        return box;
      };
      const split = field(310, { box: nested(20, 20) }); // Needs 40px; 20 + 20 is sufficient.
      expect(done(split, tap(split.el))).toEqual(NOTHING);
      const shy = field(310, { box: nested(20, 19) }); // 1px short of 40px.
      expect(tap(shy.el).defaultPrevented).toBe(true);
      expect(shy.scrolled).toHaveBeenCalledTimes(1);
    });

    it("takes room equal to what the field is short of clear for enough, and a pixel less for not", () => {
      iPad();
      const exact = field(300, { box: scrollBox({ room: 30 }) }); // Needs 30px; box has 30px.
      expect(done(exact, tap(exact.el))).toEqual(NOTHING);
      const less = field(300, { box: scrollBox({ room: 29 }) });
      expect(done(less, tap(less.el))).toEqual({ scrolled: true, prevented: true, focused: true });
      expect(less.focus.mock.calls).toEqual([[{ preventScroll: true }]]);
    });

    it("leaves a touch that was no tap alone: moved, held, with another finger down, or not cancelable", () => {
      vi.useFakeTimers();
      iPad();
      for (const { el, focus } of [field(304), commandLine(304)]) {
        down(el);
        expect(up(el, { moved: TAP_SLOP + 1 }).defaultPrevented).toBe(false); // Drag.
        down(el);
        vi.advanceTimersByTime(TAP_MS + 1);
        expect(up(el).defaultPrevented).toBe(false); // Long press.
        down(el);
        down(el, 1); // Multi-touch.
        expect(up(el, { left: 1 }).defaultPrevented).toBe(false);
        expect(up(el).defaultPrevented).toBe(false);
        down(el);
        expect(up(el, { cancelable: false }).defaultPrevented).toBe(false);
        expect(focus).not.toHaveBeenCalled();
        // Boundary tap at exact `TAP_SLOP` and `TAP_MS` is intercepted.
        down(el);
        vi.advanceTimersByTime(TAP_MS);
        expect(up(el, { moved: TAP_SLOP }).defaultPrevented).toBe(true);
        expect(focus.mock.calls).toEqual([[{ preventScroll: true }]]);
      }
    });

    // Taps on the command line are always intercepted on coarse pointers so iOS does not pan to center it.
    it("focuses the command line with no scrolling at a tap, the keyboard down and the page unable to pan", () => {
      const { win, viewport } = fakeViewport(714, { shrinks: true });
      follow(win);
      expect([keyboard(), win.innerHeight - viewport.height]).toEqual([undefined, 0]);
      const command = commandLine(706);
      const end = tap(command.el);
      expect(done(command, end)).toEqual({ scrolled: false, prevented: true, focused: true });
      expect(command.focus.mock.calls).toEqual([[{ preventScroll: true }]]);
      expect(document.activeElement).toBe(command.el);
      // Already focused: leave tap alone for caret placement.
      command.focus.mockClear();
      expect(done(command, tap(command.el))).toEqual(NOTHING);
      // Non-command-line fields on non-iPhone devices with keyboard closed are not intercepted.
      const other = field(706);
      expect(done(other, tap(other.el))).toEqual(NOTHING);
    });

    it("focuses the command line so with the keyboard up too, whatever the room to pan and however clear it is", () => {
      // iPhone iOS 27 with shrunk window and clear command line.
      const { win, showKeyboard } = fakeViewport(714, { shrinks: true, agent: AGENTS.iPhone });
      follow(win);
      field(150).el.focus();
      showKeyboard(303);
      expect([keyboard(), win.innerHeight]).toEqual(["open", 411]);
      const clear = commandLine(411 - KEYBOARD_MARGIN - 100);
      expect(done(clear, tap(clear.el))).toEqual({ scrolled: false, prevented: true, focused: true });
      expect(clear.focus.mock.calls).toEqual([[{ preventScroll: true }]]);
      for (const stop of following.splice(0)) stop();
      // Landscape iPad switching from another field to the command line.
      iPad();
      const command = commandLine(304);
      expect(tap(command.el).defaultPrevented).toBe(true);
      expect(command.focus.mock.calls).toEqual([[{ preventScroll: true }]]);
      expect(document.activeElement).toBe(command.el);
      expect(command.scrolled).not.toHaveBeenCalled();
    });

    it("leaves the command line's tap to iOS under a fine pointer, where matchMedia cannot say, or pinched in", () => {
      for (const pointer of ["fine", null] as const) {
        const { win } = fakeViewport(900, { width: 1280, pointer });
        follow(win);
        const command = commandLine(890);
        expect(done(command, tap(command.el))).toEqual(NOTHING);
        for (const stop of following.splice(0)) stop();
      }
      // Zoomed view skips command-line interception.
      const { win, change } = fakeViewport(714);
      follow(win);
      change({ scale: 2, height: 357 });
      const command = commandLine(706);
      expect(done(command, tap(command.el))).toEqual(NOTHING);
    });

    it("knows the command line by its mark alone", () => {
      const command = commandLine(706).el;
      expect(isCommandLine(command)).toBe(true);
      delete command.dataset.commandLine;
      expect(isCommandLine(command)).toBe(false);
      expect(isCommandLine(null)).toBe(false);
    });

    // iPhone WebKit pans to center any text box whose vertical midpoint falls below the visible midpoint.
    describe("on an iPhone", () => {
      it("knows an iPhone or an iPod by its user agent, and not an iPad in either mode, nor another phone", () => {
        expect([AGENTS.iPhone, AGENTS.iPod].map((agent) => isPhone(agent))).toEqual([true, true]);
        expect([AGENTS.iPad, AGENTS.mac, AGENTS.android, ""].map((agent) => isPhone(agent))).toEqual([
          false,
          false,
          false,
          false,
        ]);
        expect(isPhone()).toBe(false); // Default jsdom user agent.
      });

      it("knows a text box, an input that takes text or a textarea, from what is not one", () => {
        const input = (type: string) => Object.assign(document.createElement("input"), { type });
        for (const type of ["text", "search", "url", "tel", "email", "password", "number"]) {
          expect(isTextBox(input(type)), type).toBe(true);
        }
        expect(isTextBox(document.createElement("input"))).toBe(true); // Default input type is text.
        expect(isTextBox(document.createElement("textarea"))).toBe(true);
        for (const type of ["checkbox", "radio", "button", "submit", "date", "time", "color", "range", "file"]) {
          expect(isTextBox(input(type)), type).toBe(false);
        }
        const code = document.createElement("div"); // Simulate contentEditable (not implemented by jsdom).
        Object.defineProperty(code, "isContentEditable", { value: true });
        const select = document.createElement("select");
        expect([isField(code), isTextBox(code)]).toEqual([true, false]);
        expect([isField(select), isTextBox(select)]).toEqual([true, false]);
        expect(isTextBox(null)).toBe(false);
      });

      it("takes over a tap below the middle at a first opening, measured against PHONE_VISIBLE of the window", () => {
        const { showKeyboard, frame } = iPhone();
        // Before seeing a keyboard, estimate visible height as 55% of 714px (392.7px; midpoint 196.35px).
        // A 40px field's midpoint is 20px above its bottom.
        expect(PHONE_VISIBLE).toBe(0.55);
        const above = field(216, { tag: "textarea" }); // Midpoint at 196px (above 196.35px).
        expect(done(above, tap(above.el))).toEqual(NOTHING);
        const low = field(217, { tag: "textarea", box: scrollBox() }); // Midpoint at 197px, in a scrollable container.
        expect(done(low, tap(low.el))).toEqual(TAKEN); // No scroll during touchend while keyboard is closed.
        expect(low.focus.mock.calls).toEqual([[{ preventScroll: true }]]);
        expect(document.activeElement).toBe(low.el);
        // Once the keyboard opens, scroll the field into view on the next frame.
        showKeyboard(303);
        frame();
        expect(low.scrolled.mock.calls).toEqual([[{ block: "nearest" }]]);
        // Also intercepts fields near the bottom of the screen.
        showKeyboard(0);
        const lower = field(600, { tag: "textarea" });
        expect(done(lower, tap(lower.el))).toEqual(TAKEN);
      });

      it("measures a first opening against what was visible the last time a keyboard was up at this width", () => {
        const { showKeyboard, turn } = iPhone();
        const setItem = vi.spyOn(Storage.prototype, "setItem");
        showKeyboard(303); // 411px visible; midpoint 205.5px.
        showKeyboard(0);
        const between = field(225, { tag: "textarea" }); // Midpoint 205px: below 55% default, above measured midpoint.
        expect(done(between, tap(between.el))).toEqual(NOTHING);
        const below = field(226, { tag: "textarea" }); // Midpoint 206px.
        expect(done(below, tap(below.el))).toEqual(TAKEN);
        // Uses the latest keyboard height: a 360px keyboard leaves 354px visible (midpoint 177px).
        showKeyboard(360);
        showKeyboard(0);
        const higher = [field(197, { tag: "textarea" }), field(198, { tag: "textarea" })]; // Midpoints at 177px and 178px.
        expect(higher.map((f) => tap(f.el).defaultPrevented)).toEqual([false, true]);
        // In landscape (unseen width), fall back to PHONE_VISIBLE of height.
        turn(844, 340); // 187px visible; midpoint 93.5px.
        const side = [field(113, { tag: "textarea" }), field(114, { tag: "textarea" })]; // Midpoints at 93px and 94px.
        expect(side.map((f) => tap(f.el).defaultPrevented)).toEqual([false, true]);
        // Rotating back to portrait restores the recorded height for 390px.
        turn(390, 714);
        const again = [field(197, { tag: "textarea" }), field(198, { tag: "textarea" })];
        expect(again.map((f) => tap(f.el).defaultPrevented)).toEqual([false, true]);
        // Stored in memory only (not persisted to storage).
        expect(setItem).not.toHaveBeenCalled();
        setItem.mockRestore();
        for (const stop of following.splice(0)) stop();
        iPhone();
        const fresh = field(217, { tag: "textarea" }); // Midpoint 197px (below 55% default).
        expect(done(fresh, tap(fresh.el))).toEqual(TAKEN);
      });

      it("takes over a tap below the middle with the keyboard up, however clear of it, and leaves one above it", () => {
        const { win, showKeyboard } = iPhone();
        field(150).el.focus();
        showKeyboard(303); // 411px visible (midpoint 205.5px); window shrinks with keyboard.
        expect([keyboard(), win.innerHeight]).toEqual(["open", 411]);
        // Clear by more than KEYBOARD_MARGIN (iPad lets iOS handle this, but iPhone still pans it).
        const clear = field(411 - KEYBOARD_MARGIN - 10, { tag: "textarea" });
        expect(done(clear, tap(clear.el))).toEqual(TAKEN);
        expect(clear.focus.mock.calls).toEqual([[{ preventScroll: true }]]);
        expect(document.activeElement).toBe(clear.el);
        const above = field(225, { tag: "textarea" }); // Midpoint 205px.
        expect(done(above, tap(above.el))).toEqual(NOTHING);
        const below = field(226); // Input midpoint 206px.
        expect(done(below, tap(below.el))).toEqual(TAKEN);
      });

      it("measures a text box where its focusin would scroll it clear, at the least, and scrolls it so", () => {
        const { showKeyboard } = iPhone();
        field(150).el.focus();
        showKeyboard(303); // 411px visible: clear above 361px, midpoint 205.5px.
        // 320px textarea (y=140..460): 99px below clear threshold, midpoint at 300px.
        const tall = (room: number) => field(460, { tag: "textarea", height: 320, box: scrollBox({ room }) });
        const roomy = tall(99); // Scrolling 99px up moves its midpoint to 201px (above 205.5px), so iOS will not pan.
        expect(done(roomy, tap(roomy.el))).toEqual(NOTHING);
        roomy.el.focus(); // Native focus triggers focusin, which scrolls it clear.
        expect(roomy.scrolled.mock.calls).toEqual([[{ block: "nearest" }]]);
        const cramped = tall(90); // Only 90px of scroll room leaves midpoint at 210px (below 205.5px).
        expect(done(cramped, tap(cramped.el))).toEqual({ scrolled: true, prevented: true, focused: true });
        expect(cramped.focus.mock.calls).toEqual([[{ preventScroll: true }]]);
        expect(cramped.scrolled).toHaveBeenCalledTimes(1); // Scrolled once in touchend, not duplicated on focusin.
      });

      it("takes every input that takes text, and leaves to iOS a select, what takes none, text edited in place", () => {
        const { showKeyboard, change } = iPhone();
        for (const type of ["text", "search", "url", "tel", "email", "password", "number"]) {
          const box = field(600);
          box.el.setAttribute("type", type);
          expect(done(box, tap(box.el)), type).toEqual(TAKEN);
        }
        /** Non-text controls positioned near the bottom of the viewport. */
        const others = () => {
          const typed = (type: string) => {
            const made = field(600);
            made.el.setAttribute("type", type);
            return made;
          };
          const code = field(600, { tag: "div" });
          Object.defineProperty(code.el, "isContentEditable", { value: true });
          code.el.tabIndex = 0;
          return [field(600, { tag: "select" }), typed("date"), typed("checkbox"), field(600, { tag: "button" }), code];
        };
        for (const other of others()) expect(done(other, tap(other.el))).toEqual(NOTHING); // Keyboard closed.
        field(150).el.focus();
        showKeyboard(303);
        for (const other of others()) expect(done(other, tap(other.el))).toEqual(NOTHING); // Keyboard open.
        // Do not intercept while pinch-zoomed.
        change({ scale: 2, height: 205 });
        expect(keyboard()).toBe("open");
        const pinched = field(200, { tag: "textarea" });
        expect(done(pinched, tap(pinched.el))).toEqual(NOTHING);
      });
    });

    // Prevented taps do not place a caret natively, so place it via point lookup (or fall back to the end) without throwing.
    describe("the caret, where the finger lifted", () => {
      const TEXT = "look at the lamp\nthen the door";
      const LOOKUPS = ["caretPositionFromPoint", "caretRangeFromPoint"] as const;
      // Capture uncaught errors from touch handlers via window error events.
      const thrown: unknown[] = [];
      const heard = (e: ErrorEvent) => thrown.push(e.error);
      beforeEach(() => window.addEventListener("error", heard));
      afterEach(() => {
        window.removeEventListener("error", heard);
        for (const name of LOOKUPS) delete (document as unknown as Record<string, unknown>)[name];
        expect(thrown.splice(0)).toEqual([]);
      });

      /** Stub document.caretPositionFromPoint or caretRangeFromPoint (absent in jsdom). */
      const lookup = (name: (typeof LOOKUPS)[number], answer: [Node, number] | null | Error) => {
        const looked = vi.fn((_x: number, _y: number) => {
          if (answer instanceof Error) throw answer;
          if (answer === null) return null;
          const [node, offset] = answer;
          return name === LOOKUPS[0] ? { offsetNode: node, offset } : { startContainer: node, startOffset: offset };
        });
        Object.defineProperty(document, name, { value: looked, configurable: true });
        return looked;
      };
      /** Create a low-positioned textarea or input with an initial value and caret at 0. */
      const textBox = ({ tag = "textarea", type = "text", value = TEXT } = {}) => {
        const box = field(600, { tag });
        const el = box.el as HTMLInputElement | HTMLTextAreaElement;
        if (el instanceof HTMLInputElement) el.type = type;
        el.value = value;
        if (type !== "number") el.setSelectionRange(0, 0);
        return { ...box, el };
      };
      const caret = (el: HTMLInputElement | HTMLTextAreaElement) => [el.selectionStart, el.selectionEnd];
      /** Create a detached shadow-DOM text node matching WebKit's internal input text node. */
      const shadowText = (text: string) => {
        const host = document.createElement("div");
        return host.attachShadow({ mode: "open" }).appendChild(document.createTextNode(text));
      };
      /** Create an unrelated text node in document.body. */
      const pageText = (text: string) => {
        const p = document.createElement("p");
        made.push(p);
        return document.body.appendChild(p).appendChild(document.createTextNode(text));
      };

      it("is put where caretPositionFromPoint finds the finger in the field: the field, or the text inside it", () => {
        iPhone();
        // Standard/Chrome/Firefox behavior: returns the field element and offset.
        const one = textBox();
        const position = lookup("caretPositionFromPoint", [one.el, 5]);
        const range = lookup("caretRangeFromPoint", [one.el, 9]);
        const end = tap(one.el);
        expect(done(one, end)).toEqual(TAKEN);
        expect(document.activeElement).toBe(one.el);
        expect(caret(one.el)).toEqual([5, 5]);
        expect(position.mock.calls).toEqual([[at.clientX, at.clientY]]);
        expect(range).not.toHaveBeenCalled();
        // WebKit behavior: returns a text node inside the field's shadow DOM.
        const two = textBox();
        lookup("caretPositionFromPoint", [shadowText("look at the lamp"), 12]);
        tap(two.el);
        expect(caret(two.el)).toEqual([12, 12]);
        // Detached or external text node matching the field's value.
        const three = textBox();
        lookup("caretPositionFromPoint", [pageText(TEXT), 8]);
        tap(three.el);
        expect(caret(three.el)).toEqual([8, 8]);
      });

      it("is put where caretRangeFromPoint finds it, where only that one finds it in the field", () => {
        iPhone();
        // caretPositionFromPoint points outside the field; fall back to caretRangeFromPoint.
        for (const elsewhere of [document.body, pageText("look")]) {
          const box = textBox();
          const position = lookup("caretPositionFromPoint", [elsewhere, 0]);
          const range = lookup("caretRangeFromPoint", [shadowText(TEXT), 7]);
          tap(box.el);
          expect(caret(box.el)).toEqual([7, 7]);
          expect([position.mock.calls.length, range.mock.calls]).toEqual([1, [[at.clientX, at.clientY]]]);
        }
        // Fall back when caretPositionFromPoint returns null or is unsupported.
        const none = textBox();
        lookup("caretPositionFromPoint", null);
        lookup("caretRangeFromPoint", [none.el, 3]);
        tap(none.el);
        expect(caret(none.el)).toEqual([3, 3]);
        delete (document as unknown as Record<string, unknown>).caretPositionFromPoint;
        const older = textBox();
        lookup("caretRangeFromPoint", [shadowText(TEXT), 11]);
        tap(older.el);
        expect(caret(older.el)).toEqual([11, 11]);
      });

      it("is put at the end where no lookup finds the finger in the field, or one throws", () => {
        iPhone();
        const atTheEnd = [TEXT.length, TEXT.length];
        const tapped = (box: ReturnType<typeof textBox>) => {
          const end = tap(box.el);
          expect(done(box, end)).toEqual(TAKEN);
          return caret(box.el);
        };
        expect(tapped(textBox())).toEqual(atTheEnd); // Neither lookup API exists.
        lookup("caretPositionFromPoint", [document.body, 1]);
        lookup("caretRangeFromPoint", [pageText("look"), 2]);
        expect(tapped(textBox())).toEqual(atTheEnd); // Both point outside the field.
        lookup("caretPositionFromPoint", null);
        lookup("caretRangeFromPoint", null);
        expect(tapped(textBox())).toEqual(atTheEnd); // Both return null.
        lookup("caretPositionFromPoint", new Error("no layout"));
        lookup("caretRangeFromPoint", [shadowText(TEXT), 4]);
        expect(tapped(textBox())).toEqual(atTheEnd); // caretPositionFromPoint throws.
        lookup("caretPositionFromPoint", [document.body, 1]);
        lookup("caretRangeFromPoint", new Error("no layout"));
        expect(tapped(textBox())).toEqual(atTheEnd); // caretRangeFromPoint throws.
        // Number inputs do not support setSelectionRange; focus succeeds without throwing.
        lookup("caretPositionFromPoint", [shadowText("12"), 1]);
        const number = textBox({ tag: "input", type: "number", value: "12" });
        expect(() => tapped(number)).not.toThrow();
        expect(document.activeElement).toBe(number.el);
      });

      it("is put so in the command line, and in a field the iPad's rule takes over", () => {
        iPad();
        const command = commandLine(304);
        const line = command.el as HTMLInputElement;
        line.value = "look lamp";
        lookup("caretPositionFromPoint", [shadowText("look lamp"), 4]);
        expect(done(command, tap(line))).toEqual(TAKEN);
        expect(caret(line)).toEqual([4, 4]);
        const near = field(304);
        const box = near.el as HTMLInputElement;
        box.value = "a lamp";
        box.setSelectionRange(0, 0);
        lookup("caretPositionFromPoint", [shadowText("a lamp"), 2]);
        expect(done(near, tap(box))).toEqual(TAKEN);
        expect(caret(box)).toEqual([2, 2]);
      });

      it("is looked for where the finger lifted on the text, once the tap has scrolled the field's box", () => {
        iPad();
        // 40px short of clear with 10px scroll room: scrolls up 10px before caret lookup.
        const last = field(310, { box: scrollBox({ room: 10 }) });
        const box = last.el as HTMLInputElement;
        box.value = "north";
        let top = 270;
        box.getBoundingClientRect = () => new DOMRect(0, top, 300, 40);
        last.scrolled.mockImplementation(() => (top -= 10));
        const position = lookup("caretPositionFromPoint", [box, 3]);
        expect(done(last, tap(box))).toEqual({ scrolled: true, prevented: true, focused: true });
        expect(position.mock.calls).toEqual([[at.clientX, at.clientY - 10]]);
        expect(caret(box)).toEqual([3, 3]);
        for (const stop of following.splice(0)) stop();
        // Same coordinate adjustment when scrolling an iPhone textarea clear.
        const { showKeyboard } = iPhone();
        field(150).el.focus();
        showKeyboard(303); // Clear above 361px.
        const low = field(400, { tag: "textarea", box: scrollBox({ room: 500 }) }); // 39px below clear threshold.
        const text = low.el as HTMLTextAreaElement;
        text.value = TEXT;
        top = 360;
        text.getBoundingClientRect = () => new DOMRect(0, top, 300, 40);
        low.scrolled.mockImplementation(() => (top -= 39));
        const looked = lookup("caretPositionFromPoint", [text, 6]);
        expect(done(low, tap(text))).toEqual({ scrolled: true, prevented: true, focused: true });
        expect(looked.mock.calls).toEqual([[at.clientX, at.clientY - 39]]);
        expect(caret(text)).toEqual([6, 6]);
      });
    });
  });

  // Non-overflowing scroll containers (such as a short transcript) do not consume overscroll on iOS, causing the
  // page to bounce under a drag. Prevent single-finger touchmove while the keyboard is open if no ancestor can scroll.
  describe("a drag where nothing scrolls, while the keyboard is up", () => {
    const made: HTMLElement[] = [];
    afterEach(() => {
      for (const el of made.splice(0)) el.remove();
    });

    /** Mount `el` in `box` (default body) and queue it for cleanup. */
    const placed = <E extends HTMLElement>(el: E, box: HTMLElement = document.body): E => {
      box.append(el);
      made.push(box === document.body ? el : box);
      return el;
    };
    /** Append a paragraph inside `box`. */
    const lineIn = (box: HTMLElement) => placed(document.createElement("p"), box);

    const at = { clientX: 100, clientY: 200 };
    /** Dispatch touchstart on `el` with `fingers` active touches. */
    const down = (el: Element, fingers = 1) =>
      el.dispatchEvent(Object.assign(new Event("touchstart", { bubbles: true }), { touches: Array(fingers).fill(at) }));
    /** Dispatch a cancelable touchmove on `el` with `fingers` active touches. */
    const move = (el: Element, fingers = 1) => {
      const moved = Object.assign(new Event("touchmove", { bubbles: true, cancelable: true }), {
        touches: Array(fingers).fill(at),
      });
      el.dispatchEvent(moved);
      return moved;
    };
    /** Dispatch touchend on `el`. */
    const lift = (el: Element) =>
      el.dispatchEvent(Object.assign(new Event("touchend", { bubbles: true }), { touches: [], changedTouches: [at] }));
    /** Perform a single-finger drag on `el` and return whether touchmove was prevented. */
    const drag = (el: Element) => {
      down(el);
      const prevented = move(el).defaultPrevented;
      lift(el);
      return prevented;
    };

    for (const { ios, shrinks } of IOS) {
      it(`prevents a drag in a box that scrolls nothing, or in no box, the page able to pan or not, on ${ios}`, () => {
        const { win, showKeyboard } = fakeViewport(714, { shrinks });
        follow(win);
        showKeyboard(303);
        expect(keyboard()).toBe("open");
        const transcript = scrollBox({ more: false }); // overflow-y: auto without overflowing content.
        expect(drag(lineIn(transcript))).toBe(true);
        expect(drag(transcript)).toBe(true); // Drag directly on the container.
        // Overflowing container with overflow-y: hidden cannot scroll.
        expect(drag(lineIn(scrollBox({ overflowY: "hidden" })))).toBe(true);
        // Element outside any scroll container.
        expect(drag(placed(document.createElement("div")))).toBe(true);
      });
    }

    it("leaves a drag alone in a box that scrolls, up and down or sideways, and on a textarea's own text", () => {
      const { win, showKeyboard } = fakeViewport(714);
      follow(win);
      showKeyboard(303);
      const full = scrollBox(); // Overflowing vertical scroller.
      expect(drag(lineIn(full))).toBe(false);
      expect(drag(full)).toBe(false);
      // Horizontally scrolling strip (e.g., exits or pane tabs).
      const strip = document.createElement("nav");
      strip.style.overflowX = "auto";
      Object.defineProperties(strip, { scrollWidth: { value: 600 }, clientWidth: { value: 300 } });
      expect(drag(lineIn(placed(strip)))).toBe(false);
      // Overflowing textarea.
      const text = document.createElement("textarea");
      Object.defineProperties(text, { scrollHeight: { value: 400 }, clientHeight: { value: 100 } });
      expect(drag(placed(text))).toBe(false);
    });

    it("leaves a pinch alone, and decides once, as the touch begins", () => {
      const { win, showKeyboard } = fakeViewport(714);
      follow(win);
      showKeyboard(303);
      const line = lineIn(scrollBox({ more: false }));
      down(line);
      down(line, 2); // Second finger starts a pinch.
      expect(move(line, 2).defaultPrevented).toBe(false);
      expect(move(line, 1).defaultPrevented).toBe(true); // Back to one finger; still uses the initial touch target.
      lift(line);
      // Touch starting in a scrollable box stays unprevented even if another finger lands elsewhere.
      const scrolled = lineIn(scrollBox());
      down(scrolled);
      down(line, 2);
      expect(move(line, 1).defaultPrevented).toBe(false);
      lift(line);
    });

    it("listens for no touchmove but while the keyboard is up: not before, nor once it has gone, nor stopped", () => {
      const adds = vi.spyOn(document, "addEventListener");
      const removes = vi.spyOn(document, "removeEventListener");
      const moves = (spy: typeof adds) => spy.mock.calls.filter(([type]) => type === "touchmove");
      const { win, showKeyboard } = fakeViewport(714);
      const stop = follow(win);
      const line = lineIn(scrollBox({ more: false }));
      expect(moves(adds)).toEqual([]);
      expect(drag(line)).toBe(false);
      showKeyboard(303);
      expect(moves(adds)).toEqual([["touchmove", expect.any(Function), { passive: false }]]);
      showKeyboard(300); // Listener is attached only once while the keyboard remains open.
      expect(moves(adds)).toHaveLength(1);
      expect(drag(line)).toBe(true);
      showKeyboard(0); // Removed when the keyboard closes.
      expect(moves(removes).map(([, listener]) => listener)).toEqual([moves(adds)[0][1]]);
      expect(drag(line)).toBe(false);
      showKeyboard(303);
      expect(moves(adds)).toHaveLength(2);
      stop(); // Removed when follow() stops while the keyboard is open.
      expect(moves(removes).map(([, listener]) => listener)).toEqual([moves(adds)[0][1], moves(adds)[1][1]]);
      expect(drag(line)).toBe(false);
    });
  });

  it("stops: its properties and the keyboard's flag taken away, and nothing followed after", () => {
    const { win, change } = fakeViewport(800);
    const stop = follow(win);
    change({ height: 420 });
    expect([app(APP_HEIGHT), keyboard()]).toEqual(["420px", "open"]);
    expect(short()).toBe("");
    stop();
    expect([app(APP_HEIGHT), keyboard(), short()]).toEqual(["", undefined, undefined]);
    win.scrollTo.mockClear();
    change({ height: 800, offsetTop: 300 });
    expect([app(APP_HEIGHT), keyboard()]).toEqual(["", undefined]);
    change({ height: 420, offsetTop: 0 });
    expect([app(APP_HEIGHT), keyboard(), short()]).toEqual(["", undefined, undefined]);
    expect(win.scrollTo).not.toHaveBeenCalled();
  });

  it("does nothing where there is no visual viewport", () => {
    const win = { visualViewport: null, document } as unknown as Window;
    const stop = follow(win);
    expect(app(APP_HEIGHT)).toBe("");
    expect(keyboard()).toBeUndefined();
    stop();
  });
});

describe("the command line, over a phone's home bar", () => {
  it("has room under it for the home bar, the workspace's, which is none while the keyboard is up", async () => {
    const css = await stylesheet("Console.module.css");
    const prompt = cssRule(css, ".prompt");
    expect(prompt.padding).toBe("0.5rem var(--gutter) calc(0.5rem + var(--home-bar, 0px))");
    expect(prompt["--home-bar"]).toBeUndefined(); // Inherits --home-bar from Workspace.module.css (tested in Keyboard.test.tsx).
    expect(css).not.toContain("safe-area-inset-bottom");
    // Resize handle aligns with the prompt above the home bar.
    expect(cssRule(css, '.prompt > [role="separator"]').bottom).toBe("calc(0.5rem + var(--home-bar, 0px))");
    // Only Workspace and Login (which scrolls outside the workspace) read safe-area-inset-bottom directly.
    const sheets = await stylesheets();
    const giving = Object.keys(sheets).filter((file) => sheets[file].includes("safe-area-inset-bottom")).sort();
    expect(giving).toEqual(["components/auth/Login.module.css", "components/workspace/Workspace.module.css"]);
  });
});

describe("the page, to every edge of the screen", () => {
  it("is drawn under a phone's notch, status bar and home bar, which an app on the home screen has insets for", async () => {
    const page = await indexPage();
    const viewport = page.querySelector('meta[name="viewport"]')?.getAttribute("content") ?? "";
    expect(viewport.split(",").map((part) => part.trim())).toEqual([
      "width=device-width",
      "initial-scale=1",
      "viewport-fit=cover",
      "interactive-widget=resizes-content", // Needed for keyboard resize behavior on Android and iOS 27.
    ]);
    // Omit apple-mobile-web-app-status-bar-style so iOS does not draw blurred content under the status bar.
    expect(page.querySelector('meta[name="apple-mobile-web-app-status-bar-style"]')).toBeNull();
  });

  it("keeps the header below the status bar, in the header's own colour", async () => {
    const bar = cssRule(await stylesheet("Workspace.module.css"), ".bar");
    expect(bar.padding).toBe("calc(0.5rem + env(safe-area-inset-top, 0px)) var(--gutter) 0.5rem");
    expect(bar.background).toBe("var(--bg)"); // Opaque in both themes.
  });

  it("keeps the workspace clear of a notch at either side, in landscape", async () => {
    const workspace = cssRule(await stylesheet("Workspace.module.css"), ".workspace");
    expect(workspace["padding-inline"]).toBe("env(safe-area-inset-left, 0px) env(safe-area-inset-right, 0px)");
    // Narrow-screen popovers are fixed to the viewport and need their own horizontal insets.
    for (const file of ["AccountMenu.module.css", "LayoutMenu.module.css"]) {
      const narrow = cssRule(cssMedia(await stylesheet(file), "(max-width: 1000px)").inside, ".popover");
      expect(narrow).toMatchObject({
        position: "fixed",
        right: "calc(var(--gutter) + env(safe-area-inset-right, 0px))",
        left: "calc(var(--gutter) + env(safe-area-inset-left, 0px))",
      });
    }
  });

  it("keeps the login page in the safe area: below the status bar, beside a notch, its foot above the home bar", async () => {
    const welcome = cssRule(await stylesheet("Login.module.css"), ".welcome");
    expect(welcome).toMatchObject({
      "padding-top": "calc(12vh + env(safe-area-inset-top, 0px))",
      "padding-right": "max(calc(var(--gutter) + env(safe-area-inset-right, 0px)), var(--centred))",
      "padding-bottom": "calc(2rem + env(safe-area-inset-bottom, 0px))",
      "padding-left": "max(calc(var(--gutter) + env(safe-area-inset-left, 0px)), var(--centred))",
    });
    expect(Object.keys(welcome)).not.toContain("padding"); // No padding shorthand that would override safe-area values.
  });
});

describe("the app, fixed in place", () => {
  it("never scrolls the page itself, nor lets it bounce", async () => {
    const sheets = await stylesheets();
    const global = sheets["styles/global.css"];
    expect(cssRule(global, "html,\nbody")).toEqual({ overflow: "hidden", "overscroll-behavior": "none" });
  });

  it("is the workspace, fixed at the top of the page, as tall as what is visible, with its scrollers inside", async () => {
    const workspace = cssRule(await stylesheet("Workspace.module.css"), ".workspace");
    // Fixed at the top-left of the layout viewport at full width.
    expect(workspace).toMatchObject({
      position: "fixed",
      inset: "0 auto auto 0",
      width: "100%",
      display: "flex",
    });
    expect(workspace.height).toBe("var(--app-height, 100dvh)"); // Falls back to 100dvh when --app-height is unset.
    // Scrolling happens in inner containers.
    expect(cssRule(await stylesheet("Console.module.css"), ".output")["overflow-y"]).toBe("auto");
    expect(cssRule(await stylesheet("GuidePane.module.css"), ".scroller")["overflow-y"]).toBe("auto");
  });

  it("is the login page too, which scrolls itself, within what is visible", async () => {
    const welcome = cssRule(await stylesheet("Login.module.css"), ".welcome");
    expect(welcome).toMatchObject({
      position: "fixed",
      inset: "0 auto auto 0",
      width: "100%",
      height: "var(--app-height, 100dvh)",
      "overflow-y": "auto",
      "overscroll-behavior": "contain",
    });
    // Centers the reading column with at least --gutter plus safe-area insets on each side.
    expect(welcome["--centred"]).toBe("calc((100% - var(--column)) / 2 + var(--gutter))");
    expect(welcome["padding-left"]).toMatch(/^max\(calc\(var\(--gutter\) \+ .*\), var\(--centred\)\)$/);
    expect(welcome["padding-right"]).toMatch(/^max\(calc\(var\(--gutter\) \+ .*\), var\(--centred\)\)$/);
  });

  it("is the dialog that deletes an account too, over what is visible, since it has fields to type in", async () => {
    const css = await stylesheet("DeleteAccount.module.css");
    expect(cssRule(css, ".backdrop")).toMatchObject({
      position: "fixed",
      inset: "0 auto auto 0",
      width: "100%",
      height: "var(--app-height, 100dvh)",
    });
    expect(cssRule(css, ".dialog")["max-height"]).toBe(
      "calc(var(--app-height, 100dvh) - 2 * var(--gutter) - var(--home-bar, 0px))", // Clear of the home bar.
    );
  });

  // Scroll containers must contain overscroll so iOS does not pan the page at scroll boundaries.
  // Keyboard touch-action rules are tested in Keyboard.test.tsx.
  it("keeps each box that scrolls from passing its overscroll on to the page, but a field's own text", async () => {
    const sheets = await stylesheets();
    // JSON textareas inside scrollable views delegate overscroll to their parent container.
    const fields = [
      "components/objects/CollectionEditor.module.css .json",
      "components/objects/ValueEditor.module.css .editor textarea.json",
    ];
    const scrolls = (d: Record<string, string>) =>
      [d.overflow, d["overflow-x"], d["overflow-y"]].some((o) => o === "auto" || o === "scroll");
    const scrollers = Object.entries(sheets).flatMap(([file, css]) =>
      cssRules(css)
        .filter(({ declarations }) => scrolls(declarations))
        .map(({ selector, declarations }) => ({ at: `${file} ${selector}`, declarations })),
    );
    expect(scrollers.length).toBeGreaterThan(15);
    const kept = scrollers.filter(({ at }) => !fields.includes(at));
    expect(scrollers.length - kept.length).toBe(fields.length);
    for (const { at, declarations: d } of kept) {
      // Horizontal-only scrollers contain overscroll-behavior-x so vertical scrolling passes to the parent;
      // all others contain both axes.
      const sideways = d["overflow-x"] !== undefined && d["overflow-y"] === undefined && d.overflow === undefined;
      if (sideways) expect(d["overscroll-behavior-x"], at).toBe("contain");
      else expect(d["overscroll-behavior"], at).toBe("contain");
    }
    // Verify key scrollers are included.
    const at = kept.map((k) => k.at);
    for (const one of [
      "components/console/Console.module.css .output",
      "components/objects/ObjectBrowser.module.css .view",
      "components/guide/GuidePane.module.css .scroller",
      "components/tasks/TasksPane.module.css .tasks",
      "components/admin/AdminPane.module.css .pane",
      "components/editor/VerbEditor.module.css .editor",
    ]) {
      expect(at).toContain(one);
    }
    // Root html/body disables overscroll completely.
    expect(cssRule(sheets["styles/global.css"], "html,\nbody")["overscroll-behavior"]).toBe("none");
  });

  it("has these layers fixed to the page, and no other", async () => {
    // Exhaustive list of fixed-position layers (top-anchored shells, narrow-screen menus, and the iOS blur-fix strip).
    const sheets = await stylesheets();
    const fixed = Object.entries(sheets).flatMap(([file, css]) =>
      [...css.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/\n\s*([^{}\n]+) \{([^{}]*position: fixed[^{}]*)\}/g)].map(
        (m) => [file, m[1].trim()] as const,
      ),
    );
    expect(fixed.map(([file, selector]) => `${file} ${selector}`).sort()).toEqual([
      "components/auth/AccountMenu.module.css .popover",
      "components/auth/DeleteAccount.module.css .backdrop",
      "components/auth/Login.module.css .welcome",
      "components/workspace/LayoutMenu.module.css .popover",
      "components/workspace/Workspace.module.css .workspace",
      "styles/global.css .remove-blur",
    ]);
  });
});

describe("the strip against iOS 27's blur at the top of an app on the home screen", () => {
  const STANDALONE = "(display-mode: standalone)";

  it("is an empty element at the very top of the page, before the app's, hidden from assistive tech", async () => {
    const body = (await indexPage()).body;
    const strip = body.firstElementChild;
    expect(strip?.tagName).toBe("DIV");
    expect(strip?.className).toBe("remove-blur");
    expect(strip?.getAttribute("aria-hidden")).toBe("true");
    expect(strip?.childNodes).toHaveLength(0); // Completely empty, with no whitespace text nodes.
    expect(strip?.nextElementSibling?.id).toBe("root");
  });

  it("is styled in standalone mode alone: across the top, 11px tall, the page's colour, unseen, catching none", async () => {
    const sheets = await stylesheets();
    const global = cssMedia(sheets["styles/global.css"], STANDALONE);
    expect(cssRule(global.inside, ".remove-blur")).toEqual({
      position: "fixed",
      inset: "0 0 auto",
      "z-index": "100",
      height: "11px",
      "pointer-events": "none",
      // Uses --bg so iOS samples the theme's header color for the status bar.
      "background-color": "var(--bg)",
      "-webkit-background-clip": "text",
      "background-clip": "text",
    });
    // Must not be styled outside standalone display mode.
    const loose = Object.entries(sheets).filter(([file, css]) =>
      (file === "styles/global.css" ? global.outside : css).replace(/\/\*[\s\S]*?\*\//g, "").includes("remove-blur"),
    );
    expect(loose).toEqual([]);
  });

  it("is above everything the app stacks, the header among it", async () => {
    const sheets = await stylesheets();
    const strip = Number(cssRule(cssMedia(sheets["styles/global.css"], STANDALONE).inside, ".remove-blur")["z-index"]);
    const others = Object.values(sheets).flatMap((css) =>
      [...cssMedia(css, STANDALONE).outside.matchAll(/z-index:\s*(\d+)/g)].map((m) => Number(m[1])),
    );
    expect(others.length).toBeGreaterThan(0);
    expect(Math.max(...others)).toBeLessThan(strip);
    // Header stays in normal flow below the strip.
    expect(Object.keys(cssRule(sheets["components/workspace/Workspace.module.css"], ".bar"))).not.toContain("z-index");
  });
});

// Components observe data-keyboard and data-short to collapse chrome when both are set.
describe("the keyboard's flags, for a component", () => {
  afterEach(() => {
    delete document.documentElement.dataset.keyboard;
    delete document.documentElement.dataset.short;
  });

  it("says the chrome gives way only while both are set, and calls back as either comes or goes, until stopped", async () => {
    const root = document.documentElement;
    const changed = vi.fn();
    const stop = watchKeyboardFlags(changed);
    const settled = () => new Promise((resolve) => setTimeout(resolve, 0)); // Flush queued MutationObserver callbacks.
    expect(chromeGivesWay()).toBe(false);
    root.dataset.keyboard = "open";
    await settled();
    expect([chromeGivesWay(), changed.mock.calls.length]).toEqual([false, 1]);
    root.dataset.short = "";
    await settled();
    expect([chromeGivesWay(), changed.mock.calls.length]).toEqual([true, 2]);
    root.dataset.other = "";
    await settled();
    expect(changed).toHaveBeenCalledTimes(2); // Unrelated data-* attributes do not trigger the callback.
    delete root.dataset.other;
    delete root.dataset.keyboard;
    await settled();
    expect([chromeGivesWay(), changed.mock.calls.length]).toEqual([false, 3]);
    stop();
    root.dataset.keyboard = "open";
    await settled();
    expect([chromeGivesWay(), changed.mock.calls.length]).toEqual([true, 3]);
  });
});
