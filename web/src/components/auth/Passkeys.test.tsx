// Tests for WebAuthn passkey login (modal and conditional mediation), passkey-only
// signup, and passkey management in AccountMenu using a fake authenticator.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import {
  ACCOUNT_DISABLED,
  ALICE,
  LAST_WAY_IN,
  MAX_PASSKEYS,
  MOCK_INVITE,
  mockBase64url,
  NO_CEREMONY,
  NO_SIGNUP_CEREMONY,
  PASSKEY_NOT_THEIRS,
  PASSKEY_UNKNOWN,
  TOO_MANY_PASSKEYS,
  type MockServer,
} from "../../mock/server";
import type { Me, PasskeyCredential } from "../../moot";
import { mockServer, openAt, sent, signupForm } from "../../test/helpers";
import { signInLabel } from "./AccountMenu";
import { NAME_HINT } from "./Passkeys";

const utf8 = (text: string) => new TextEncoder().encode(text);
const b64 = (buffer: BufferSource) =>
  mockBase64url(ArrayBuffer.isView(buffer) ? new Uint8Array(buffer.buffer) : new Uint8Array(buffer));

/**
 * Stub `navigator.credentials` and `PublicKeyCredential` with a fake WebAuthn
 * authenticator that echoes challenges into `clientDataJSON`. Conditional
 * mediation requests stay pending until `choose()` or abort; `state.refuse`
 * injects a one-shot `DOMException`.
 */
function fakeAuthenticator({ conditional = false, keys = [] as Uint8Array[] } = {}) {
  const made: PublicKeyCredentialCreationOptions[] = [];
  const asked: CredentialRequestOptions[] = [];
  let waiting: { choose: () => void; signal?: AbortSignal } | null = null;
  const state = { refuse: null as string | null };
  const credential = (type: string, challenge: BufferSource, rawId: Uint8Array, response: object) => ({
    id: mockBase64url(rawId),
    rawId: rawId.buffer,
    type: "public-key",
    response: {
      clientDataJSON: utf8(JSON.stringify({ type, challenge: b64(challenge), origin: location.origin })).buffer,
      ...response,
    },
    getClientExtensionResults: () => ({ credProps: { rk: true } }),
  });
  const refused = () => {
    const name = state.refuse;
    state.refuse = null;
    return name ? new DOMException("The request was refused.", name) : null;
  };
  const credentials = {
    create: vi.fn(async ({ publicKey }: CredentialCreationOptions) => {
      made.push(publicKey!);
      const refusal = refused();
      if (refusal) throw refusal;
      const rawId = crypto.getRandomValues(new Uint8Array(16));
      keys.push(rawId);
      return credential("webauthn.create", publicKey!.challenge, rawId, {
        attestationObject: utf8("attested").buffer,
        getTransports: () => ["internal", "hybrid"],
      });
    }),
    get: vi.fn((options: CredentialRequestOptions) => {
      asked.push(options);
      const answer = () =>
        credential("webauthn.get", options.publicKey!.challenge, keys[0], {
          authenticatorData: utf8("data").buffer,
          signature: utf8("signed").buffer,
          userHandle: utf8(String(ALICE)).buffer,
        });
      if (options.mediation === "conditional") {
        return new Promise((resolve, reject) => {
          waiting = { choose: () => resolve(answer()), signal: options.signal };
          options.signal?.addEventListener("abort", () => reject(new DOMException("Aborted.", "AbortError")));
        });
      }
      const refusal = refused();
      return refusal ? Promise.reject(refusal) : Promise.resolve(answer());
    }),
  };
  Object.defineProperty(navigator, "credentials", { configurable: true, value: credentials });
  vi.stubGlobal(
    "PublicKeyCredential",
    Object.assign(function PublicKeyCredential() {}, { isConditionalMediationAvailable: async () => conditional }),
  );
  return {
    made,
    asked,
    keys,
    state,
    credentials,
    /** Resolve the pending conditional-mediation passkey request. */
    choose: () => waiting!.choose(),
    waiting: () => waiting,
  };
}

