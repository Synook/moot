// Mobile visual-viewport and virtual-keyboard tracking (`data-keyboard`, `data-short`,
// `--app-height`) so iOS/Android keyboards never obscure the command line or active editor.

/** CSS custom property updated with the current visible app height in pixels (`Workspace.module.css`). */
export const APP_HEIGHT = "--app-height";

/** Minimum height reduction (CSS px) from full window height treated as an open virtual keyboard. */
export const KEYBOARD_GAP = 150;

/**
 * Visible height threshold (CSS px) below which `data-short` is set so chrome
 * collapses while the keyboard is open (covers portrait iPhone and landscape iPad,
 * while portrait iPad keeps its chrome).
 */
export const SHORT_HEIGHT = 600;

/** Maximum touch duration (ms) classified as a tap. */
export const TAP_MS = 500;

/** Maximum pointer travel (CSS px) classified as a tap. */
export const TAP_SLOP = 10;

/** Rounding tolerance (CSS px) when checking whether the layout viewport is taller than the visual viewport. */
export const PAN_SLACK = 3;

/**
 * Minimum distance (CSS px) above the keyboard required to prevent WebKit on iPad
 * from auto-scrolling on focus (`minimumDistanceFromKeyboardToTriggerScroll`).
 * Matched by bottom margin in `global.css`.
 */
export const KEYBOARD_MARGIN = 50;

/** Fallback fraction of window height assumed visible above an iPhone keyboard before first measurement. */
export const PHONE_VISIBLE = 0.55;

/** Returns whether `agent` identifies an iPhone or iPod (excluding iPads, even in desktop mode). */
export function isPhone(agent: string = navigator.userAgent): boolean {
  return /iPhone|iPod/.test(agent);
}

/**
 * Returns whether compact keyboard mode is active (`data-keyboard="open"` and
 * `data-short`), used by components that adapt alongside CSS (e.g. `VerbEditor`).
 */
export function chromeGivesWay(root: HTMLElement = document.documentElement): boolean {
  return root.dataset.keyboard === "open" && root.dataset.short !== undefined;
}

/** Subscribes to `data-keyboard` and `data-short` attribute mutations for `useSyncExternalStore`. */
export function watchKeyboardFlags(changed: () => void, root: HTMLElement = document.documentElement): () => void {
  const observer = new MutationObserver(changed);
  observer.observe(root, { attributes: true, attributeFilter: ["data-keyboard", "data-short"] });
  return () => observer.disconnect();
}

/** Input types that do not trigger a text keyboard. */
const UNTYPED = new Set(["button", "checkbox", "color", "file", "hidden", "image", "radio", "range", "reset", "submit"]);

/** Returns whether `el` is an editable form control or `contentEditable` element. */
export function isField(el: unknown): el is HTMLElement {
  if (!(el instanceof HTMLElement)) return false;
  if (el instanceof HTMLInputElement) return !UNTYPED.has(el.type);
  return el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement || el.isContentEditable === true;
}

/** Input types with a text caret (excluding native picker inputs like `date`). */
const TEXTUAL = new Set(["text", "search", "url", "tel", "email", "password", "number"]);

/** Textual `<input>` or `<textarea>` with a selection caret. */
type TextBox = HTMLInputElement | HTMLTextAreaElement;

/** Returns whether `el` is a textual `<input>` or `<textarea>` (excluding `<select>` and `contentEditable`). */
export function isTextBox(el: unknown): el is TextBox {
  return el instanceof HTMLTextAreaElement || (el instanceof HTMLInputElement && TEXTUAL.has(el.type));
}

/**
 * Returns whether `node` belongs to `box`'s text, including WebKit's internal
 * shadow DOM text node where `box.contains(node)` is false.
 */
function inText(box: TextBox, node: Node): boolean {
  if (box.contains(node)) return true;
  if (node.nodeType !== Node.TEXT_NODE) return false;
  return node.textContent === box.value || node.getRootNode() !== box.ownerDocument;
}

/**
 * Places the caret in focused `box` at viewport coordinates (`x`, `y`) via
 * `caretPositionFromPoint` / `caretRangeFromPoint`, falling back to the end of
 * the value and ignoring inputs that do not support selection ranges (e.g. `number`).
 */
function placeCaret(box: TextBox, x: number, y: number): void {
  let offset = box.value.length;
  try {
    const doc = box.ownerDocument;
    const position = doc.caretPositionFromPoint?.(x, y);
    if (position && inText(box, position.offsetNode)) offset = position.offset;
    else {
      const range = doc.caretRangeFromPoint?.(x, y);
      if (range && inText(box, range.startContainer)) offset = range.startOffset;
    }
  } catch {
    // Keep fallback offset at end of text.
  }
  try {
    box.setSelectionRange(offset, offset);
  } catch {
    // Input type does not support selection ranges.
  }
}

