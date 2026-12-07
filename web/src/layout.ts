// Persisted workspace layout state (`localStorage`): visible Build-mode panes,
// column count (`auto` / 1 / 2 / 3), dragged side-column widths, Play-mode text
// width, exits chip strip toggle, and active side tab in 2-column mode.
// Migrates legacy pane keys (`browse`/`gallery` -> `objects`, `players` -> `admin`)
// and ignores removed `inbox` keys.

export type PaneId = "objects" | "guide" | "console" | "editor" | "tasks" | "admin";
export type Column = "left" | "centre" | "right";
export type SideColumn = "left" | "right";

/** Number of visible columns in Build mode (1 for phone, 2 for medium, 3 for desktop). */
export type ColumnCount = 1 | 2 | 3;
/** Layout menu column setting: responsive `"auto"` or a fixed column count. */
export type ColumnsChoice = "auto" | ColumnCount;
export const COLUMN_CHOICES: readonly { id: ColumnsChoice; label: string }[] = [
  { id: "auto", label: "Auto" },
  { id: 1, label: "1" },
  { id: 2, label: "2" },
  { id: 3, label: "3" },
];
/** Breakpoints matching `Workspace.module.css`: 1 column <= 1000px, 2 columns < 1280px. */
export const NARROW = "(max-width: 1000px)";
export const MEDIUM = "(max-width: 1279px)";

/** Resolves the `"auto"` column count from viewport width breakpoints. */
export function autoColumns(narrow: boolean, medium: boolean): ColumnCount {
  return narrow ? 1 : medium ? 2 : 3;
}

/** Resolves the effective Build-mode column count from user choice and viewport width. */
export function columnCount(choice: ColumnsChoice, byWidth: ColumnCount): ColumnCount {
  return choice === "auto" ? byWidth : choice;
}

/** Side-column tab IDs (rendered in a single tabbed side column in 2-column mode). */
export type SideTab = "objects" | "guide" | "verb" | "tasks" | "admin";
export const SIDE_TABS: readonly SideTab[] = ["objects", "guide", "verb", "tasks", "admin"];
/** Returns whether `tab` belongs to the left column in 3-column mode. */
export const isLeftTab = (tab: SideTab): tab is "objects" | "guide" => tab === "objects" || tab === "guide";

export interface PaneInfo {
  id: PaneId;
  label: string;
  column: Column;
}

/** Build-mode panes grouped by default column in tab display order. */
export const PANES: readonly PaneInfo[] = [
  { id: "objects", label: "Objects", column: "left" },
  { id: "guide", label: "Guide", column: "left" },
  { id: "console", label: "Console", column: "centre" },
  { id: "editor", label: "Editor", column: "right" },
  { id: "tasks", label: "Tasks", column: "right" },
  { id: "admin", label: "Admin", column: "right" },
];

/** Legacy pane IDs merged into `objects` when loading older saved layouts. */
const FORMER_OBJECTS: readonly string[] = ["browse", "gallery"];
/** Legacy pane ID renamed to `admin` when loading older saved layouts. */
const FORMER_ADMIN = "players";

export const COLUMNS: readonly { id: Column; label: string }[] = [
  { id: "left", label: "Left" },
  { id: "centre", label: "Centre" },
  { id: "right", label: "Right" },
];

/** Named Play-mode console width presets in the Layout menu. */
export type PlayPreset = "narrow" | "comfortable" | "wide" | "full";
/** Play-mode console text width: a named preset or a custom dragged width in `rem`. */
export type PlayWidth = PlayPreset | number;

export interface Layout {
  shown: Record<PaneId, boolean>;
  /** Custom left-column width in pixels, or `null` for the CSS default. */
  left: number | null;
  /** Custom right-column width in pixels, or `null` for the CSS default. */
  right: number | null;
  /** Console text width in Play mode. */
  play: PlayWidth;
  /** Whether the room exits chip strip is shown above the command line. */
  exits: boolean;
  /** Build-mode column layout mode (`"auto"` or explicit count). */
  columns: ColumnsChoice;
  /** Last active side tab for 2-column mode (`null` selects the first visible tab). */
  side: SideTab | null;
}