afterEach(() => {
  delete (navigator as { credentials?: unknown }).credentials;
});

/** Register a passkey for Alice in the mock server and return its raw credential ID bytes. */
function alicesPasskey(server: MockServer, name = "Mac"): Uint8Array {
  const raw = crypto.getRandomValues(new Uint8Array(16));
  server.passkeys.push({
    id: server.passkeys.length + 1,
    login: "alice",
    credential: mockBase64url(raw),
    name,
    created: Date.UTC(2026, 9, 20, 9, 0),
    lastUsed: null,
    transports: ["internal"],
  });
  return raw;
}

const connected = () => screen.findByText(`Connected as Alice (#${ALICE}).`, {}, { timeout: 3000 });
const credentialSent = (server: MockServer) =>
  (sent(server, "POST", "/api/passkeys/login").at(-1)?.body as { credential: PasskeyCredential }).credential;

describe("Login, with a passkey", () => {
  it("signs in in the browser's dialog, for the login typed, with the options decoded and the answer encoded", async () => {
    const server = mockServer();
    const raw = alicesPasskey(server);
    const authenticator = fakeAuthenticator({ keys: [raw] });
    render(<App />);
    const field = await screen.findByLabelText("Login");
    expect(field.getAttribute("autocomplete")).toBe("username webauthn"); // enables autofill passkey suggestions
    await userEvent.type(field, "alice");
    await userEvent.click(screen.getByRole("button", { name: "Log in with a passkey" }));
    await connected();

    expect(sent(server, "POST", "/api/passkeys/login/options").map((r) => r.body)).toEqual([{ login: "alice" }]);
    const options = authenticator.asked[0];
    expect(options.mediation).toBeUndefined(); // modal browser prompt
    expect(options.publicKey!.challenge).toBeInstanceOf(ArrayBuffer);
    expect(options.publicKey!.allowCredentials).toEqual([]); // discoverable credentials let the browser list passkeys
    expect(credentialSent(server)).toEqual({
      id: mockBase64url(raw),
      rawId: mockBase64url(raw),
      type: "public-key",
      response: {
        clientDataJSON: expect.stringMatching(/^[\w-]+$/),
        authenticatorData: b64(utf8("data")),
        signature: b64(utf8("signed")),
        userHandle: b64(utf8(String(ALICE))),
      },
      clientExtensionResults: { credProps: { rk: true } },
    });
    expect(server.passkeys[0].lastUsed).not.toBeNull();
  });

  it("offers passkeys in the login field's suggestions, asked with no login, until one is chosen there", async () => {
    const server = mockServer();
    const raw = alicesPasskey(server);
    const authenticator = fakeAuthenticator({ conditional: true, keys: [raw] });
    render(<App />);
    await waitFor(() => expect(authenticator.waiting()).not.toBeNull());
    expect(sent(server, "POST", "/api/passkeys/login/options").map((r) => r.body)).toEqual([{}]);
    expect(authenticator.asked.at(-1)!.mediation).toBe("conditional");
    expect(authenticator.asked.at(-1)!.publicKey!.allowCredentials).toEqual([]);
    authenticator.choose();
    await connected();
    expect(credentialSent(server).rawId).toBe(mockBase64url(raw));
  });

  it("says so when a passkey chosen among the suggestions comes too late, and offers them again", async () => {
    const server = mockServer();
    const raw = alicesPasskey(server);
    const authenticator = fakeAuthenticator({ conditional: true, keys: [raw] });
    render(<App />);
    await waitFor(() => expect(authenticator.waiting()).not.toBeNull());
    const first = authenticator.waiting();
    server.challenge = null; // simulate expired ceremony challenge
    authenticator.choose();
    expect((await screen.findByRole("alert", {}, { timeout: 2000 })).textContent).toBe(NO_CEREMONY);
    await waitFor(() => expect(authenticator.waiting()).not.toBe(first)); // re-armed with a fresh challenge
    expect(sent(server, "POST", "/api/passkeys/login/options")).toHaveLength(2);
    authenticator.choose();
    await connected();
  });

  it("offers nothing in the field once the server gives no options, rather than asking without end", async () => {
    const server = mockServer();
    const raw = alicesPasskey(server);
    const authenticator = fakeAuthenticator({ conditional: true, keys: [raw] });
    const handle = server.handle.bind(server);
    const tooMany = "Too many attempts to log in or sign up from your address: try again in 60 seconds.";
    const refused = [429, { error: tooMany }] as ReturnType<MockServer["handle"]>;
    vi.spyOn(server, "handle").mockImplementation((method, url, body) =>
      method === "POST" && url.pathname === "/api/passkeys/login/options" ? refused : handle(method, url, body),
    );
    render(<App />);
    const asked = () => sent(server, "POST", "/api/passkeys/login/options").length;
    await screen.findByLabelText("Login");
    await waitFor(() => expect(asked()).toBe(1));
    await new Promise((done) => setTimeout(done, 50));
    expect(asked()).toBe(1); // stops retrying after initial 429
    expect(authenticator.waiting()).toBeNull();
    expect(screen.getByRole("alert").textContent).toBe(""); // silent until user explicitly clicks

    // Clicking the button surfaces the 429 error; re-arming suggestions fails once more and stops.
    await userEvent.click(screen.getByRole("button", { name: "Log in with a passkey" }));
    const form = screen.getByRole("form", { name: "Log in" });
    await waitFor(() => expect(form.querySelector("[role=alert]")?.textContent).toBe(tooMany));
    await new Promise((done) => setTimeout(done, 50));
    expect(asked()).toBe(3);
    expect(authenticator.asked).toEqual([]); // navigator.credentials.get was never called

    // Succeeds once options endpoint recovers.
    vi.mocked(server.handle).mockImplementation(handle);
    await userEvent.click(screen.getByRole("button", { name: "Log in with a passkey" }));
    await connected();
  });

  it("aborts the field's request before it asks in the browser's dialog, and says nothing of it", async () => {
    const server = mockServer();
    const raw = alicesPasskey(server);
    const authenticator = fakeAuthenticator({ conditional: true, keys: [raw] });
    render(<App />);
    await waitFor(() => expect(authenticator.waiting()).not.toBeNull());
    const suggesting = authenticator.waiting()!.signal!;
    await userEvent.click(screen.getByRole("button", { name: "Log in with a passkey" }));
    expect(suggesting.aborted).toBe(true);
    await connected();
    expect(authenticator.asked.filter((o) => o.mediation !== "conditional")).toHaveLength(1);
    expect(sent(server, "POST", "/api/passkeys/login/options").at(-1)!.body).toEqual({}); // empty login field
  });

  it("says why not: cancelled, a passkey the world does not know, another's than the login typed, or disabled", async () => {
    const server = mockServer();
    const raw = alicesPasskey(server);
    const authenticator = fakeAuthenticator({ keys: [raw] });
    render(<App />);
    const button = await screen.findByRole("button", { name: "Log in with a passkey" });
    const alert = () => screen.getByRole("form", { name: "Log in" }).querySelector("[role=alert]")!;

    authenticator.state.refuse = "NotAllowedError";
    await userEvent.click(button);
    await waitFor(() => expect(alert().textContent).toBe("No passkey was used. It was cancelled or took too long."));

    authenticator.keys[0] = crypto.getRandomValues(new Uint8Array(16)); // unregistered credential ID
    await userEvent.click(button);
    await waitFor(() => expect(alert().textContent).toBe(PASSKEY_UNKNOWN));

    // Presenting Alice's passkey after requesting options for Merlin is rejected.
    authenticator.keys[0] = raw;
    await userEvent.type(screen.getByLabelText("Login"), "merlin");
    await userEvent.click(button);
    await waitFor(() => expect(alert().textContent).toBe(PASSKEY_NOT_THEIRS));
    expect(sent(server, "POST", "/api/passkeys/login/options").at(-1)!.body).toEqual({ login: "merlin" });
    await userEvent.clear(screen.getByLabelText("Login"));

    server.accounts.find((a) => a.login === "alice")!.disabled = true;
    await userEvent.click(button);
    await waitFor(() => expect(alert().textContent).toBe(ACCOUNT_DISABLED));
    expect(screen.queryByText(/^Connected as/)).toBeNull();
  });

  it("is not offered by a server without passkeys, nor by a browser that cannot use them", async () => {
    const server = mockServer();
    server.passkeysOn = false;
    fakeAuthenticator({ conditional: true });
    const { unmount } = render(<App />);
    expect((await screen.findByLabelText("Login")).getAttribute("autocomplete")).toBe("username");
    expect(screen.queryByRole("button", { name: "Log in with a passkey" })).toBeNull();
    await new Promise((done) => setTimeout(done, 20));
    expect(server.log.filter((r) => r.includes("/api/passkeys"))).toEqual([]);
    unmount();

    delete (navigator as { credentials?: unknown }).credentials; // unsupported browser
    server.passkeysOn = true;
    render(<App />);
    expect((await screen.findByLabelText("Login")).getAttribute("autocomplete")).toBe("username");
    expect(screen.queryByRole("button", { name: "Log in with a passkey" })).toBeNull();
  });
});

