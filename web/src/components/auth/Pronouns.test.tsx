// Tests for pronoun parsing/validation helpers, AccountMenu chooser, and @examine display.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../../App";
import { ALICE } from "../../mock/server";
import { customProblem, customValue, pronounSet, pronounsLabel, pronounWords } from "../../pronouns";
import { mockServer, sent, startIn } from "../../test/helpers";

describe("pronouns", () => {
  it("reads a value as the server does: a set, or five words of one's own, or they", () => {
    expect(pronounWords("she")).toEqual(["she", "her", "her", "hers", "herself"]);
    expect(pronounWords(" She/Her ")).toEqual(["she", "her", "her", "hers", "herself"]);
    expect(pronounWords("ze/zir/zir/zirs/zirself")).toEqual(["ze", "zir", "zir", "zirs", "zirself"]);
    expect(pronounWords("she/him")).toBeNull();
    expect(pronounWords("ze/zir")).toBeNull();
    expect(pronounWords("z3/zir/zir/zirs/zirself")).toBeNull();
    expect(pronounWords(null)).toBeNull();
    expect([pronounSet("he"), pronounSet("he/him/his"), pronounSet("ze/zir/zir/zirs/zirself"), pronounSet(5)]).toEqual([
      "he",
      "he",
      null,
      "they",
    ]);
    expect(["she", "he", "they", "it", "xe/xem/xyr/xyrs/xemself", "nonsense"].map(pronounsLabel)).toEqual([
      "she/her",
      "he/him",
      "they/them",
      "it/its",
      "xe/xem/xyr/xyrs/xemself",
      "they/them",
    ]);
  });

  it("checks five words of one's own, and stores a set by its name", () => {
    expect(customProblem(["ze", "zir", "zir", "zirs", "zirself"])).toBeNull();
    expect(customProblem(["ze", "", "zir", "zirs", "zirself"])).toBe("Enter all five words. The object is missing.");
    expect(customProblem(["ze", "zir", "zir", "zirs", "zir self"])).toBe(
      `"zir self" won't do. Each word is letters, ' and -, at most 20 of them.`,
    );
    expect(customValue([" Ze", "zir", "zir", "zirs", "zirself "])).toBe("ze/zir/zir/zirs/zirself");
    expect(customValue(["she", "her", "her", "hers", "herself"])).toBe("she");
  });
});

/** Render App logged in as Alice and open her account menu. */
async function openMenu() {
  startIn("play");
  const server = mockServer({ loggedIn: "alice" });
  render(<App />);
  const log = await screen.findByRole("log", { name: "The world" });
  await within(log).findByText(`Connected as Alice (#${ALICE}).`);
  await userEvent.click(within(screen.getAllByRole("banner")[0]).getByRole("button", { name: `Alice (#${ALICE})` }));
  const menu = screen.getByRole("group", { name: "Account" });
  return { server, log, menu };
}

