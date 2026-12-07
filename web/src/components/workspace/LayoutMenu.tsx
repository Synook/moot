// Header Layout menu and column/text-width resize handles.
// In build mode, toggles pane visibility, column count (Auto/1/2/3), exits bar, and layout reset.
// In play mode, selects console text width presets and provides the centered PlayGrip handle.
// Resizer and PlayGrip share the accessible Edge separator (pointer drag, arrows/Home/End, double-click/Enter reset).

import {
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import {
  COLUMN_CHOICES,
  COLUMNS,
  DEFAULT_LAYOUT,
  PANES,
  PLAY_MIN,
  PLAY_PRESETS,
  playFromPixels,
  playPixels,
  playPreset,
  playRem,
  type ColumnCount,
  type ColumnsChoice,
  type Layout,
  type PaneId,
  type PlayMeasure,
  type PlayWidth,
  type SideColumn,
} from "../../layout";
import styles from "./LayoutMenu.module.css";

interface MenuProps {
  layout: Layout;
  /** Play mode shows text-width controls; build mode shows pane toggles and column counts. */
  playing?: boolean;
  /** Panes available to the current user (e.g. Admin only for admins). */
  available: ReadonlySet<PaneId>;
  onToggle: (pane: PaneId, shown: boolean) => void;
  onReset: () => void;
  /** Updates console text width in play mode. */
  onPlayWidth: (play: PlayWidth) => void;
  /** Toggles the exits chip row above the command line. */
  onExits?: (shown: boolean) => void;
  /** Current responsive column count used when `columns` is `"auto"`. */
  byWidth?: ColumnCount;
  /** Updates the column count preference in build mode. */
  onColumns?: (columns: ColumnsChoice) => void;
}

/** Formats the description for the Auto column count option (e.g. "2 at this width"). */
export const autoLabel = (n: ColumnCount) => (n === 1 ? "1 pane at a time at this width" : `${n} at this width`);

/** Formats a text-width value for display ("50rem" or "the window"). */
function remLabel(rem: number | "full"): string {
  return rem === "full" ? "the window" : `${rem}rem`;
}

/** Returns the preset label for `play`, or "Custom" for a dragged width. */
function playLabel(play: PlayWidth): string {
  const preset = playPreset(play);
  return preset ? PLAY_PRESETS.find((p) => p.id === preset)!.label : "Custom";
}

export function LayoutMenu(props: MenuProps) {
  const { layout, playing = false, available, onToggle, onReset, onPlayWidth, onExits, byWidth, onColumns } = props;
  const id = useId();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const shownCount = PANES.filter((p) => available.has(p.id) && layout.shown[p.id]).length;

  // Close the popover when clicking outside.
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [open]);

  function onKeyDown(e: KeyboardEvent) {
    if (e.key !== "Escape" || !open) return;
    e.stopPropagation(); // close menu without bubbling Escape to the workspace/console
    setOpen(false);
    button.current?.focus();
  }

  return (
    <div className={styles.menu} ref={box} onKeyDown={onKeyDown}>
      <button
        ref={button}
        type="button"
        className={`button ${styles.toggle}`}
        aria-expanded={open}
        aria-controls={id}
        title={playing ? "Choose how wide the console's text is" : "Show or hide the panes, and resize the columns"}
        onClick={() => setOpen((o) => !o)}
      >
        Layout
      </button>
      {open && playing && (
        <div id={id} className={styles.popover} data-playing="true" role="group" aria-label="Layout">
          <PlayWidths play={layout.play} onChoose={onPlayWidth} />
          <p className={styles.hint}>
            Or drag the grip at the right of the command line, and the text stays centred. Double-click it for
            Comfortable.
          </p>
          {onExits && <ExitsSwitch shown={layout.exits} onChange={onExits} />}
          <span className={styles.buttons}>
            <button type="button" className="button" onClick={() => onPlayWidth(DEFAULT_LAYOUT.play)}>
              Reset width
            </button>
          </span>
        </div>
      )}
      {open && !playing && (
        <div id={id} className={styles.popover} role="group" aria-label="Layout">
          {COLUMNS.map((column) => {
            const panes = PANES.filter((p) => p.column === column.id && available.has(p.id));
            return (
              <fieldset key={column.id} className={styles.column}>
                <legend>{column.label}</legend>
                {panes.map((p) => {
                  const shown = layout.shown[p.id];
                  const last = shown && shownCount <= 1;
                  return (
                    <label key={p.id} className={styles.check} title={last ? "You can't hide the last pane" : undefined}>
                      <input
                        type="checkbox"
                        checked={shown}
                        disabled={last}
                        onChange={(e) => onToggle(p.id, e.target.checked)}
                      />
                      {p.label}
                    </label>
                  );
                })}
              </fieldset>
            );
          })}
          {onColumns && <ColumnsChoices chosen={layout.columns} byWidth={byWidth} onChoose={onColumns} />}
          {onExits && <ExitsSwitch shown={layout.exits} onChange={onExits} />}
          <p className={styles.hint}>
            Drag the edge of a side column to resize it. Double-click the edge for its first width.
          </p>
          <span className={styles.buttons}>
            <button type="button" className="button" onClick={onReset}>
              Reset
            </button>
          </span>
        </div>
      )}
    </div>
  );
}

