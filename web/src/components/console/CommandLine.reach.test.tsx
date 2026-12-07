// Tests Tab completion for things in reach: container labels, leading-article stripping,
// sorting the current player last, and omitting unnecessary leading articles in completed text.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../../App";
import { matchThings, selfLastOf, thingSpan, whereLabel } from "../../commands";
import { ALICE, PLAYER, THING, type MockServer } from "../../mock/server";
import type { ThingInReach } from "../../moot";
import { commandsAsked, make, mockServer, startIn } from "../../test/helpers";
import { thingNote } from "./CommandLine";

const thing = (id: number, name: string, where: ThingInReach["where"], extra: Partial<ThingInReach> = {}) =>
  ({ id, name, aliases: [], where, ...extra }) as ThingInReach;

// Fixture room: Bram, Ann, an oak desk containing a drawer and note, a red rubber ball, and a held key.
const bram = thing(23, "bram", "player");
const ann = thing(22, "ann", "player");
const key = thing(33, "a small silver key", "held");
const ball = thing(48, "a red rubber ball", "here");
const desk = thing(28, "an oak desk", "here", { aliases: ["desk"] });
const study = thing(25, "The Study", "here");
const door = thing(36, "an oak door", "exit", { aliases: ["west", "w"] });
const drawer = thing(29, "a drawer", "inside", { in: 28 });
const note = thing(30, "a folded note", "inside", { in: 29 });
const study8 = [bram, key, study, desk, ann, ball, door, drawer, note];
const texts = (found: ReturnType<typeof matchThings>) => found.map((m) => m.text);
const names = (found: ReturnType<typeof matchThings>) => found.map((m) => m.name);

describe("Tab's list, by the parser's rules", () => {
  it("labels a thing inside another with the thing it is in, not with itself", () => {
    expect(whereLabel(drawer, bram.id, study8)).toBe("in an oak desk");
    expect(whereLabel(note, bram.id, study8)).toBe("in a drawer");
    expect(whereLabel(desk, bram.id, study8)).toBe("here");
    expect(whereLabel(bram, bram.id, study8)).toBe("you");
    expect(whereLabel(ann, bram.id, study8)).toBe("player");
    expect(whereLabel(note, bram.id, [note])).toBe("inside"); // Fallback when container is absent from list.
  });

  it("reads past a first article, of what is typed and of each name", () => {
    // "an" matches "ann" rather than items starting with the article "an ".
    expect(names(matchThings(study8, "an"))).toEqual(["ann"]);
    // "a" matches names starting with "a" after stripping leading articles, not every "a ..." item.
    expect(names(matchThings(study8, "a"))).toEqual(["ann"]);
    expect(names(matchThings(study8, "the"))).toEqual([]);
    // Article plus prefix matches after stripping leading articles, prefix matches before substrings.
    expect(names(matchThings(study8, "an o"))).toEqual(["an oak desk", "an oak door", "a folded note"]);
    expect(names(matchThings(study8, "a s"))).toEqual(["a small silver key", "The Study", "an oak desk", "west"]);
    expect(names(matchThings(study8, "the st"))).toEqual(["The Study", "west"]);
    // Substring matches ignore leading articles.
    expect(names(matchThings(study8, "ubb"))).toEqual(["a red rubber ball"]);
    expect(names(matchThings(study8, "n"))).toEqual(["ann", "a folded note"]);
  });

  it("puts in the line a name without its article where the rest still names the thing, and where it is", () => {
    expect(texts(matchThings(study8, "red"))).toEqual(["red rubber ball"]);
    expect(texts(matchThings(study8, "sil"))).toEqual(["small silver key"]);
    expect(texts(matchThings(study8, "draw"))).toEqual(["drawer in oak desk"]);
    expect(texts(matchThings(study8, "fold"))).toEqual(["folded note in drawer in oak desk"]);
    expect(texts(matchThings(study8, "desk"))).toEqual(["desk"]); // Matched alias.
    // Keep the article on "a ball" so it stays distinct from "a ball of string".
    const string = thing(49, "a ball of string", "held");
    const both = [...study8, thing(50, "a ball", "here"), string];
    expect(texts(matchThings(both, "ball"))).toEqual(["a ball", "ball of string", "red rubber ball"]);
    // Identical names cannot be disambiguated by article anyway, so strip it.
    const twins = [thing(51, "a key", "here"), thing(52, "a key", "held")];
    expect(texts(matchThings(twins, "ke"))).toEqual(["key", "key"]);
  });

  it("offers the player themself last", () => {
    // Current player moves behind all other matches, including substring matches.
    const offered = thingSpan(study8, "give b", 6)!;
    expect(names(offered.matches)).toEqual(["bram", "a red rubber ball"]); // Server order.
    expect(names(selfLastOf(offered.matches, bram.id))).toEqual(["a red rubber ball", "bram"]);
    expect(names(selfLastOf(offered.matches, ann.id))).toEqual(["bram", "a red rubber ball"]);
  });

  it("says a thing's name beside an alias, and its number where two read the same", () => {
    const [byAlias] = matchThings(study8, "des");
    expect(thingNote(byAlias, [byAlias])).toBe("an oak desk");
    const twins = matchThings([thing(51, "a key", "here"), thing(52, "a key", "held")], "ke");
    expect(twins.map((m) => thingNote(m, twins))).toEqual(["#51", "#52"]);
    const [one] = matchThings(study8, "red");
    expect(thingNote(one, [one])).toBe("");
  });
});

