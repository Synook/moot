// Tests for password rule formatting and display across sign-up, OIDC NameStep,
// and AccountMenu password forms.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../../App";
import { MOCK_INVITE, mockRuleText, OLD_PASSWORD_REFUSAL, passwordTooShort } from "../../mock/server";
import { OLD_PASSWORD_RULES, passwordRule } from "../../moot";
import { mockServer, openAt, sent, signupForm } from "../../test/helpers";
import { NOT_GUESSED } from "./AccountMenu";

afterEach(() => openAt("/"));

describe("passwordRule", () => {
  it("says the least length, and how many classes a password must have some of, in the server's words", () => {
    expect(passwordRule({ min_length: 10, classes: 0 })).toBe("At least 10 characters.");
    expect(passwordRule({ min_length: 10, classes: 1 })).toBe(
      "At least 10 characters, with 1 of: lowercase, uppercase, digits, symbols.",
    );
    // Matches backend PasswordRules.text in moot/gateway/accounts.py.
    expect(passwordRule({ min_length: 12, classes: 3 })).toBe(
      "At least 12 characters, with 3 of: lowercase, uppercase, digits, symbols.",
    );
    expect(passwordRule({ min_length: 12, classes: 3 })).toBe(mockRuleText({ min_length: 12, classes: 3 }));
    expect(passwordRule({ min_length: 8, classes: 9 })).toBe(
      "At least 8 characters, with 4 of: lowercase, uppercase, digits, symbols.",
    );
    // Fall back to legacy defaults when rules are missing or invalid.
    expect(passwordRule(undefined)).toBe(`At least ${OLD_PASSWORD_RULES.min_length} characters.`);
    expect(passwordRule({ min_length: -1, classes: 0 })).toBe("At least 8 characters.");
  });
});

describe("The sign-up form", () => {
  it("says the rule under the password field before anything is typed, and the server's refusal as it comes", async () => {
    const server = mockServer();
    render(<App />);
    const form = await signupForm();
    const password = within(form).getByLabelText("Password");
    expect(password).toHaveProperty("value", "");
    const rule = within(form).getByText("At least 10 characters.");
    expect(password.getAttribute("aria-describedby")).toBe(rule.id);
    expect(password.previousElementSibling?.textContent).toBe("Password");
    expect(password.nextElementSibling).toBe(rule);

    await userEvent.type(within(form).getByLabelText("Login"), "Bob");
    await userEvent.type(password, "too short");
    await userEvent.type(within(form).getByLabelText("Password again"), "too short");
    await userEvent.click(within(form).getByRole("button", { name: "Sign up" }));
    expect((await within(form).findByRole("alert")).textContent).toBe(passwordTooShort(10));
    expect(sent(server, "POST", "/api/signup")).toHaveLength(1);
    expect(rule.isConnected && rule.textContent).toBe("At least 10 characters.");
  });

  it("says the rule of classes too, and the server's own word for a password of too few", async () => {
    const server = mockServer();
    server.passwordRules = { min_length: 12, classes: 3 };
    openAt(`/?invite=${MOCK_INVITE}`);
    render(<App />);
    await screen.findByRole("region", { name: "Invite" });
    const form = await signupForm();
    const password = within(form).getByLabelText("Password");
    const said = passwordRule(server.passwordRules);
    expect(within(form).getByText(said).id).toBe(password.getAttribute("aria-describedby"));
    await userEvent.type(within(form).getByLabelText("Login"), "Bob");
    await userEvent.type(password, "all lowercase here");
    await userEvent.type(within(form).getByLabelText("Password again"), "all lowercase here{Enter}");
    expect((await within(form).findByRole("alert")).textContent).toBe(said); // server error matches the displayed rule
  });

  it("says the old rule where the server says none", async () => {
    const server = mockServer();
    server.passwordRules = null;
    render(<App />);
    expect(within(await signupForm()).getByText("At least 8 characters.")).toBeDefined();
  });
});

describe("The name step", () => {
  it("says what a password must be, should they set one later", async () => {
    const server = mockServer({ provider: "Keycloak" });
    openAt(server.signInWithProvider({ subject: "robin-1", username: "Robin" }));
    render(<App />);
    await screen.findByRole("form", { name: "Choose your name" });
    expect(screen.getByText("To set a password later, use the menu on your name. It needs at least 10 characters.")).toBeDefined();
  });
});

describe("The password form, in the account menu", () => {
  /** Render App logged in as Alice and open the Change password form in AccountMenu. */
  async function changing(rules?: null) {
    const server = mockServer({ loggedIn: "alice" });
    if (rules === null) server.passwordRules = null;
    render(<App />);
    await screen.findByText(/^Connected as Alice/);
    await userEvent.click(within(screen.getAllByRole("banner")[0]).getByRole("button", { name: /^Alice \(#\d+\)$/ }));
    const menu = screen.getByRole("group", { name: "Account" });
    await userEvent.click(within(menu).getByRole("button", { name: "Change password" }));
    return within(menu).getByRole("form", { name: "Change password" });
  }

  it("says the rule under the new password before anything is typed, and the server's refusal as it comes", async () => {
    const form = await changing();
    const next = within(form).getByLabelText("New password");
    const rule = await within(form).findByText(`At least 10 characters. ${NOT_GUESSED}`);
    expect(next.getAttribute("aria-describedby")).toBe(rule.id);
    expect(next.nextElementSibling).toBe(rule);

    await userEvent.type(within(form).getByLabelText("Current password"), "mock password");
    await userEvent.type(next, "short");
    await userEvent.type(within(form).getByLabelText("New password again"), "short{Enter}");
    expect((await within(form).findByRole("alert")).textContent).toBe(passwordTooShort(10));
  });

  it("says the old rule, and the old refusal, where the server says none", async () => {
    const form = await changing(null);
    expect(await within(form).findByText(`At least 8 characters. ${NOT_GUESSED}`)).toBeDefined();
    await userEvent.type(within(form).getByLabelText("Current password"), "mock password");
    await userEvent.type(within(form).getByLabelText("New password"), "short");
    await userEvent.type(within(form).getByLabelText("New password again"), "short{Enter}");
    expect((await within(form).findByRole("alert")).textContent).toBe(OLD_PASSWORD_REFUSAL);
  });
});
