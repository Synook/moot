// Guide page fetching and guide-tab lifecycle helpers.

import { ApiError, NetworkError } from "./client";

/** Base URL path where the server serves HTML guide pages. */
export const GUIDE_PATH = "/guide/";

/**
 * Named browser tab reused for all guide and terms links opened from the client.
 * `guide.js` hides its "Open Moot" link when `window.opener` is present so the user does
 * not open a second world tab and steal their active WebSocket session. Links pass
 * `rel="opener"` explicitly so browsers do not strip `window.opener`.
 */
export const GUIDE_TAB = "moot-guides";

/** Link attributes for opening guides or terms in the shared guide tab (`GUIDE_TAB`). */
export const IN_GUIDE_TAB = { target: GUIDE_TAB, rel: "opener" } as const;

/**
 * Clears `window.name` if this world tab inherited `GUIDE_TAB` (for instance after navigating
 * back to `/` from a guide tab), preventing guide links from replacing the live world window.
 */
export function forgetGuideTab(): void {
  if (window.name === GUIDE_TAB) window.name = "";
}

/** Callback that opens a guide URL (e.g. `/guide/reference/builtins#name_of`) in the Guide pane. */
export type OpenGuide = (address: string) => void;

/**
 * Result of fetching a guide page: raw HTML to parse (never inject directly), or `{ found: false }`
 * with `guides: false` when the server does not serve guides at all (plain static 404 vs HTML 404).
 */
export type GuideAnswer = { found: true; html: string } | { found: false; guides: boolean };

export async function fetchGuide(path: string): Promise<GuideAnswer> {
  const response = await fetchFromGuides(path, "text/html");
  const html = await response.text();
  const isHtml = (response.headers.get("Content-Type") ?? "").includes("text/html");
  if (response.ok && isHtml) return { found: true, html };
  if (response.status === 404 || response.ok) return { found: false, guides: response.status === 404 && isHtml };
  throw new ApiError(response.status, `That did not work. The server answered ${response.status}.`, undefined);
}

/** Result of fetching `GET /guide/index.json` (unvalidated JSON for `guideIndexOf`, or missing). */
export type GuideIndexAnswer = { found: true; index: unknown } | { found: false };

export async function fetchGuideIndex(): Promise<GuideIndexAnswer> {
  const response = await fetchFromGuides(`${GUIDE_PATH}index.json`, "application/json");
  const isJson = (response.headers.get("Content-Type") ?? "").includes("json");
  if (response.ok && isJson) return { found: true, index: await response.json() };
  if (response.status === 404 || response.ok) return { found: false };
  throw new ApiError(response.status, `That did not work. The server answered ${response.status}.`, undefined);
}

async function fetchFromGuides(path: string, accept: string): Promise<Response> {
  try {
    return await fetch(path, { credentials: "same-origin", headers: { Accept: accept } });
  } catch {
    throw new NetworkError();
  }
}