/** Returns whether `el` is the plain console command input (`data-command-line`, excluding CodeMirror `EvalLine`). */
export function isCommandLine(el: unknown): el is HTMLElement {
  return el instanceof HTMLElement && el.dataset.commandLine !== undefined;
}

/** Returns whether a CSS `overflow` value enables user scrolling when content overflows. */
const scrollable = (overflow: string) => overflow === "auto" || overflow === "scroll";

/** Yields vertically scrollable ancestor containers of `el` (innermost first), stopping before `document.body`. */
function* scrollBoxes(el: Element, win: Window): Generator<HTMLElement> {
  const page = el.ownerDocument.body;
  for (let box = el.parentElement; box !== null && box !== page; box = box.parentElement) {
    if (scrollable(win.getComputedStyle(box).overflowY) && box.scrollHeight > box.clientHeight) yield box;
  }
}

/**
 * Returns whether dragging `el` scrolls `el` or an ancestor container
 * (vertically, horizontally, or inside an overflowing `<textarea>`).
 * Non-overflowing containers return false so dragging them does not pan the page on iOS.
 */
function dragScrolls(el: Element, win: Window): boolean {
  const page = el.ownerDocument.body;
  for (let box: Element | null = el; box !== null && box !== page; box = box.parentElement) {
    const { overflowX, overflowY } = win.getComputedStyle(box);
    const upAndDown = scrollable(overflowY) || box instanceof HTMLTextAreaElement;
    if (upAndDown && box.scrollHeight > box.clientHeight) return true;
    if (scrollable(overflowX) && box.scrollWidth > box.clientWidth) return true;
  }
  return false;
}

/** Returns whether `el` has at least one scrollable ancestor container. */
const inScrollBox = (el: Element, win: Window) => !scrollBoxes(el, win).next().done;

/** Returns total remaining downward scroll capacity (CSS px) across all scrollable ancestors of `el`. */
function room(el: Element, win: Window): number {
  let below = 0;
  for (const box of scrollBoxes(el, win)) below += box.scrollHeight - box.scrollTop - box.clientHeight;
  return below;
}