/** Render the app as Alice after applying `change` to the mock server and wait for command data. */
async function console(change: (server: MockServer) => void) {
  startIn("play");
  const server = mockServer({ loggedIn: "alice", roomEvents: true });
  change(server);
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  await commandsAsked(server);
  const input = screen.getByRole("textbox", { name: "Command" }) as HTMLInputElement;
  return { server, input };
}

const popup = () => screen.queryByRole("listbox", { name: "Things in reach" });
const rows = () =>
  within(popup()!)
    .getAllByRole("option")
    .map((o) => Array.from(o.children).map((c) => c.textContent));

describe("CommandLine, Tab's list of things in reach", () => {
  it("labels what is in a desk and a drawer with where each is, and Tab puts it in the line as the parser names it", async () => {
    let made = { desk: 0, drawer: 0, note: 0 };
    const { input, server } = await console((s) => {
      const desk = make(s, { parent: THING, name: "an oak desk", where: "here" }).id;
      const drawer = make(s, { parent: THING, name: "a drawer", where: "here" }).id;
      const note = make(s, { parent: THING, name: "a folded note", where: "here" }).id;
      s.obj(drawer).location = desk;
      s.obj(note).location = drawer;
      for (const id of [desk, drawer]) {
        s.obj(id).props.shows_contents = { value: true, owner: ALICE, perms: "rc", defines: true };
      }
      made = { desk, drawer, note };
    });
    await userEvent.type(input, "look dr");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("look drawer in oak desk");
    await userEvent.clear(input);
    await userEvent.type(input, "read ");
    await userEvent.keyboard("{Tab}");
    const listed = rows();
    expect(listed).toContainEqual(["an oak desk", "here"]);
    expect(listed).toContainEqual(["a drawer", "in an oak desk"]);
    expect(listed).toContainEqual(["a folded note", "in a drawer"]);
    expect(listed.at(-1)).toEqual(["Alice", "you"]); // Current player sorts last.
    await userEvent.click(within(popup()!).getByRole("option", { name: /^a folded note/ }));
    expect(input.value).toBe("read folded note in drawer in oak desk");
    await userEvent.keyboard("{Enter}");
    expect(server.socket.sent.at(-1)).toEqual({ type: "command", line: "read folded note in drawer in oak desk" });
    expect(made.note).toBeGreaterThan(0);
  });

  it("offers ann for an and a, before anything whose name starts with an article", async () => {
    const { input } = await console((s) => {
      make(s, { parent: THING, name: "an oak desk", where: "here" });
      make(s, { parent: PLAYER, name: "ann", where: "here" });
      make(s, { parent: THING, name: "a small silver key", where: "inventory" });
    });
    await userEvent.type(input, "give key to an");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("give key to ann");
    expect(popup()).toBeNull(); // Unique match completes without opening popup.
    await userEvent.clear(input);
    await userEvent.type(input, "give key to a");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("give key to ann"); // Matches ann and Alice, not items starting with "a ".
    expect(rows().map((r) => r[0])).toEqual(["ann", "Alice"]); // Current player sorts last.
    await userEvent.clear(input);
    await userEvent.type(input, "look an o");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("look oak desk"); // Matches past leading article and strips it.
  });

  it("offers the player themself after the others", async () => {
    const { input } = await console((s) => {
      make(s, { parent: PLAYER, name: "Alba", where: "here" });
    });
    await userEvent.type(input, "give rock to al");
    await userEvent.keyboard("{Tab}");
    expect(input.value).toBe("give rock to Alba");
    expect(rows()).toEqual([
      ["Alba", "player"],
      ["Alice", "you"],
    ]);
  });
});
