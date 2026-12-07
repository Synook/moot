// Overflow action menu behind a "more" icon button. Closes on outside pointer
// down or Escape, returning focus to the trigger button on Escape.

import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { IconButton } from "./icons";

interface Props {
  /** Accessible label for the trigger button (for example, "More actions"). */
  label: string;
  /** Tooltip describing the actions inside the menu. */
  title: string;
  /** Accessible label for the menu group container. */
  group: string;
  /** Add a standard button border when placed in a header beside bordered buttons. */
  bordered?: boolean;
  children: (close: () => void) => ReactNode;
}

export function MoreMenu({ label, title, group, bordered = false, children }: Props) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  const button = useRef<HTMLButtonElement>(null);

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
    e.stopPropagation(); // prevent Escape from bubbling to the console
    setOpen(false);
    button.current?.focus();
  }

  return (
    <span className="more-menu" ref={box} onKeyDown={onKeyDown}>
      <IconButton
        ref={button}
        icon="more"
        label={label}
        title={title}
        bordered={bordered}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((o) => !o)}
      />
      {open && (
        <div id={id} className="menu" role="group" aria-label={group}>
          {children(() => setOpen(false))}
        </div>
      )}
    </span>
  );
}
