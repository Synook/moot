// Vitest setup: cleans up DOM and client state after each test, enables React
// StrictMode, and stubs range/layout APIs that CodeMirror expects in jsdom.

import { cleanup, configure } from "@testing-library/react";
import { afterEach } from "vitest";
import { forgetNames } from "../names";

// Enable React StrictMode so double-invoked effects catch missing cleanups.
configure({ reactStrictMode: true });

afterEach(() => {
  cleanup();
  localStorage.clear();
  forgetNames();
  history.replaceState(null, "", "/"); // Clear any `#N` object hash from the previous test.
});

// jsdom does not perform layout or implement Range measurement APIs that CodeMirror uses.
const nothing = () => new DOMRect(0, 0, 0, 0);
const noRects = () =>
  ({ length: 0, item: () => null, [Symbol.iterator]: [][Symbol.iterator] }) as unknown as DOMRectList;
if (!Range.prototype.getBoundingClientRect) Range.prototype.getBoundingClientRect = nothing;
if (!Range.prototype.getClientRects) Range.prototype.getClientRects = noRects;
if (!document.elementFromPoint) document.elementFromPoint = () => null;
