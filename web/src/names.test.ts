import { describe, expect, it, vi } from "vitest";
import { FIRST_ROOM, ROCK, THING } from "./mock/server";
import { api, ApiError, type ObjectInfo } from "./moot";
import { forgetNames, knownName, learnNames, learnView, lookUpName } from "./names";
import { mockServer, sent } from "./test/helpers";

describe("names", () => {
  it("asks for an object's name once, however many ask at a time", async () => {
    const server = mockServer({ loggedIn: "alice" });
    expect(knownName(ROCK)).toBeUndefined();
    const names = await Promise.all([lookUpName(ROCK), lookUpName(ROCK), lookUpName(ROCK)]);
    expect(names).toEqual(["a grey rock", "a grey rock", "a grey rock"]);
    expect(await lookUpName(ROCK)).toBe("a grey rock");
    expect(sent(server, "GET", `/api/objects/${ROCK}`)).toHaveLength(1);
    // Related objects from the fetched view are also cached.
    expect(knownName(THING)).toBe("Generic Thing");
    expect(knownName(FIRST_ROOM)).toBe("The First Room");
  });

  it("keeps nothing from a world forgotten while it was still asking", async () => {
    // Late responses from before forgetNames() must not pollute the fresh cache.
    let answer!: (info: ObjectInfo) => void;
    const asking = vi.spyOn(api, "object").mockImplementation(() => new Promise<ObjectInfo>((r) => (answer = r)));
    const late = lookUpName(ROCK);
    forgetNames();
    answer({ id: ROCK, name: "a stale rock" } as unknown as ObjectInfo);
    expect(await late).toBe("a stale rock"); // Original caller still receives the response.
    expect(knownName(ROCK)).toBeUndefined(); // Cache remains empty after forgetNames().
    asking.mockRestore();
    const server = mockServer({ loggedIn: "alice" });
    expect(await lookUpName(ROCK)).toBe("a grey rock"); // Fetches fresh data from the new mock world.
    expect(sent(server, "GET", `/api/objects/${ROCK}`)).toHaveLength(1);
  });

  it("knows what a view says, without asking", async () => {
    const server = mockServer({ loggedIn: "alice" });
    learnNames([{ id: 42, name: "a lamp" }, null, undefined]);
    expect(await lookUpName(42)).toBe("a lamp");
    learnView({
      id: 43,
      name: "a desk",
      parent: { id: 44, name: "Generic Furniture" },
      owner: { id: 45, name: "Bob" },
      location: null,
      contents: [{ id: 46, name: "a drawer" }],
      children: [],
      fertile: false,
      wizard: false,
      props: [],
      verbs: [],
    });
    expect([43, 44, 45, 46].map(knownName)).toEqual(["a desk", "Generic Furniture", "Bob", "a drawer"]);
    expect(server.requests).toEqual([]);
  });

  it("keeps that an object is not there, but asks again after any other failure", async () => {
    const server = mockServer({ loggedIn: "alice" });
    expect(await lookUpName(404)).toBeNull();
    expect(await lookUpName(404)).toBeNull();
    expect(sent(server, "GET", "/api/objects/404")).toHaveLength(1);

    const handle = server.handle.bind(server);
    const failing = vi
      .spyOn(server, "handle")
      .mockImplementation((method, url, body) =>
        url.pathname === `/api/objects/${ROCK}` ? [503, { error: "Busy." }] : handle(method, url, body),
      );
    await expect(lookUpName(ROCK)).rejects.toBeInstanceOf(ApiError);
    expect(knownName(ROCK)).toBeUndefined();
    failing.mockRestore();
    expect(await lookUpName(ROCK)).toBe("a grey rock");
    expect(sent(server, "GET", `/api/objects/${ROCK}`)).toHaveLength(2);
  });
});
