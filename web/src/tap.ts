// Clears sticky focus rings on chip buttons after touch or pen taps while
// preserving focus for mouse clicks and keyboard activation. Hover styles are
// scoped to `@media (hover: hover)` in CSS.

import type { MouseEvent } from "react";

/** Last pointer type seen on the page ("mouse", "touch", or "pen"). */
let lastPointer = "";
if (typeof document !== "undefined") {
  document.addEventListener("pointerdown", (e) => (lastPointer = e.pointerType), { capture: true, passive: true });
}

/**
 * Returns whether a click originated from a touch or pen tap rather than a
 * mouse or keyboard activation (`detail === 0`).
 */
export function wasTap(e: MouseEvent): boolean {
  if (e.detail === 0) return false;
  const said = (e.nativeEvent as Partial<PointerEvent>).pointerType;
  const kind = typeof said === "string" && said !== "" ? said : lastPointer;
  return kind === "touch" || kind === "pen";
}

/** Blurs the clicked element if the click came from a touch or pen tap. */
export function blurAfterTap(e: MouseEvent<HTMLElement>): void {
  if (wasTap(e)) e.currentTarget.blur();
}