/** Attaches visual-viewport and touch/focus listeners on `win`, returning a cleanup function. */
export function followVisualViewport(win: Window = window): () => void {
  const viewport = win.visualViewport;
  if (!viewport) return () => {};
  const doc = win.document;
  const root = doc.documentElement;
  const touch = typeof win.matchMedia === "function" ? win.matchMedia("(pointer: coarse)") : null;
  const phone = isPhone(win.navigator.userAgent);
  let tallest = { width: win.innerWidth, height: win.innerHeight }; // Max observed unzoomed height per width.
  const keyboardLeft = new Map<number, number>(); // Last observed visible height with keyboard open, keyed by width.
  let fingerDown: { x: number; y: number; at: number } | null = null;
  let pansPage = false; // Whether the current touch started outside any scrollable container.
  let movesWatched = false; // Whether the non-passive touchmove guard is currently attached.
  let focusingQuietly = false; // Suppresses redundant focusin scroll during synthetic preventScroll focus.
  let touching = false; // Defers scroll-reset until all fingers lift to avoid fighting user pans.
  let leftSlid = false;
  let reveal: number | null = null;
  let leaving: ReturnType<typeof setTimeout> | null = null;

  /** Returns the baseline window height without a virtual keyboard (max seen at this width on touch devices). */
  const fullHeight = (): number => {
    if (viewport.scale === 1) {
      if (win.innerWidth !== tallest.width) tallest = { width: win.innerWidth, height: win.innerHeight };
      else tallest.height = Math.max(tallest.height, win.innerHeight);
    }
    return touch?.matches ? tallest.height : win.innerHeight;
  };

  /** Returns whether `el` should be scrolled into view when the keyboard opens (excludes `contentEditable` and zoomed views). */
  const revealable = (el: unknown): el is HTMLElement =>
    isField(el) && el.isContentEditable !== true && viewport.scale === 1;

  /** Scrolls `field` into view minimally if it sits inside a scrollable container. */
  const scrollClear = (field: HTMLElement) => {
    if (inScrollBox(field, win)) field.scrollIntoView({ block: "nearest" });
  };

  /**
   * Returns whether iOS can pan the layout viewport (unzoomed and `innerHeight`
   * exceeds the visual viewport bottom by more than `PAN_SLACK`). False when
   * iOS 27 shrinks the layout viewport with the keyboard; true on iPad where it stays fixed.
   */
  const canPan = () => viewport.scale === 1 && win.innerHeight - (viewport.height + viewport.offsetTop) > PAN_SLACK;

  /** Distance (CSS px) `el` must move upward to clear the keyboard by `KEYBOARD_MARGIN` (<= 0 if already clear). */
  const shortOfClear = (el: Element) =>
    el.getBoundingClientRect().bottom - (viewport.height + viewport.offsetTop - KEYBOARD_MARGIN);

  /**
   * Returns whether iPhone WebKit would pan the page to center `box` on focus
   * (its vertical midpoint lies below the midpoint of the keyboard-open viewport).
   * Accounts for any upward scroll `focusin` would perform when the keyboard is open.
   */
  const phoneCentres = (box: HTMLElement): boolean => {
    const up = root.dataset.keyboard === "open";
    const visible = up ? viewport.height : (keyboardLeft.get(win.innerWidth) ?? fullHeight() * PHONE_VISIBLE);
    const rises = up ? Math.min(Math.max(shortOfClear(box), 0), room(box, win)) : 0;
    const { top, height } = box.getBoundingClientRect();
    return top + height / 2 - rises > viewport.offsetTop + visible / 2;
  };

  /** Schedules a minimal scroll on the next animation frame (after compact chrome reflows) to reveal the active field. */
  const revealField = () => {
    const field = doc.activeElement;
    if (!revealable(field)) return;
    if (reveal !== null) win.cancelAnimationFrame(reveal);
    reveal = win.requestAnimationFrame(() => {
      reveal = null;
      if (root.dataset.keyboard === "open" && doc.activeElement === field) scrollClear(field);
    });
  };

  /** Prevents single-finger drags that started outside a scrollable container from panning the page on iOS. */
  const moved = (e: Event) => {
    if (pansPage && fingers(e) === 1 && e.cancelable) e.preventDefault();
  };

  /** Attaches the non-passive `touchmove` guard only while the keyboard is open to avoid blocking scrolling otherwise. */
  const watchMoves = (up: boolean) => {
    if (up === movesWatched) return;
    movesWatched = up;
    if (up) doc.addEventListener("touchmove", moved, { passive: false });
    else doc.removeEventListener("touchmove", moved);
  };

  /** Updates `--app-height`, `data-short`, `data-keyboard`, and the `touchmove` guard. */
  const draw = (height: number, up: boolean, visible = height) => {
    root.style.setProperty(APP_HEIGHT, `${Math.round(height)}px`);
    if (visible < SHORT_HEIGHT) root.dataset.short = "";
    else delete root.dataset.short;
    const opened = up && root.dataset.keyboard !== "open";
    if (up) root.dataset.keyboard = "open";
    else delete root.dataset.keyboard;
    watchMoves(up);
    if (opened) revealField();
  };

  const follow = () => {
    const zoomed = viewport.scale !== 1;
    // Reset layout/visual viewport scroll offsets when unzoomed (deferring while a finger is down).
    const slid = win.scrollY > 0 || win.scrollX > 0 || viewport.offsetTop > 0 || viewport.offsetLeft > 0;
    if (!zoomed && slid) {
      if (touching) leftSlid = true;
      else win.scrollTo(0, 0);
    }
    // Compare unzoomed height so pinch-zoom alone does not trigger keyboard state.
    const unzoomed = viewport.height * viewport.scale;
    const up = fullHeight() - unzoomed > KEYBOARD_GAP;
    if (up && !zoomed) keyboardLeft.set(win.innerWidth, viewport.height);
    // Span from page top to visual viewport bottom when panned, or unzoomed layout height when zoomed.
    draw(zoomed ? unzoomed : viewport.height + viewport.offsetTop, up, unzoomed);
  };

  /** Immediately scrolls a newly focused field clear of an open keyboard before iOS measures it. */
  const focused = (e: FocusEvent) => {
    if (root.dataset.keyboard === "open" && !focusingQuietly && revealable(e.target)) scrollClear(e.target);
  };

  /**
   * Restores full app height on the next macrotask after blur if focus did not
   * move to another editable field, avoiding a layout jump before iOS fires resize.
   */
  const blurred = () => {
    if (root.dataset.keyboard !== "open" || !touch?.matches) return;
    if (leaving !== null) clearTimeout(leaving);
    leaving = setTimeout(() => {
      leaving = null;
      if (root.dataset.keyboard !== "open" || isField(doc.activeElement)) return;
      draw(fullHeight(), false);
    }, 0);
  };

  /** Returns the active touch count from a `TouchEvent` (0 if absent). */
  const fingers = (e: Event) => (e as Partial<TouchEvent>).touches?.length ?? 0;

  const touchStarted = (e: Event) => {
    // Decide page-pan eligibility once on the first finger down.
    if (!touching) pansPage = e.target instanceof Element && !dragScrolls(e.target, win);
    touching = true;
    const down = (e as Partial<TouchEvent>).touches;
    const finger = down?.length === 1 ? down[0] : undefined; // Multi-touch cancels tap detection.
    fingerDown = finger ? { x: finger.clientX, y: finger.clientY, at: Date.now() } : null;
  };

  /** Returns whether `e` completes a single-finger tap within `TAP_MS` and `TAP_SLOP`. */
  const aTap = (e: Event) => {
    const up = (e as Partial<TouchEvent>).changedTouches?.[0];
    if (fingerDown === null || up === undefined || fingers(e) > 0 || Date.now() - fingerDown.at > TAP_MS) return false;
    return Math.hypot(up.clientX - fingerDown.x, up.clientY - fingerDown.y) <= TAP_SLOP;
  };

  /**
   * Intercepts native tap-focus: cancels default focus scrolling, runs optional
   * `scroll()`, focuses with `preventScroll: true`, and places the caret at the
   * tap coordinates adjusted for any scroll delta.
   */
  const focusQuietly = (e: Event, field: HTMLElement, scroll?: () => void) => {
    e.preventDefault();
    const was = field.getBoundingClientRect();
    scroll?.();
    focusingQuietly = true;
    field.focus({ preventScroll: true });
    focusingQuietly = false;
    const finger = (e as Partial<TouchEvent>).changedTouches?.[0];
    if (finger === undefined || !isTextBox(field)) return;
    const now = field.getBoundingClientRect();
    placeCaret(field, finger.clientX + now.left - was.left, finger.clientY + now.top - was.top);
  };

  /**
   * Intercepts taps on unfocused fields that iOS would otherwise pan the page to
   * center: always for the command line on coarse pointers, for iPhone text boxes
   * below the visible midpoint, and on iPad/other devices when the keyboard is up
   * and scroll containers lack room to bring the field clear by `KEYBOARD_MARGIN`.
   */
  const tappedInto = (e: Event) => {
    const field = e.target;
    if (!e.cancelable || !aTap(e) || !isField(field) || field === doc.activeElement) return;
    if (isCommandLine(field) && touch?.matches && viewport.scale === 1) {
      focusQuietly(e, field);
      return;
    }
    if (phone) {
      if (!isTextBox(field) || viewport.scale !== 1 || !phoneCentres(field)) return;
      focusQuietly(e, field, () => {
        if (root.dataset.keyboard === "open") scrollClear(field);
      });
      return;
    }
    if (root.dataset.keyboard !== "open" || !canPan()) return;
    if (field.isContentEditable === true || field instanceof HTMLSelectElement) return;
    const needed = shortOfClear(field);
    if (needed <= 0) return;
    const below = room(field, win);
    if (below >= needed) return; // Leave to native focus so `focusin` scrolls it clear without shifting hit-testing.
    focusQuietly(e, field, () => {
      if (below > 0) field.scrollIntoView({ block: "nearest" });
    });
  };

  /** Resets any deferred scroll offset once the final touch lifts or cancels. */
  const lifted = (e: Event) => {
    touching = fingers(e) > 0;
    if (touching) return;
    const slid = win.scrollY > 0 || win.scrollX > 0 || viewport.offsetTop > 0 || viewport.offsetLeft > 0;
    if (!leftSlid && (!slid || viewport.scale !== 1)) return;
    leftSlid = false;
    follow();
  };

  const touched = (e: Event) => {
    lifted(e);
    tappedInto(e);
  };

  follow();
  viewport.addEventListener("resize", follow);
  viewport.addEventListener("scroll", follow);
  doc.addEventListener("touchstart", touchStarted, { passive: true });
  // Non-passive so `tappedInto` can cancel default focus-panning (touchend does not block scroll start).
  doc.addEventListener("touchend", touched, { passive: false });
  doc.addEventListener("touchcancel", lifted, { passive: true });
  doc.addEventListener("focusin", focused);
  doc.addEventListener("focusout", blurred);
  return () => {
    if (reveal !== null) win.cancelAnimationFrame(reveal);
    if (leaving !== null) clearTimeout(leaving);
    viewport.removeEventListener("resize", follow);
    viewport.removeEventListener("scroll", follow);
    doc.removeEventListener("touchstart", touchStarted);
    doc.removeEventListener("touchend", touched);
    doc.removeEventListener("touchcancel", lifted);
    watchMoves(false);
    doc.removeEventListener("focusin", focused);
    doc.removeEventListener("focusout", blurred);
    root.style.removeProperty(APP_HEIGHT);
    delete root.dataset.keyboard;
    delete root.dataset.short;
  };
}
