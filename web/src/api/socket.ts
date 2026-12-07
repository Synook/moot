// Reconnecting WebSocket client (WorldSocket) and connection close-code constants.

import { api, ApiError, unreachable } from "./client";
import { parseEvent, type CommandMessage, type WorldEvent } from "./events";

export type ConnectionState = "connecting" | "connected" | "disconnected";

export interface Status {
  state: ConnectionState;
  /** Human-readable status text (e.g. "Connected", "Connecting…", "Disconnected. Trying again in 5s…"). */
  text: string;
  /** Seconds remaining until the next reconnect attempt, when disconnected and retrying. */
  retryIn?: number;
}

export interface WorldSocketOptions {
  /** Called for inbound server events and client-generated notices (e.g. "Disconnected."). */
  onEvent: (event: WorldEvent) => void;
  onStatus: (status: Status) => void;
  /** Called when the session has ended; the socket stays closed. */
  onLoggedOut: (message?: string) => void;
  /**
   * Called when the player leaves via `@quit` while their session remains valid.
   * If omitted, `@quit` falls back to `onLoggedOut`.
   */
  onLeft?: (message?: string) => void;
  /** Called when the server boots the connection (`CLOSE_BOOTED`); stays closed until restarted. */
  onKicked?: (message: string) => void;
  /** Called when another tab takes over the connection (`CLOSE_REPLACED`); stays closed until `takeOver`. */
  onReplaced?: (message: string) => void;
  /** Override WebSocket URL (defaults to `/ws` on the current host). */
  url?: string;
  /** Stable per-tab page ID sent on `?page=` (defaults to `PAGE`). */
  page?: string;
  /** Outage duration in ms before emitting "Disconnected." (defaults to `DISCONNECTED_AFTER`). */
  disconnectedAfter?: number;
}

/**
 * Gateway close codes that suppress automatic reconnect:
 * - `CLOSE_LOGGED_OUT`: session ended (or `@quit`, distinguished via `/api/me`).
 * - `CLOSE_BOOTED`: admin boot (session remains valid).
 * - `CLOSE_REPLACED`: another tab took over the player's single connection.
 */
export const CLOSE_LOGGED_OUT = 4000;
export const CLOSE_BOOTED = 4002;
export const CLOSE_REPLACED = 4004;
/** Client close code sent on page unload or `stop()` so the server disconnects immediately without grace. */
export const CLOSE_LEAVING = 4001;
/** Fallback console message when booted without a server reason. */
export const BOOTED = "You are disconnected from the world.";
/** Fallback console message when replaced by another tab without a server reason. */
export const ELSEWHERE = "You are playing in another window.";
/** Header status text shown while another tab owns the connection. */
export const ELSEWHERE_STATUS = "In another window";

/**
 * Random per-tab ID kept in memory and sent on `?page=` so the server can associate
 * reconnects with the active tab. Uses `getRandomValues` (available over plain HTTP too).
 */
export const PAGE: string = randomPage();