describe("Signing up with a passkey", () => {
  /** Open the sign-up form, enter login if non-empty, and click Sign up with a passkey. */
  async function signUpWithPasskey(login: string) {
    const form = await signupForm();
    await userEvent.clear(within(form).getByLabelText("Login"));
    if (login) await userEvent.type(within(form).getByLabelText("Login"), login);
    await userEvent.click(within(form).getByRole("button", { name: "Sign up with a passkey" }));
    return form;
  }
  const me = (server: MockServer) => server.handle("GET", new URL("http://mock/api/me"), undefined)[1] as Me;

  it("signs up with the login alone, and a passkey made on this device, named for it, with no password", async () => {
    const server = mockServer();
    const authenticator = fakeAuthenticator();
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)");
    render(<App />);
    const form = await signupForm();
    // Placed below the password Sign up button inside the same form.
    const button = within(form).getByRole("button", { name: "Sign up with a passkey" });
    expect(button.closest("form")).toBe(form);
    expect(within(form).getByRole("button", { name: "Sign up" }).compareDocumentPosition(button)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(within(form).getByText("You need only a login, not a password.")).toBeDefined();
    await signUpWithPasskey("Robin");
    await screen.findByText(/^Connected as Robin \(#\d+\)\.$/, {}, { timeout: 3000 });

    expect(sent(server, "POST", "/api/passkeys/signup/options").map((r) => r.body)).toEqual([{ login: "Robin" }]);
    const options = authenticator.made[0];
    expect(options.challenge).toBeInstanceOf(ArrayBuffer);
    expect([options.user.name, options.user.displayName]).toEqual(["robin", "Robin"]);
    const body = sent(server, "POST", "/api/passkeys/signup")[0].body as { name: string; credential: object };
    expect(body.name).toBe("iPhone");
    expect(body.credential).toMatchObject({
      rawId: mockBase64url(authenticator.keys[0]),
      type: "public-key",
      response: { attestationObject: b64(utf8("attested")), transports: ["internal", "hybrid"] },
    });
    expect(sent(server, "POST", "/api/signup")).toHaveLength(0);
    expect(server.accounts.find((a) => a.login === "robin")?.password).toBeNull();
    expect(server.passkeys.map((p) => [p.login, p.name])).toEqual([["robin", "iPhone"]]);
    expect(me(server)).toMatchObject({ login: "robin", has_password: false, passkeys: 1 });
  });

  it("with an invitation, and what the world asks, sends them with the options, once the box is ticked", async () => {
    openAt(`/?invite=${MOCK_INVITE}`);
    const server = mockServer();
    server.signupOpen = false;
    server.minAge = 13;
    fakeAuthenticator();
    render(<App />);
    await screen.findByRole("region", { name: "Invite" });
    const form = await signUpWithPasskey("Robin");
    expect(within(form).getByRole("alert").textContent).toBe("Tick the box to sign up. You must be at least 13.");
    expect(document.activeElement).toBe(within(form).getByRole("checkbox", { name: "I am at least 13" }));
    expect(sent(server, "POST", "/api/passkeys/signup/options")).toHaveLength(0);
    await userEvent.click(within(form).getByRole("checkbox", { name: "I am at least 13" }));
    await userEvent.click(within(form).getByRole("button", { name: "Sign up with a passkey" }));
    await screen.findByText(/^Connected as Robin \(#\d+\)\.$/, {}, { timeout: 3000 });
    expect(sent(server, "POST", "/api/passkeys/signup/options").map((r) => r.body)).toEqual([
      { login: "Robin", invite: MOCK_INVITE, accept: true },
    ]);
    expect(server.invites[0].used_by).toEqual(["robin"]);
    expect(location.search).toBe("");
    openAt("/");
  });

  it("says the server's refusals as they come, the browser's plainly, and signs up once all is well", async () => {
    const server = mockServer();
    const authenticator = fakeAuthenticator();
    render(<App />);
    const alert = async () => (await within(await signupForm()).findByRole("alert")).textContent;

    await signUpWithPasskey("alice"); // taken login rejected before invoking WebAuthn
    await waitFor(async () => expect(await alert()).toBe("That login is taken."));
    expect(authenticator.made).toEqual([]);

    authenticator.state.refuse = "NotAllowedError"; // user cancelled browser prompt
    await signUpWithPasskey("Robin");
    await waitFor(async () => expect(await alert()).toBe("No passkey was used. It was cancelled or took too long."));
    expect(sent(server, "POST", "/api/passkeys/signup")).toHaveLength(0);

    // Login claimed concurrently between /options and /signup is rejected cleanly.
    const handle = server.handle.bind(server);
    const spy = vi.spyOn(server, "handle").mockImplementation((method, url, body) => {
      if (url.pathname === "/api/passkeys/signup") {
        server.accounts.push({ login: "robin", password: "x", player: ALICE, created_at: "", last_seen: null });
        spy.mockImplementation(handle);
      }
      return handle(method, url, body);
    });
    await signUpWithPasskey("Robin");
    await waitFor(async () => expect(await alert()).toBe("That login is taken."));
    expect(server.passkeys).toEqual([]);

    // Expired signup ceremony returns NO_SIGNUP_CEREMONY.
    vi.mocked(server.handle).mockImplementation((method, url, body) => {
      if (url.pathname === "/api/passkeys/signup") server.passkeySignupPending = null;
      return handle(method, url, body);
    });
    await signUpWithPasskey("Robin2");
    await waitFor(async () => expect(await alert()).toBe(NO_SIGNUP_CEREMONY));

    vi.mocked(server.handle).mockImplementation(handle);
    await signUpWithPasskey("Robin2");
    await screen.findByText(/^Connected as Robin2 \(#\d+\)\.$/, {}, { timeout: 3000 });
  });

  it("is not offered under --oidc-only, where a new player signs up through the provider alone", async () => {
    mockServer({ provider: "Keycloak", oidcOnly: true });
    fakeAuthenticator();
    render(<App />);
    await screen.findByRole("link", { name: "Sign up with Keycloak" });
    expect(screen.queryByRole("button", { name: /Sign up/ })).toBeNull();
  });
});

describe("The account menu's passkeys", () => {
  /** Render App logged in as Alice, open AccountMenu, and return its Passkeys region. */
  async function passkeys(server: MockServer) {
    render(<App />);
    await connected();
    const header = screen.getAllByRole("banner")[0];
    await userEvent.click(within(header).getByRole("button", { name: `Alice (#${ALICE})` }));
    const menu = screen.getByRole("group", { name: "Account" });
    return { menu, section: await within(menu).findByRole("region", { name: "Passkeys" }), server };
  }

  it("adds one by the name given, its options decoded and its credential encoded, and lists it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const authenticator = fakeAuthenticator();
    const { menu, section } = await passkeys(server);
    expect(await within(section).findByText(/^None yet\./)).toBeDefined();
    expect(within(menu).getByText("You log in with a password only.")).toBeDefined();

    await userEvent.click(within(section).getByRole("button", { name: "Add a passkey" }));
    const form = within(section).getByRole("form", { name: "Add a passkey" });
    const name = within(form).getByLabelText("Passkey name");
    expect(document.activeElement).toBe(name);
    await userEvent.clear(name);
    await userEvent.type(name, "My  laptop");
    await userEvent.click(within(form).getByRole("button", { name: "Add" }));
    expect(await within(section).findByText("My laptop")).toBeDefined();
    expect(within(section).getByText(/^added .+, never used$/)).toBeDefined();
    expect(within(menu).getByText("Added the passkey My laptop")).toBeDefined();
    await waitFor(() => expect(within(menu).getByText("You log in with a password or a passkey.")).toBeDefined()); // refetches /api/me

    const options = authenticator.made[0];
    expect(options.challenge).toBeInstanceOf(ArrayBuffer);
    expect(new TextDecoder().decode(options.user.id as ArrayBuffer)).toBe(String(ALICE));
    expect(options.excludeCredentials).toEqual([]);
    const body = sent(server, "POST", "/api/passkeys/register")[0].body as { name: string; credential: PasskeyCredential };
    expect(body.name).toBe("My laptop");
    expect(body.credential).toEqual({
      id: mockBase64url(authenticator.keys[0]),
      rawId: mockBase64url(authenticator.keys[0]),
      type: "public-key",
      response: {
        clientDataJSON: expect.stringMatching(/^[\w-]+$/),
        attestationObject: b64(utf8("attested")),
        transports: ["internal", "hybrid"],
      },
      clientExtensionResults: { credProps: { rk: true } },
    });

    // Existing passkeys are passed in excludeCredentials to prevent duplicate registration on the same device.
    await userEvent.click(within(section).getByRole("button", { name: "Add a passkey" }));
    await userEvent.type(within(section).getByLabelText("Passkey name"), "My laptop again");
    authenticator.state.refuse = "InvalidStateError";
    await userEvent.click(within(section).getByRole("button", { name: "Add" }));
    expect((await within(section).findByRole("alert")).textContent).toBe(
      "This device already has a passkey for your account.",
    );
    expect(authenticator.made[1].excludeCredentials!.map((c) => b64(c.id))).toEqual([
      mockBase64url(authenticator.keys[0]),
    ]);
  });

  it("asks a name to start with as the device's; with none, the server names it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    fakeAuthenticator();
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)");
    const { menu, section } = await passkeys(server);
    await userEvent.click(within(section).getByRole("button", { name: "Add a passkey" }));
    const name = within(section).getByLabelText("Passkey name") as HTMLInputElement;
    expect(name.value).toBe("iPhone");
    expect(document.getElementById(name.getAttribute("aria-describedby")!)?.textContent).toBe(NAME_HINT);
    expect(NAME_HINT).toBe("The device it is on, such as Phone.");
    await userEvent.clear(name);
    await userEvent.type(name, " {Enter}");
    expect(await within(section).findByText("Passkey", { exact: true })).toBeDefined();
    expect(sent(server, "POST", "/api/passkeys/register")[0].body).not.toHaveProperty("name");
    expect(within(menu).getByText("Added the passkey Passkey")).toBeDefined();
  });

  it("says the server's refusal of one passkey too many", async () => {
    const server = mockServer({ loggedIn: "alice" });
    for (let i = 0; i < MAX_PASSKEYS; i++) alicesPasskey(server, `Key ${i + 1}`);
    fakeAuthenticator();
    const { section } = await passkeys(server);
    await within(section).findByText("Key 20");
    await userEvent.click(within(section).getByRole("button", { name: "Add a passkey" }));
    await userEvent.click(within(section).getByRole("button", { name: "Add" }));
    expect((await within(section).findByRole("alert")).textContent).toBe(TOO_MANY_PASSKEYS);
  });

  it("lists them with when they were last used, removes one, and says why not the one way left in (409)", async () => {
    const server = mockServer({ loggedIn: "alice" });
    alicesPasskey(server, "Mac");
    alicesPasskey(server, "Phone");
    server.passkeys[1].lastUsed = Date.UTC(2026, 9, 24, 9, 0);
    fakeAuthenticator();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const { menu, section } = await passkeys(server);
    const list = await within(section).findByRole("list", { name: "Your passkeys" });
    expect(within(list).getAllByRole("listitem").map((li) => li.firstElementChild?.textContent)).toEqual(["Mac", "Phone"]);
    expect(within(list).getAllByText(/^added /).map((t) => /never used$/.test(t.textContent!))).toEqual([true, false]);
    expect(within(menu).getByText("You log in with a password or 2 passkeys.")).toBeDefined();

    await userEvent.click(within(list).getByRole("button", { name: "Delete the passkey Mac" }));
    expect(confirm).toHaveBeenCalledWith("Delete the passkey Mac? You can't log in with it after that.");
    await waitFor(() => expect(within(list).queryByText("Mac")).toBeNull());
    expect(sent(server, "DELETE", "/api/passkeys/1")).toHaveLength(1);
    expect(within(menu).getByText("Deleted the passkey Mac")).toBeDefined();

    // Deleting the sole remaining sign-in method returns 409.
    server.accounts.find((a) => a.login === "alice")!.password = null;
    await userEvent.click(within(list).getByRole("button", { name: "Delete the passkey Phone" }));
    expect((await within(section).findByRole("alert")).textContent).toBe(LAST_WAY_IN);
    expect(within(list).getByText("Phone")).toBeDefined();
  });

  it("is not there on a server without passkeys; and where the browser cannot make one, says so", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.passkeysOn = false;
    fakeAuthenticator();
    const { unmount } = render(<App />);
    await connected();
    await userEvent.click(within(screen.getAllByRole("banner")[0]).getByRole("button", { name: `Alice (#${ALICE})` }));
    const menu = screen.getByRole("group", { name: "Account" });
    await within(menu).findByText("You log in with a password only.");
    await new Promise((done) => setTimeout(done, 20));
    expect(within(menu).queryByRole("region", { name: "Passkeys" })).toBeNull();
    expect(server.log.filter((r) => r.includes("/api/passkeys"))).toEqual([]);
    unmount();

    server.passkeysOn = true;
    delete (navigator as { credentials?: unknown }).credentials;
    const { section } = await passkeys(server);
    expect(await within(section).findByText("This browser can't make passkeys.")).toBeDefined();
    expect(within(section).queryByRole("button", { name: "Add a passkey" })).toBeNull();
  });
});

describe("signInLabel, with passkeys", () => {
  it("says how many passkeys sign in too, or alone", () => {
    expect(signInLabel({ identity: null, has_password: true, passkeys: 0 })).toBe("You log in with a password only.");
    expect(signInLabel({ identity: null, has_password: true, passkeys: 1 })).toBe("You log in with a password or a passkey.");
    expect(signInLabel({ identity: null, has_password: false, passkeys: 1 })).toBe("You log in with a passkey only.");
    expect(signInLabel({ identity: null, has_password: false, passkeys: 3 })).toBe("You log in with 3 passkeys only.");
    expect(signInLabel({ identity: null, has_password: false })).toBe("You have no password, passkey or provider.");
    expect(signInLabel({ identity: { provider: "GitHub", username: "al" }, has_password: false, passkeys: 2 })).toBe(
      "You log in with GitHub as al or 2 passkeys.",
    );
  });
});
