// Automatic exponential-backoff retry hook and timeout wrapper for unreachable-server
// recovery during session check and reconnect flows.

import { useCallback, useLayoutEffect, useRef, useState } from "react";
import { NetworkError, unreachable } from "../../moot";

/** Delay before the first automatic retry, in milliseconds. */
export const FIRST_CHECK_RETRY = 2000;
/** Maximum delay between retries under exponential backoff, in milliseconds. */
export const LAST_CHECK_RETRY = 30_000;
/**
 * Per-attempt timeout in milliseconds. Exceeds the server's 10s world_timeout
 * (moot/gateway/app.py) so a busy server can return 503 before the client aborts.
 */
export const TRY_TIMEOUT = 15_000;
/**
 * Minimum duration a failed attempt stays visibly busy, in milliseconds. Kept
 * shorter than FIRST_CHECK_RETRY so failure feedback appears before the next retry.
 */
export const SHORTEST_TRY = 1000;

export interface RetryOptions<T> {
  /** Execute one request; the signal aborts if TRY_TIMEOUT elapses. */
  ask: (signal: AbortSignal) => Promise<T>;
  /** Called on success, stopping further retries. */
  onAnswer: (value: T) => void;
  /** Called on a server response error (such as 401 or 500), stopping retries. */
  onRefused: (error: unknown) => void;
  /**
   * Initial mode on mount:
   * - "now": attempt immediately without holding failures for SHORTEST_TRY.
   * - "waiting": begin in retrying state and schedule the first retry timer.
   * - "idle": stay inactive until now() is called.
   */
  start: "now" | "waiting" | "idle";
}

export interface Retry {
  /** True after an unreachable failure while automatic retries are active. */
  retrying: boolean;
  /** True while an attempt is in flight or within its SHORTEST_TRY window. */
  busy: boolean;
  /** Attempt immediately and reset backoff. No-op while busy. */
  now: () => void;
  /** Cancel scheduled retries and ignore any in-flight attempt until now(). */
  stop: () => void;
  /** Call stop() only if no attempt is busy; returns whether it stopped. */
  stopUnlessBusy: () => boolean;
}

/**
 * Run a single request with a TRY_TIMEOUT deadline. On timeout, abort the
 * signal and reject with NetworkError regardless of how ask handles abort.
 */
export function withTimeLimit<T>(ask: (signal: AbortSignal) => Promise<T>): Promise<T> {
  const controller = new AbortController();
  return new Promise<T>((resolve, reject) => {
    const limit = setTimeout(() => {
      controller.abort();
      reject(new NetworkError());
    }, TRY_TIMEOUT);
    ask(controller.signal).then(
      (value) => {
        clearTimeout(limit);
        resolve(value);
      },
      (error: unknown) => {
        clearTimeout(limit);
        reject(error);
      },
    );
  });
}

interface ActiveAttempt<T> {
  promise: Promise<T>;
  hold: boolean;
}