function randomPage(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

const FIRST_RETRY = 1000;
const LAST_RETRY = 30000;
/**
 * Outage duration (ms) before printing "Disconnected." in the transcript.
 * Matches the server's default 90-second presence grace period (`serve --presence-grace`).
 */
export const DISCONNECTED_AFTER = 90_000;
/** Delay (ms) to hold fresh-connection greeting events while waiting to see if `resumed` arrives. */
const GREETING_WAIT = 250;
/**
 * Window (ms) after returning to the foreground during which a socket close is attributed
 * to background suspension (iOS often delays firing `onclose` until the tab resumes).
 */
const LATE_CLOSE = 5000;

/** Returns true for fresh-connection greeting events ("Connected as ..." and MOTD). */
function greets(event: WorldEvent): boolean {
  return event.type === "motd" || (event.type === "system" && event.text.startsWith("Connected as "));
}

/**
 * Reconnecting WebSocket client for a player's single world connection.
 *
 * - Exponential backoff reconnect on unexpected drops, checking `/api/me` to detect expired sessions.
 * - Single-connection ownership per page ID (`?page=`): first connect sends `&fresh=1`, explicit
 *   reclaim sends `&takeover=1`; replaced tabs stop until `takeOver()`.
 * - Lifecycle handling: `pagehide` sends `CLOSE_LEAVING`; `visibilitychange` leaves the socket open
 *   while hidden, detects silently dropped iOS sockets on return, and reconnects immediately.
 * - Grace resumption: suppresses duplicate greeting events when `resumed` arrives and attaches
 *   client-measured `away` duration; emits "Disconnected." once after `DISCONNECTED_AFTER`.
 */
export class WorldSocket {
  private readonly options: WorldSocketOptions;
  private socket: WebSocket | null = null;
  private wanted = false;
  private retryDelay = FIRST_RETRY;
  private retryTimer: ReturnType<typeof setTimeout> | undefined;
  private retryIn = 0; // seconds until next reconnect attempt
  private attempt = 0; // incremented per socket to ignore stale /api/me responses
  private runs = 0; // incremented on start/stop to ignore stale logout checks
  private opened = false; // true once any socket for this tab has opened (&fresh=1 on first)
  private taking = false; // true during takeOver() until a socket opens (&takeover=1)
  private replaced = false; // true after CLOSE_REPLACED until takeOver()
  private announcedDrop = false;
  private lostAt: number | null = null; // timestamp when the current outage began
  private outage: ReturnType<typeof setTimeout> | undefined; // timer for emitting "Disconnected."
  private hiddenAt: number | null = null; // timestamp when document became hidden
  private back: { hidden: number; shown: number } | null = null; // most recent hide/show transition
  // State for holding greeting events briefly after a reconnect until `resumed` arrives or times out.
  private since: number | null = null;
  private held: { events: WorldEvent[]; timer: ReturnType<typeof setTimeout> } | null = null;
  private resumed = false;

  constructor(options: WorldSocketOptions) {
    this.options = options;
  }

  start(): void {
    if (this.wanted) return;
    this.wanted = true;
    this.runs++;
    this.replaced = false;
    this.retryDelay = FIRST_RETRY;
    this.announcedDrop = false;
    this.hiddenAt = null;
    this.back = null;
    window.addEventListener("online", this.reconnectNow);
    window.addEventListener("pagehide", this.onPageHide);
    window.addEventListener("pageshow", this.onPageShow);
    document.addEventListener("visibilitychange", this.onVisible);
    this.connect();
  }

  stop(): void {
    this.wanted = false;
    this.runs++;
    window.removeEventListener("online", this.reconnectNow);
    window.removeEventListener("pagehide", this.onPageHide);
    window.removeEventListener("pageshow", this.onPageShow);
    document.removeEventListener("visibilitychange", this.onVisible);
    clearTimeout(this.retryTimer);
    this.retryTimer = undefined;
    this.found();
    clearTimeout(this.held?.timer);
    this.held = null;
    this.leave();
  }

  /** Reclaims the player's connection from another tab ("Use here"), sending `&takeover=1`. */
  takeOver(): void {
    if (this.wanted) return;
    this.taking = true;
    this.start();
  }

  /** Marks the outage start time and schedules the one-time "Disconnected." transcript notice. */
  private lost(at: number): void {
    if (this.lostAt !== null) return;
    this.lostAt = at;
    const left = (this.options.disconnectedAfter ?? DISCONNECTED_AFTER) - (Date.now() - at);
    if (left > 0) this.outage = setTimeout(this.sayDisconnected, left);
    else this.sayDisconnected();
  }

  private readonly sayDisconnected = (): void => {
    this.outage = undefined;
    if (!this.wanted || this.announcedDrop) return;
    this.announcedDrop = true;
    this.options.onEvent({ type: "system", text: "Disconnected." });
  };

  /** Clears outage tracking once reconnected or stopped. */
  private found(): void {
    clearTimeout(this.outage);
    this.outage = undefined;
    this.lostAt = null;
  }

  /** Flushes held greeting events once we know the socket started a fresh connection rather than resuming. */
  private readonly release = (): void => {
    const held = this.held;
    if (!held) return;
    this.held = null;
    clearTimeout(held.timer);
    for (const event of held.events) this.options.onEvent(event);
  };

  /** Delivers an inbound event, buffering or dropping greeting events during grace resumption. */
  private deliver(event: WorldEvent): void {
    if (event.type === "resumed") {
      // Grace resumed: drop buffered greetings and attach client-measured away duration.
      clearTimeout(this.held?.timer);
      this.held = null;
      this.resumed = true;
      const since = this.since;
      this.since = null;
      this.options.onEvent(since === null ? event : { ...event, away: Math.max(0, Date.now() - since) });
      return;
    }
    if (greets(event) && this.resumed) return; // Suppress greetings sent after `resumed`.
    if (greets(event) && this.held) {
      this.held.events.push(event);
      return;
    }
    this.release();
    this.options.onEvent(event);
  }

  /** Closes the active socket with `CLOSE_LEAVING`, detaching it first so `onclose` is ignored. */
  private leave(): void {
    const ws = this.socket;
    this.socket = null;
    ws?.close(CLOSE_LEAVING, "leaving");
  }

  get connected(): boolean {
    return this.socket !== null && this.socket.readyState === WebSocket.OPEN;
  }

  /** Sends a command line, or triggers an immediate reconnect and returns false if not open. */
  send(line: string): boolean {
    if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
      this.reconnectNow();
      return false;
    }
    const message: CommandMessage = { type: "command", line };
    this.socket.send(JSON.stringify(message));
    return true;
  }

  readonly reconnectNow = (): void => {
    if (this.wanted && !this.socket) {
      this.retryDelay = FIRST_RETRY;
      this.connect();
    }
  };

  /**
   * Tracks tab hide/show transitions. On return, detects sockets already closed in the background
   * (e.g. suspended by iOS), attributes the outage to `hiddenAt`, and reconnects immediately.
   */
  private readonly onVisible = (): void => {
    const now = Date.now();
    if (document.hidden) {
      this.hiddenAt ??= now;
      this.back = null;
      return;
    }
    const hidden = this.hiddenAt;
    this.hiddenAt = null;
    if (hidden !== null) this.back = { hidden, shown: now };
    const state = this.socket?.readyState;
    if (state === WebSocket.CLOSING || state === WebSocket.CLOSED) {
      this.socket = null;
      this.release();
      this.lost(hidden ?? now);
    }
    this.reconnectNow();
  };

  /** Sends `CLOSE_LEAVING` on unload or bfcache entry while keeping `wanted` true for bfcache restore. */
  private readonly onPageHide = (): void => {
    clearTimeout(this.retryTimer);
    this.retryTimer = undefined;
    this.leave();
  };

  private readonly onPageShow = (event: PageTransitionEvent): void => {
    if (event.persisted) this.onVisible();
  };

  private clearRetry(): void {
    clearTimeout(this.retryTimer);
    this.retryTimer = undefined;
  }

  /** Emits the current connection status derived solely from live socket and retry state. */
  private report(): void {
    const state = this.socket?.readyState;
    if (state === WebSocket.OPEN) this.options.onStatus({ state: "connected", text: "Connected" });
    else if (state === WebSocket.CONNECTING) this.options.onStatus({ state: "connecting", text: "Connecting…" });
    else if (this.replaced) this.options.onStatus({ state: "disconnected", text: ELSEWHERE_STATUS });
    else if (this.retryTimer !== undefined) {
      const retryIn = this.retryIn;
      this.options.onStatus({ state: "disconnected", text: `Disconnected. Trying again in ${retryIn}s…`, retryIn });
    } else this.options.onStatus({ state: "disconnected", text: "Disconnected" });
  }

  private connect(): void {
    this.clearRetry();
    if (!this.wanted || this.socket) return;
    const url = this.options.url ?? socketUrl();
    // Send `?page=` on every socket; `&fresh=1` (first connect) and `&takeover=1` claim ownership.
    const page = `page=${encodeURIComponent(this.options.page ?? PAGE)}`;
    const takes = !this.opened ? "&fresh=1" : this.taking ? "&takeover=1" : "";
    const ws = new WebSocket(`${url}${url.includes("?") ? "&" : "?"}${page}${takes}`);
    this.socket = ws;
    this.attempt += 1;
    this.report();
    let said: string | null = null; // Last system event text, used as close reason if the gateway closes next.
    ws.onopen = () => {
      if (this.socket !== ws) return;
      this.clearRetry();
      this.retryDelay = FIRST_RETRY;
      this.announcedDrop = false;
      this.opened = true;
      this.taking = false;
      // Hold greetings briefly after a drop until we know whether the server resumes the grace period.
      this.since = this.lostAt;
      this.resumed = false;
      this.release();
      if (this.since !== null) this.held = { events: [], timer: setTimeout(this.release, GREETING_WAIT) };
      this.found();
      this.report();
    };
    ws.onmessage = (message: MessageEvent) => {
      if (this.socket !== ws) return;
      const event = parseEvent(message.data);
      said = event?.type === "system" ? event.text : null;
      if (event) this.deliver(event);
    };
    ws.onclose = (event: CloseEvent) => {
      if (this.socket !== ws) return; // Already closed intentionally or replaced.
      this.socket = null;
      this.release();
      const why = (typeof event?.reason === "string" && event.reason.trim()) || said;
      if (event?.code === CLOSE_LOGGED_OUT) {
        this.stop();
        if (this.options.onLeft) void this.leftOrOut(why ?? undefined);
        else this.options.onLoggedOut(why ?? undefined);
      } else if (event?.code === CLOSE_BOOTED) {
        this.stop();
        if (why && why !== said) this.options.onEvent({ type: "system", text: why });
        if (!why) this.options.onEvent({ type: "system", text: BOOTED });
        this.report();
        this.options.onKicked?.(why ?? BOOTED);
      } else if (event?.code === CLOSE_REPLACED) {
        this.stop();
        this.replaced = true;
        if (why && why !== said) this.options.onEvent({ type: "system", text: why });
        if (!why) this.options.onEvent({ type: "system", text: ELSEWHERE });
        this.report();
        this.options.onReplaced?.(why ?? ELSEWHERE);
      } else void this.dropped();
    };
  }

  /**
   * Distinguishes `@quit` (session still valid -> `onLeft`) from logout/disable (401 -> `onLoggedOut`)
   * after `CLOSE_LOGGED_OUT`. Treats network failures as `onLeft` so the reconnect screen can retry.
   */
  private async leftOrOut(why: string | undefined): Promise<void> {
    const run = this.runs;
    let session: boolean;
    try {
      await api.me();
      session = true;
    } catch (error) {
      session = unreachable(error);
    }
    if (run !== this.runs) return;
    if (session) this.options.onLeft?.(why);
    else this.options.onLoggedOut(why);
  }

  private async dropped(): Promise<void> {
    if (!this.wanted) return;
    // Attribute closes immediately after returning to the foreground to when the tab was hidden.
    const back = this.back;
    this.lost(back !== null && Date.now() - back.shown < LATE_CLOSE ? back.hidden : Date.now());
    this.report();
    const attempt = this.attempt;
    let loggedOut = false;
    try {
      await api.me();
    } catch (e) {
      loggedOut = e instanceof ApiError && e.status === 401; // Keep retrying on network/5xx errors.
    }
    if (!this.wanted) return;
    if (loggedOut) {
      this.stop();
      this.options.onLoggedOut();
      return;
    }
    // Abort scheduling if another socket already opened or started while `/api/me` was in flight.
    if (this.socket || attempt !== this.attempt) return;
    this.clearRetry();
    this.retryIn = Math.round(this.retryDelay / 1000);
    this.retryTimer = setTimeout(() => this.connect(), this.retryDelay);
    this.retryDelay = Math.min(this.retryDelay * 2, LAST_RETRY);
    this.report();
  }
}

function socketUrl(): string {
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  return `${scheme}//${location.host}/ws`;
}

