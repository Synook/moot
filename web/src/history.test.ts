import { describe, expect, it } from "vitest";
import {
  backIsPanes,
  entryAtLoad,
  hashObject,
  onPop,
  paneEntry,
  pushEntry,
  replaceEntry,
  TRAIL_LIMIT,
  type Popped,
} from "./history";

/** Navigates browser history by `delta` and resolves on `popstate`. */
function go(delta: number): Promise<void> {
  return new Promise((done) => {
    window.addEventListener("popstate", () => done(), { once: true });
    history.go(delta);
  });
}

describe("the objects pane's history", () => {
  it("pushes an entry for each object chosen, its #N in the address, keeping the path and the query", () => {
    history.replaceState(null, "", "/?invite=garden-gate");
    const before = history.length;
    pushEntry(7, []);
    pushEntry(12, [7]);
    expect(history.length).toBe(before + 2);
    expect(location.pathname + location.search + location.hash).toBe("/?invite=garden-gate#12");
    expect(history.state).toEqual({ object: 12, trail: [7] });
    expect(paneEntry()).toEqual({ object: 12, trail: [7] });
  });

  it("replaces this entry, keeping the objects before it when it is the pane's", () => {
    history.replaceState(null, "", "/?signup=oidc");
    const before = history.length;
    replaceEntry(6, [3]);
    expect([history.length, location.search, location.hash]).toEqual([before, "?signup=oidc", "#6"]);
    expect(history.state).toEqual({ object: 6, trail: [3] }); // Base page entry had no prior trail.
    replaceEntry(9, [1, 2]);
    expect(history.state).toEqual({ object: 9, trail: [3] }); // Preserves existing pane entry's trail.
  });

  it("remembers at most as many objects before an entry as the pane's Back does", () => {
    const many = Array.from({ length: TRAIL_LIMIT + 5 }, (_, i) => i);
    pushEntry(99, many);
    expect(paneEntry()?.trail).toEqual(many.slice(-TRAIL_LIMIT));
  });

  it("knows the pane's entries, and a #N, from anything else", () => {
    expect(paneEntry(null)).toBeNull();
    expect(paneEntry({ object: "7" })).toBeNull();
    expect(paneEntry({ object: -1, trail: [] })).toBeNull();
    expect(paneEntry({ object: 7, trail: [1, "2", 3.5, 4] })).toEqual({ object: 7, trail: [1, 4] });
    expect(paneEntry({ object: 7 })).toEqual({ object: 7, trail: [] });
    expect([hashObject("#12"), hashObject("#"), hashObject("#12x"), hashObject("#-1"), hashObject("")]).toEqual([
      12,
      null,
      null,
      null,
      null,
    ]);
  });

  it("starts with the entry the page was opened at, the object its #N names, or nothing of its own", () => {
    history.replaceState(null, "", "/");
    expect(entryAtLoad()).toBeNull();
    history.replaceState(null, "", "/?linked=1#14");
    expect(entryAtLoad()).toEqual({ object: 14, trail: [] }); // Direct link or manually entered hash.
    history.replaceState({ object: 14, trail: [6, 9] }, "", "/#14");
    expect(entryAtLoad()).toEqual({ object: 14, trail: [6, 9] }); // Reloaded entry preserves its trail.
    history.replaceState({ object: 14, trail: [6] }, "", "/#15");
    expect(entryAtLoad()).toEqual({ object: 15, trail: [] }); // Hash mismatch resets the trail.
  });

  it("says whether the entry before is the pane's, as the pane's Back would go to it", () => {
    history.replaceState(null, "", "/");
    expect(backIsPanes([])).toBe(false);
    replaceEntry(6, []);
    expect(backIsPanes([])).toBe(false); // Initial entry has no prior pane entry.
    pushEntry(7, [6]);
    expect(backIsPanes([6])).toBe(true);
    expect(backIsPanes([5, 6])).toBe(false); // Pane trail diverges from browser history.
  });

  it("hears the browser's Back and Forward: the pane's entries, a #N typed, and the page's own", async () => {
    history.replaceState(null, "", "/?error=signup-closed");
    pushEntry(6, []);
    pushEntry(7, [6]);
    const heard: Popped[] = [];
    const stop = onPop((popped) => heard.push(popped));
    await go(-1);
    expect(heard.pop()).toEqual({ kind: "entry", entry: { object: 6, trail: [] } });
    expect(location.search + location.hash).toBe("?error=signup-closed#6");
    await go(1);
    expect(heard.pop()).toEqual({ kind: "entry", entry: { object: 7, trail: [6] } });
    await go(-2);
    expect(heard.pop()).toEqual({ kind: "page" });
    expect(location.search + location.hash).toBe("?error=signup-closed");
    history.pushState(null, "", "#21"); // Manual `#N` hash navigation has no history state.
    history.pushState(null, "", "#22");
    await go(-1);
    expect(heard.pop()).toEqual({ kind: "hash", object: 21 });
    stop();
    await go(1);
    expect(heard).toEqual([]); // Unsubscribed listener receives no events.
  });
});