/** Helper text explaining that turning off exits leaves `@exits` as the way to view them. */
export const EXITS_HINT = "The only place the window shows exits. With it off, @exits lists them.";

/** Switch toggling the exits row above the command line. */
function ExitsSwitch({ shown, onChange }: { shown: boolean; onChange: (shown: boolean) => void }) {
  const hint = useId();
  return (
    <span className={styles.switch}>
      <label className={styles.check} title="The exits of the room you are in, as buttons that go through them">
        <input
          type="checkbox"
          role="switch"
          checked={shown}
          aria-describedby={hint}
          onChange={(e) => onChange(e.target.checked)}
        />
        Exits above the command line
      </label>
      <span id={hint} className={styles.switchHint}>
        {EXITS_HINT}
      </span>
    </span>
  );
}

/** Radio group choosing build-mode column count (Auto, 1, 2, or 3). */
function ColumnsChoices({
  chosen,
  byWidth,
  onChoose,
}: {
  chosen: ColumnsChoice;
  byWidth?: ColumnCount;
  onChoose: (columns: ColumnsChoice) => void;
}) {
  const id = useId();
  return (
    <fieldset className={`${styles.column} ${styles.columns}`}>
      <legend>Columns</legend>
      <span className={styles.row}>
        {COLUMN_CHOICES.map((c) => (
          <label key={c.id} className={styles.check}>
            <input
              type="radio"
              name={`${id}columns`}
              checked={chosen === c.id}
              aria-describedby={c.id === "auto" && byWidth ? `${id}auto` : undefined}
              onChange={() => onChoose(c.id)}
            />
            {c.label}
          </label>
        ))}
      </span>
      {byWidth && (
        <span id={`${id}auto`} className={styles.size}>
          Auto: {autoLabel(byWidth)}
        </span>
      )}
    </fieldset>
  );
}

/** Radio group choosing play-mode console text width presets (plus Custom when dragged). */
function PlayWidths({ play, onChoose }: { play: PlayWidth; onChoose: (play: PlayWidth) => void }) {
  const id = useId();
  const chosen = playPreset(play);
  const choice = (key: string, label: string, size: string, checked: boolean, choose: () => void) => (
    <span key={key} className={styles.choice}>
      <label className={styles.check}>
        <input type="radio" name={`${id}width`} checked={checked} aria-describedby={`${id}${key}`} onChange={choose} />
        {label}
      </label>
      <span id={`${id}${key}`} className={styles.size}>
        {size}
      </span>
    </span>
  );
  return (
    <fieldset className={styles.column}>
      <legend>Text width</legend>
      {PLAY_PRESETS.map((p) => choice(p.id, p.label, remLabel(p.rem), chosen === p.id, () => onChoose(p.id)))}
      {chosen === null && choice("custom", "Custom", remLabel(playRem(play)), true, () => onChoose(play))}
    </fieldset>
  );
}

interface ResizerProps {
  /** Side column resized by this handle (right edge for left column, left edge for right column). */
  column: SideColumn;
  label: string;
  /** Returns the column's current width in pixels. */
  current: () => number;
  /** Reports updated width in pixels during drag and on completion (`done`); null resets to default. */
  onResize: (width: number | null, done: boolean) => void;
  min: number;
  max: number;
}

/** Draggable and keyboard-accessible edge handle for resizing a side column. */
export function Resizer({ column, ...edge }: ResizerProps) {
  return <Edge side={column === "left" ? "right" : "left"} {...edge} />;
}

interface PlayGripProps {
  play: PlayWidth;
  /** Returns the rendered console column width in pixels (0 if unmeasurable). */
  measure: () => number;
  /** Returns available container width in pixels. */
  room: () => number;
  /** Reports updated play width during drag and on completion (`done`). */
  onResize: (play: PlayWidth, done: boolean) => void;
}

/** Parses a CSS length in px or rem into pixels, falling back to `otherwise`. */
function pixels(value: string, rem: number, otherwise: number): number {
  const n = parseFloat(value);
  if (!Number.isFinite(n)) return otherwise;
  return value.trim().endsWith("rem") ? n * rem : n;
}

/** Reads current root font size and `--gutter` in pixels alongside available `room`. */
function measurePlay(room: number): PlayMeasure {
  const root = getComputedStyle(document.documentElement);
  const rem = pixels(root.fontSize, 16, 16);
  return { rem, gutter: pixels(root.getPropertyValue("--gutter"), rem, 16), room };
}

