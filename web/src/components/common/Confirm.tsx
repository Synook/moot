// In-page confirmation dialog replacing window.confirm() so screen readers and
// automated clients can interact with it. Focus starts on Cancel, wraps within
// the dialog on Tab, closes on Escape or backdrop click, and returns to the
// previously focused element when dismissed.

import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import styles from "../auth/DeleteAccount.module.css";

/** Dialog copy and confirm button label. */
export interface ConfirmRequest {
  title: string;
  text: string;
  action: string;
}

interface Asking {
  request: ConfirmRequest;
  answer: (yes: boolean) => void;
}

/**
 * Return an async `ask(request)` helper and the dialog element to render.
 * A concurrent call or unmount resolves the pending prompt as false.
 */
export function useConfirm(): [ask: (request: ConfirmRequest) => Promise<boolean>, dialog: ReactNode] {
  const [asking, setAsking] = useState<Asking | null>(null);
  const open = useRef<Asking | null>(null);

  const ask = useCallback(
    (request: ConfirmRequest) =>
      new Promise<boolean>((resolve) => {
        open.current?.answer(false);
        const back = document.activeElement instanceof HTMLElement ? document.activeElement : null;
        const asked: Asking = {
          request,
          answer: (yes) => {
            if (open.current !== asked) return;
            open.current = null;
            setAsking(null);
            resolve(yes);
            if (back?.isConnected) back.focus();
          },
        };
        open.current = asked;
        setAsking(asked);
      }),
    [],
  );

  useEffect(() => () => open.current?.answer(false), []);

  return [ask, asking && <ConfirmDialog key={asking.request.title} {...asking} />];
}

function ConfirmDialog({ request, answer }: Asking) {
  const id = useId();
  const box = useRef<HTMLDivElement>(null);

  function onKeyDown(e: KeyboardEvent) {
    if (e.key === "Escape") {
      e.stopPropagation(); // keep Escape from closing an underlying pane or menu
      answer(false);
    } else if (e.key === "Tab") {
      // Trap Tab focus within the dialog's buttons.
      const buttons = [...(box.current?.querySelectorAll("button") ?? [])];
      const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
      const next = at < 0 ? 0 : (at + (e.shiftKey ? -1 : 1) + buttons.length) % buttons.length;
      e.preventDefault();
      buttons[next]?.focus();
    }
  }

  return (
    <div className={styles.backdrop} onPointerDown={(e) => e.target === e.currentTarget && answer(false)}>
      <div
        ref={box}
        className={styles.dialog}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        aria-describedby={`${id}-text`}
        onKeyDown={onKeyDown}
      >
        <h2 id={`${id}-title`} className={styles.title}>
          {request.title}
        </h2>
        <p id={`${id}-text`}>{request.text}</p>
        <span className={styles.buttons}>
          <button type="button" className="button danger strong" onClick={() => answer(true)}>
            {request.action}
          </button>
          <button type="button" className="button" autoFocus onClick={() => answer(false)}>
            Cancel
          </button>
        </span>
      </div>
    </div>
  );
}