/** `localStorage` key for persisted workspace layout preferences. */
export const LAYOUT_KEY = "moot.layout";

export const DEFAULT_LAYOUT: Layout = {
  shown: { objects: true, guide: true, console: true, editor: true, tasks: true, admin: true },
  left: null,
  right: null,
  play: "comfortable",
  exits: true,
  columns: "auto",
  side: null,
};

/** Drag width bounds (px) for side columns and minimum console width between them. */
export const WIDTH_LIMITS: Record<SideColumn, { min: number; max: number }> = {
  left: { min: 192, max: 800 },
  right: { min: 256, max: 1200 },
};
export const CONSOLE_MIN = 256;
/** Fallback side-column widths (px) used before first drag when DOM measurement is unavailable. */
export const DEFAULT_WIDTHS: Record<SideColumn, number> = { left: 352, right: 560 };

/** Named Play-mode console text widths in `rem` (column adds `2 * var(--gutter)`), or `"full"`. */
export const PLAY_PRESETS: readonly { id: PlayPreset; label: string; rem: number | "full" }[] = [
  { id: "narrow", label: "Narrow", rem: 36 },
  { id: "comfortable", label: "Comfortable", rem: 50 },
  { id: "wide", label: "Wide", rem: 66 },
  { id: "full", label: "Full", rem: "full" },
];
/** Minimum dragged Play-mode console text width in `rem`. */
export const PLAY_MIN = 24;
/** Snap granularity for dragged Play-mode widths (quarter-rem increments). */
const PLAY_GRAIN = 4;

/** Resolves `play` to a numeric text width in `rem`, or `"full"`. */
export function playRem(play: PlayWidth): number | "full" {
  return typeof play === "number" ? play : PLAY_PRESETS.find((p) => p.id === play)!.rem;
}

/** Returns the matching `PlayPreset` ID for `play`, or `null` for a custom width. */
export function playPreset(play: PlayWidth): PlayPreset | null {
  return typeof play === "string" ? play : (PLAY_PRESETS.find((p) => p.rem === play)?.id ?? null);
}

/** Returns the CSS `max-width` value for the Play-mode column (including horizontal gutters). */
export function playColumn(play: PlayWidth): string {
  const rem = playRem(play);
  return rem === "full" ? "none" : `calc(${rem}rem + 2 * var(--gutter))`;
}

/** Clamps a dragged Play-mode text width to at least `PLAY_MIN`, rounded to quarter-rem steps. */
export function clampPlay(rem: number): number {
  return Math.max(PLAY_MIN, Math.round(rem * PLAY_GRAIN) / PLAY_GRAIN);
}

/** Viewport metrics (px) used to convert Play-mode column widths between pixels and `rem`. */
export interface PlayMeasure {
  rem: number;
  gutter: number;
  room: number;
}

/** Converts `play` to a pixel column width (including gutters), clamped to `room`. */
export function playPixels(play: PlayWidth, { rem, gutter, room }: PlayMeasure): number {
  const text = playRem(play);
  return text === "full" ? room : Math.min(room, text * rem + 2 * gutter);
}

/** Converts a dragged pixel width back to a `PlayWidth` (`"full"` once it reaches `room`). */
export function playFromPixels(px: number, { rem, gutter, room }: PlayMeasure): PlayWidth {
  return px >= room - 0.5 ? "full" : clampPlay((px - 2 * gutter) / rem);
}

function playWidth(value: unknown): PlayWidth {
  if (typeof value === "number" && Number.isFinite(value)) return clampPlay(value);
  return PLAY_PRESETS.find((p) => p.id === value)?.id ?? DEFAULT_LAYOUT.play;
}

/** Clamps a side column width `px` within its limits and available `room` minus `others`. */
export function clampWidth(column: SideColumn, px: number, room = 0, others = 0): number {
  const { min, max } = WIDTH_LIMITS[column];
  const upper = room > 0 ? Math.min(max, room - others) : max;
  return Math.round(Math.max(min, Math.min(upper, px)));
}