describe("PronounsEntry", () => {
  it("says the player's pronouns in the account menu, and chooses a set for them", async () => {
    const { server, menu } = await openMenu();
    const entry = await within(menu).findByRole("button", { name: "Pronouns: they/them" });
    expect(sent(server, "GET", `/api/objects/${ALICE}/props/pronouns`).length).toBeGreaterThan(0);
    await userEvent.click(entry);
    const form = within(menu).getByRole("form", { name: "Pronouns" });
    expect(
      within(form)
        .getAllByRole("radio")
        .map((r) => [r.parentElement!.textContent, (r as HTMLInputElement).checked]),
    ).toEqual([
      ["she/her", false],
      ["he/him", false],
      ["they/them", true],
      ["it/its", false],
      ["Five of your own", false],
    ]);
    await userEvent.click(within(form).getByRole("radio", { name: "she/her" }));
    await userEvent.click(within(form).getByRole("button", { name: "Save pronouns" }));
    await within(menu).findByRole("button", { name: "Pronouns: she/her" });
    expect(within(menu).getByRole("status").textContent).toBe("Your pronouns are she/her now.");
    expect(within(menu).queryByRole("form", { name: "Pronouns" })).toBeNull();
    expect(sent(server, "PUT", `/api/objects/${ALICE}/props/pronouns`).map((r) => r.body)).toEqual([{ value: "she" }]);
    expect(server.obj(ALICE).props.pronouns.value).toBe("she");
  });

  it("takes five words of one's own, and says what will not do", async () => {
    const { server, menu } = await openMenu();
    await userEvent.click(await within(menu).findByRole("button", { name: "Pronouns: they/them" }));
    const form = within(menu).getByRole("form", { name: "Pronouns" });
    await userEvent.click(within(form).getByRole("radio", { name: "Five of your own" }));
    const words = ["Subject", "Object", "Possessive", "Possessive noun", "Reflexive"].map(
      (label) => within(form).getByLabelText(new RegExp(`^${label} \\(`)) as HTMLInputElement,
    );
    expect(words.map((w) => w.value)).toEqual(["they", "them", "their", "theirs", "themself"]); // prefilled from current set
    for (const [i, word] of ["ze", "zir", "zir", "zirs", "zir self"].entries()) {
      await userEvent.clear(words[i]);
      await userEvent.type(words[i], word);
    }
    await userEvent.click(within(form).getByRole("button", { name: "Save pronouns" }));
    expect(within(form).getByRole("alert").textContent).toMatch(/^"zir self" won't do/);
    expect(sent(server, "PUT", `/api/objects/${ALICE}/props/pronouns`)).toEqual([]);
    await userEvent.clear(words[4]);
    await userEvent.type(words[4], "zirself");
    await userEvent.click(within(form).getByRole("button", { name: "Save pronouns" }));
    await within(menu).findByRole("button", { name: "Pronouns: ze/zir/zir/zirs/zirself" });
    expect(sent(server, "PUT", `/api/objects/${ALICE}/props/pronouns`).map((r) => r.body)).toEqual([
      { value: "ze/zir/zir/zirs/zirself" },
    ]);
    // Reopening preselects the custom option.
    await userEvent.click(within(menu).getByRole("button", { name: "Pronouns: ze/zir/zir/zirs/zirself" }));
    expect(within(menu).getByRole("radio", { name: "Five of your own" })).toHaveProperty("checked", true);
  });

  it("says why it was not changed", async () => {
    const { server, menu } = await openMenu();
    server.obj(ALICE).owner = 2; // revoke Alice's write access to her own property
    server.obj(5).props.pronouns.perms = "r";
    await userEvent.click(await within(menu).findByRole("button", { name: "Pronouns: they/them" }));
    await userEvent.click(within(menu).getByRole("radio", { name: "he/him" }));
    await userEvent.click(within(menu).getByRole("button", { name: "Save pronouns" }));
    expect((await within(menu).findByRole("alert")).textContent).toBe(
      "Not changed: You can't change that property.",
    );
    expect(within(menu).getByRole("button", { name: "Pronouns: they/them" })).toBeDefined();
  });

  it("is not there for a player with no pronouns", async () => {
    startIn("play");
    const server = mockServer({ loggedIn: "alice" });
    delete server.obj(5).props.pronouns;
    render(<App />);
    await within(await screen.findByRole("log", { name: "The world" })).findByText(/^Connected as/);
    await userEvent.click(within(screen.getAllByRole("banner")[0]).getByRole("button", { name: `Alice (#${ALICE})` }));
    const menu = screen.getByRole("group", { name: "Account" });
    await waitFor(() => expect(sent(server, "GET", `/api/objects/${ALICE}/props/pronouns`).length).toBeGreaterThan(0));
    expect(within(menu).queryByRole("button", { name: /^Pronouns/ })).toBeNull();
  });

  it("shows a player's pronouns on the card @examine shows", async () => {
    const { log, menu } = await openMenu();
    await userEvent.click(await within(menu).findByRole("button", { name: "Pronouns: they/them" }));
    await userEvent.click(within(menu).getByRole("radio", { name: "it/its" }));
    await userEvent.click(within(menu).getByRole("button", { name: "Save pronouns" }));
    await within(menu).findByRole("button", { name: "Pronouns: it/its" });
    await userEvent.keyboard("{Escape}");
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "@examine me{Enter}");
    const card = await within(log).findByRole("region", { name: `Alice (#${ALICE})` });
    expect(within(card).getByText("pronouns it/its")).toBeDefined();
    // Non-player objects omit pronouns.
    await userEvent.type(screen.getByRole("textbox", { name: "Command" }), "@examine rock{Enter}");
    const rock = await within(log).findByRole("region", { name: /^a grey rock/ });
    expect(within(rock).queryByText(/^pronouns/)).toBeNull();
  });
});