export function useRetry<T>({ ask, onAnswer, onRefused, start }: RetryOptions<T>): Retry {
  const [retrying, setRetrying] = useState(start === "waiting");
  const [busy, setBusy] = useState(false);
  const pending = useRef<Promise<T> | null>(null); // shared across StrictMode effect remounts and stop/restart races
  const active = useRef<ActiveAttempt<T> | null>(null); // survives StrictMode remounts if now() ran right after commit
  const backoff = useRef<number | null>(null); // pending retry delay to restore on StrictMode remount
  const initialized = useRef(false);
  const lastStart = useRef(start);
  const control = useRef<Pick<Retry, "now" | "stop" | "stopUnlessBusy">>({
    now: () => {},
    stop: () => {},
    stopUnlessBusy: () => false,
  });
  const handlers = useRef({ ask, onAnswer, onRefused });
  // Wire handlers and control synchronously on commit so clicks immediately after mount never hit no-ops.
  useLayoutEffect(() => {
    handlers.current = { ask, onAnswer, onRefused };
  });

  useLayoutEffect(() => {
    if (lastStart.current !== start) {
      lastStart.current = start;
      initialized.current = false;
      active.current = null;
      backoff.current = null;
    }

    let gone = false;
    let trying = false; // active retry cycle until answer, refusal, or stop
    let asking = false; // mirrors busy state
    let run = 0; // incremented on stop() to ignore stale settlements
    let wait = FIRST_CHECK_RETRY;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let shortest: ReturnType<typeof setTimeout> | undefined; // enforces SHORTEST_TRY minimum display
    let held: (() => void) | null = null; // deferred failure callback waiting for shortest

    /**
     * Start one attempt, reusing an existing in-flight request across StrictMode
     * double-effects or stop/restart races. Holds early failures for SHORTEST_TRY
     * unless hold is false.
     */
    function attempt(hold = true, resume?: ActiveAttempt<T>) {
      timer = undefined;
      backoff.current = null;
      asking = true;
      setBusy(true);
      clearTimeout(shortest);
      shortest = hold ? setTimeout(grown, SHORTEST_TRY) : undefined;
      let asked: Promise<T>;
      if (resume) {
        asked = resume.promise;
      } else {
        let existing = pending.current;
        if (existing === null) {
          const mine = withTimeLimit(handlers.current.ask);
          const settled = () => {
            if (pending.current === mine) pending.current = null;
          };
          mine.then(settled, settled);
          pending.current = existing = mine;
        }
        asked = existing;
        active.current = { promise: asked, hold };
      }
      const thisRun = run;
      const current = () => !gone && thisRun === run;
      asked.then(
        (value) => {
          if (!current()) return;
          clearTimeout(shortest);
          shortest = undefined;
          active.current = null;
          trying = asking = false;
          setBusy(false);
          setRetrying(false);
          handlers.current.onAnswer(value);
        },
        (error: unknown) => {
          if (!current()) return;
          if (!unreachable(error)) {
            trying = false;
            end(() => {
              setRetrying(false);
              handlers.current.onRefused(error);
            });
            return;
          }
          // Measure backoff from the failure time even if the busy indicator stays up.
          later();
          end(() => setRetrying(true));
        },
      );
    }

    /** Finish the current attempt now, or once SHORTEST_TRY has elapsed. */
    function end(show: () => void) {
      held = () => {
        active.current = null;
        asking = false;
        setBusy(false);
        show();
      };
      if (shortest === undefined) grown();
    }

    /** Flush any deferred failure callback once SHORTEST_TRY elapses. */
    function grown() {
      shortest = undefined;
      const ending = held;
      held = null;
      ending?.();
    }

    /** Schedule the next retry and double the backoff up to LAST_CHECK_RETRY. */
    function later() {
      backoff.current = wait;
      timer = setTimeout(attempt, wait);
      wait = Math.min(wait * 2, LAST_CHECK_RETRY);
    }

    /** Run an immediate attempt and reset backoff; no-op while an attempt is busy. */
    function now(hold = true) {
      if (asking) return;
      trying = true;
      clearTimeout(timer);
      backoff.current = null;
      wait = FIRST_CHECK_RETRY;
      attempt(hold);
    }

    /** Retry immediately when network connectivity or tab visibility returns. */
    const nudged = () => {
      if (trying) now();
    };
    const shown = () => {
      if (document.visibilityState === "visible") nudged();
    };

    function stop() {
      run++;
      active.current = null;
      backoff.current = null;
      trying = asking = false;
      clearTimeout(timer);
      clearTimeout(shortest);
      timer = shortest = undefined;
      held = null;
      setBusy(false);
      setRetrying(false);
    }

    function stopUnlessBusy() {
      if (asking) return false;
      stop();
      return true;
    }

    control.current = { now: () => now(), stop, stopUnlessBusy };
    window.addEventListener("online", nudged);
    document.addEventListener("visibilitychange", shown);
    if (active.current !== null) {
      // Resume an attempt started before a StrictMode simulated unmount/remount.
      trying = true;
      attempt(active.current.hold, active.current);
    } else if (backoff.current !== null) {
      // Restore a scheduled retry timer cleared by a StrictMode simulated unmount/remount.
      trying = true;
      wait = backoff.current;
      later();
    } else if (!initialized.current) {
      initialized.current = true;
      // Initial "now" check renders no busy state, so show failures immediately.
      if (start === "now") now(false);
      else if (start === "waiting") {
        // retrying is already initialized to true for "waiting".
        trying = true;
        later();
      }
    }
    return () => {
      gone = true;
      clearTimeout(timer);
      clearTimeout(shortest);
      window.removeEventListener("online", nudged);
      document.removeEventListener("visibilitychange", shown);
    };
  }, [start]);

  const now = useCallback(() => control.current.now(), []);
  const stop = useCallback(() => control.current.stop(), []);
  const stopUnlessBusy = useCallback(() => control.current.stopUnlessBusy(), []);
  return { retrying, busy, now, stop, stopUnlessBusy };
}