function width(value: unknown, column: SideColumn): number | null {
  return typeof value === "number" && Number.isFinite(value) ? clampWidth(column, value) : null;
}

/** Loads and validates saved layout from `localStorage`, migrating legacy pane keys and falling back to defaults. */
export function loadLayout(): Layout {
  let stored: unknown;
  try {
    stored = JSON.parse(localStorage.getItem(LAYOUT_KEY) ?? "null");
  } catch {
    return DEFAULT_LAYOUT;
  }
  if (typeof stored !== "object" || stored === null) return DEFAULT_LAYOUT;
  const { shown, left, right, play, exits, columns, side } = stored as Record<string, unknown>;
  const flags = (typeof shown === "object" && shown !== null ? shown : {}) as Record<string, unknown>;
  const layout: Layout = {
    shown: { ...DEFAULT_LAYOUT.shown },
    left: width(left, "left"),
    right: width(right, "right"),
    play: playWidth(play),
    exits: typeof exits === "boolean" ? exits : DEFAULT_LAYOUT.exits,
    columns: COLUMN_CHOICES.find((c) => c.id === columns)?.id ?? DEFAULT_LAYOUT.columns,
    side: SIDE_TABS.find((t) => t === side) ?? null,
  };
  for (const pane of PANES) {
    if (typeof flags[pane.id] === "boolean") layout.shown[pane.id] = flags[pane.id] as boolean;
  }
  // Migrate legacy "players" flag to "admin".
  if (typeof flags.admin !== "boolean" && typeof flags[FORMER_ADMIN] === "boolean") {
    layout.shown.admin = flags[FORMER_ADMIN] as boolean;
  }
  // Migrate legacy "browse"/"gallery" flags to "objects".
  if (typeof flags.objects !== "boolean") {
    const former = FORMER_OBJECTS.filter((id) => typeof flags[id] === "boolean");
    if (former.length > 0) layout.shown.objects = former.some((id) => flags[id] === true);
  }
  // Ensure at least one non-admin pane remains visible.
  if (!PANES.some((p) => p.id !== "admin" && layout.shown[p.id])) layout.shown.console = true;
  return layout;
}

export function saveLayout(layout: Layout): void {
  try {
    localStorage.setItem(LAYOUT_KEY, JSON.stringify(layout));
  } catch {
    // Ignore storage quota or privacy-mode errors.
  }
}

export function forgetLayout(): void {
  try {
    localStorage.removeItem(LAYOUT_KEY);
  } catch {
    // Ignore storage access errors.
  }
}

/** Builds CSS `grid-template-columns` tracks for visible 3-column Build-mode panes. */
export function gridColumns(layout: Layout, visible: Record<Column, boolean>): string {
  // When the console is hidden, let the last visible column fill remaining space.
  const fill: Column | null = visible.centre ? null : visible.right ? "right" : "left";
  const tracks: string[] = [];
  if (visible.left) {
    tracks.push(
      fill === "left" ? "minmax(0, 1fr)" : layout.left === null ? "minmax(16rem, 22rem)" : `${layout.left}px`,
    );
  }
  if (visible.centre) tracks.push("minmax(16rem, 1fr)");
  if (visible.right) {
    tracks.push(
      fill === "right" ? "minmax(0, 1fr)" : layout.right === null ? "minmax(24rem, 1.15fr)" : `${layout.right}px`,
    );
  }
  return tracks.join(" ");
}

/** Builds CSS `grid-template-columns` tracks for 2-column mode (console + tabbed side column). */
export function pairedColumns(layout: Layout, console: boolean, side: boolean): string {
  if (!console || !side) return "minmax(0, 1fr)";
  return `minmax(16rem, 1fr) ${layout.right === null ? "minmax(24rem, 1.15fr)" : `${layout.right}px`}`;
}

/** Returns whether a side column's resize handle should be active in 3-column mode. */
export function resizable(column: SideColumn, visible: Record<Column, boolean>): boolean {
  if (!visible[column]) return false;
  if (column === "left") return visible.centre || visible.right;
  return visible.centre; // Without the console, the right column fills remaining width and left's handle resizes both.
}