/** Accessible label for the play-mode text-width resize grip. */
export const TEXT_WIDTH = "Text width";

/** Centered resize grip beside the play-mode command line, widening or narrowing both margins symmetrically. */
export function PlayGrip({ play, measure, room, onResize }: PlayGripProps) {
  const now = measurePlay(room());
  const current = () => measure() || playPixels(play, measurePlay(room()));
  const resize = (px: number | null, done: boolean) =>
    onResize(px === null ? DEFAULT_LAYOUT.play : playFromPixels(px, measurePlay(room())), done);
  return (
    <Edge
      side="right"
      centred
      grip
      label={TEXT_WIDTH}
      current={current}
      value={playPixels(play, now)}
      valueText={`${playLabel(play)}, ${remLabel(playRem(play))}`}
      onResize={resize}
      min={Math.round(playPixels(PLAY_MIN, now))}
      max={Math.round(now.room)}
      step={now.rem}
      first="Comfortable"
    >
      {/* 2x3 dot grip icon */}
      <svg viewBox="0 0 6 14" width="6" height="14" aria-hidden="true" focusable="false">
        {[1, 5].map((x) => [2, 7, 12].map((y) => <circle key={`${x}-${y}`} cx={x} cy={y} r="1" />))}
      </svg>
    </Edge>
  );
}

interface EdgeProps {
  /** Which edge of the target element this handle sits on ("right" widens on drag right; "left" widens on drag left). */
  side: "left" | "right";
  /** When true, applies 2x delta so a centered column resizes symmetrically around its center. */
  centred?: boolean;
  /** Renders inline as a grip button rather than an absolute edge overlay. */
  grip?: boolean;
  children?: ReactNode;
  label: string;
  /** Returns the target's current width in pixels. */
  current: () => number;
  /** Explicit ARIA `valuenow` in pixels when known more accurately than `current()`. */
  value?: number;
  /** Human-readable ARIA `valuetext` (e.g. preset name and rem width). */
  valueText?: string;
  /** Reports updated width in pixels during drag and on completion (`done`); null resets to default. */
  onResize: (width: number | null, done: boolean) => void;
  min: number;
  max: number;
  /** Arrow-key step in pixels (multiplied by 4 when Shift is held). */
  step?: number;
  /** Label for the default width restored by double-click or Enter. */
  first?: string;
}

/** Default arrow-key step (px) and Shift multiplier. */
const STEP = 16;
const BIG = 4;

function Edge({
  side,
  centred = false,
  grip = false,
  children,
  label,
  current,
  value,
  valueText,
  onResize,
  min,
  max,
  step = STEP,
  first = "its first width",
}: EdgeProps) {
  const stop = useRef<(() => void) | null>(null);
  const sign = side === "right" ? 1 : -1; // dragging right widens a right-edge handle and narrows a left-edge handle
  const scale = centred ? 2 : 1; // symmetric resize doubles width change per dragged pixel
  useEffect(() => () => stop.current?.(), []);

  function onPointerDown(e: ReactPointerEvent) {
    if (e.button !== 0) return;
    e.preventDefault();
    const x0 = e.clientX;
    const w0 = current();
    const at = (ev: PointerEvent) => w0 + sign * scale * (ev.clientX - x0);
    const move = (ev: PointerEvent) => onResize(at(ev), false);
    const up = (ev: PointerEvent) => {
      finish();
      onResize(at(ev), true);
    };
    const finish = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      delete document.documentElement.dataset.resizing;
      stop.current = null;
    };
    stop.current?.();
    stop.current = finish;
    document.documentElement.dataset.resizing = "true"; // apply resize cursor globally and suppress text selection while dragging
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  }

  function onKeyDown(e: KeyboardEvent) {
    const by = (e.shiftKey ? BIG : 1) * step * scale;
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      onResize(current() + sign * (e.key === "ArrowRight" ? by : -by), true);
    } else if (e.key === "Home" || e.key === "End") {
      // Home/End snap to the narrowest or widest width depending on handle side.
      e.preventDefault();
      onResize((e.key === "End") === (side === "right") ? max : min, true);
    } else if (e.key === "Enter") {
      e.preventDefault();
      onResize(null, true);
    }
  }

  const now = Math.round(value ?? current());
  return (
    <div
      className={grip ? styles.grip : styles.resizer}
      data-side={side}
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={now}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-valuetext={valueText}
      tabIndex={0}
      title={`${label}. Drag it or use the arrow keys. Double-click it or press Enter for ${first}.`}
      onPointerDown={onPointerDown}
      onKeyDown={onKeyDown}
      onDoubleClick={() => onResize(null, true)}
    >
      {children}
    </div>
  );
}
