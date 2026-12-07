import { describe, expect, it } from "vitest";
import { canonical, changes, draftsOf, fromDraft, liveError, NOT_JSON, toDraft, type FieldSpec } from "./Fields";
import { permsWith } from "./Perms";

describe("fields", () => {
  it("starts each type's field from a value, and reads the value back", () => {
    const cases: [FieldSpec["type"], unknown][] = [
      ["str", "purrs"],
      ["text", "line one\nline two"],
      ["int", 9],
      ["float", 1.5],
      ["bool", true],
      ["list", ["sit", "beg"]],
      ["dict", { fish: 5 }],
      ["obj", { __obj__: 6 }],
    ];
    for (const [type, value] of cases) {
      expect(fromDraft(type, toDraft(type, value as never)), type).toEqual({ value });
    }
  });

  it("starts a field with no value empty", () => {
    expect(toDraft("str", undefined)).toEqual({ kind: "text", text: "" });
    expect(toDraft("int", undefined)).toEqual({ kind: "text", text: "" });
    expect(toDraft("list", undefined)).toEqual({ kind: "text", text: "[]" });
    expect(toDraft("dict", undefined)).toEqual({ kind: "text", text: "{}" });
    expect(toDraft("bool", undefined)).toEqual({ kind: "bool", checked: false });
    expect(toDraft("obj", undefined)).toEqual({ kind: "obj", id: null });
    expect(fromDraft("obj", toDraft("obj", null))).toEqual({ value: null });
  });

  it("says why a value will not do for its type", () => {
    const text = (t: string) => ({ kind: "text" as const, text: t });
    expect(fromDraft("int", text("2.5"))).toEqual({ error: "That is not a whole number, such as 3." });
    expect(fromDraft("int", text(""))).toHaveProperty("error");
    expect(fromDraft("int", text(" -3 "))).toEqual({ value: -3 });
    expect(fromDraft("float", text("fast"))).toEqual({ error: "That is not a number, such as 2.5." });
    expect(fromDraft("float", text("2"))).toEqual({ value: 2 });
    expect(fromDraft("list", text("[1,"))).toEqual({ error: NOT_JSON });
    expect(fromDraft("list", text('{"a": 1}'))).toHaveProperty("error", expect.stringMatching(/^That is not a list/));
    expect(fromDraft("dict", text("[]"))).toHaveProperty("error", expect.stringMatching(/^That is not a dict/));
    expect(fromDraft("dict", text('{"__obj__": 3}'))).toHaveProperty(
      "error",
      expect.stringMatching(/^That is not a dict/),
    );
    // Only JSON fields validate on every keystroke.
    expect(liveError("dict", text("{"))).toBe(NOT_JSON);
    expect(liveError("dict", text("{}"))).toBeNull();
    expect(liveError("int", text("x"))).toBeNull();
  });

  it("finds the fields changed, and only those", () => {
    const fields: FieldSpec[] = [
      { name: "sound", type: "str" },
      { name: "lives", type: "int" },
      { name: "treats", type: "dict" },
      { name: "friendly", type: "bool" },
    ];
    const start = draftsOf([
      { name: "sound", type: "str", value: "purrs" },
      { name: "lives", type: "int", value: 9 },
      { name: "treats", type: "dict", value: { fish: 5, mice: 1 } },
      { name: "friendly", type: "bool", value: true },
    ]);
    expect(changes(fields, start, start)).toEqual({ values: {}, errors: {} });
    const drafts = {
      ...start,
      lives: { kind: "text" as const, text: "8" },
      treats: { kind: "text" as const, text: '{\n  "mice": 1,\n  "fish": 5\n}' }, // Equivalent dict with different formatting.
      friendly: { kind: "bool" as const, checked: false },
    };
    expect(changes(fields, start, drafts)).toEqual({ values: { lives: 8, friendly: false }, errors: {} });
    expect(changes(fields, start, { ...drafts, sound: { kind: "text", text: "" } }).values).toHaveProperty("sound", "");
    expect(changes(fields, start, { ...drafts, lives: { kind: "text", text: "many" } }).errors).toEqual({
      lives: "That is not a whole number, such as 3.",
    });
  });

  it("compares values with their keys in any order", () => {
    expect(canonical({ b: 1, a: [{ d: 2, c: 3 }] })).toBe(canonical({ a: [{ c: 3, d: 2 }], b: 1 }));
    expect(canonical([1, 2])).not.toBe(canonical([2, 1]));
  });

  it("writes perms in their usual order, keeping letters it does not know", () => {
    expect(permsWith("r", "prop", new Set(["c", "r", "w"]))).toBe("rwc");
    expect(permsWith("rxd", "verb", new Set(["x"]))).toBe("xd");
    expect(permsWith("rc", "prop", new Set())).toBe("");
  });
});
