import { afterEach, describe, expect, it } from "vitest";
import {
  GIVE_CURRENT,
  MOCK_INVITE,
  MOCK_PASSWORD,
  MOCK_VERSION,
  MOCK_WORLD,
  REMOVE_LAST,
  SET_PASSWORD_FIRST,
  WRONG_CURRENT,
} from "./mock/server";
import { api, ApiError, oidcLoginPath } from "./moot";
import { forgetArrival, readArrival } from "./signin";
import { mockServer, openAt, sent } from "./test/helpers";

afterEach(() => openAt("/"));

describe("readArrival", () => {
  it("reads what the provider's sign-in came back with", () => {
    expect(readArrival("")).toBeNull();
    expect(readArrival("?invite=abc")).toBeNull();
    expect(readArrival("?linked=1")).toEqual({ kind: "linked" });
    expect(readArrival("?signup=oidc")).toEqual({ kind: "signup" });
    expect(readArrival("?error=rate-limited")).toEqual({ kind: "error", error: "rate-limited", invite: null });
    expect(readArrival("?error=disabled")).toEqual({ kind: "error", error: "disabled", invite: null });
    expect(readArrival("?error=invite&invite=%20abc%20")).toEqual({ kind: "error", error: "invite", invite: "abc" });
    expect(readArrival("?error=oidc&invite=abc")).toEqual({ kind: "error", error: "oidc", invite: null });
    expect(readArrival("?error=<b>new</b>")).toEqual({ kind: "error", error: "oidc", invite: null });
  });

  it("is taken out of the address, with a refused invitation's code, and nothing else", () => {
    openAt("/?error=invite&invite=abc&other=1#here");
    forgetArrival(readArrival());
    expect(location.search + location.hash).toBe("?other=1#here");
    openAt("/?linked=1&invite=abc");
    forgetArrival(readArrival());
    expect(location.search).toBe("?invite=abc");
  });
});

describe("api, signing in", () => {
  it("starts at the provider's paths, with an invitation or to link", () => {
    expect(oidcLoginPath()).toBe("/auth/oidc/login");
    expect(oidcLoginPath({ invite: "a b&c" })).toBe("/auth/oidc/login?invite=a+b%26c");
    expect(oidcLoginPath({ link: true })).toBe("/auth/oidc/login?link=1");
  });

  it("signs in and up through the provider at the contract's paths", async () => {
    const server = mockServer({ provider: "Keycloak" });
    expect(await api.auth()).toEqual({
      world: MOCK_WORLD,
      password: true,
      oidc: { name: "Keycloak" },
      signup: true,
      consent: null,
      version: MOCK_VERSION,
      passkeys: true,
      password_rules: { min_length: 10, classes: 0 },
    });
    await expect(api.pendingSignup()).rejects.toMatchObject({ status: 404 });
    server.signInWithProvider({ subject: "r-1", username: "Robin Hood" }, { invite: MOCK_INVITE });
    expect(await api.pendingSignup()).toMatchObject({
      provider: "Keycloak",
      username: "Robin Hood",
      login: "RobinHood",
      invite: MOCK_INVITE,
    });
    expect(await api.completeSignup("Robin")).toMatchObject({ login: "robin", name: "Robin" });
    expect(await api.me()).toMatchObject({
      identity: { provider: "Keycloak", username: "Robin Hood" },
      has_password: false,
    });

    const refused = await api.unlinkIdentity().catch((e: unknown) => e);
    expect(refused).toBeInstanceOf(ApiError);
    expect(refused).toMatchObject({ status: 409, message: SET_PASSWORD_FIRST });
    await api.setPassword("a long password");
    await api.setPassword("a longer password", "a long password");
    await api.unlinkIdentity();
    expect(await api.me()).toMatchObject({ identity: null, has_password: true });
    expect(
      server.requests.filter((r) => r.path.startsWith("/api/account/")).map((r) => [r.method, r.path, r.body]),
    ).toEqual([
      ["DELETE", "/api/account/identity", undefined],
      ["PUT", "/api/account/password", { password: "a long password" }],
      ["PUT", "/api/account/password", { password: "a longer password", current: "a long password" }],
      ["DELETE", "/api/account/identity", undefined],
    ]);
    expect(sent(server, "POST", "/api/signup/oidc").map((r) => r.body)).toEqual([{ login: "Robin" }]);
  });

  it("takes the password away, with the current one, where the provider signs in too, as the server does", async () => {
    const server = mockServer({ loggedIn: "alice", provider: "Keycloak" });
    const put = (body: unknown) => server.handle("PUT", new URL("http://mock/api/account/password"), body);
    expect(put({ password: null })).toEqual([400, { error: GIVE_CURRENT }]);
    expect(put({ password: 8, current: MOCK_PASSWORD })).toEqual([
      400,
      { error: "Give the new password, or null for none." },
    ]);
    await expect(api.removePassword("not it")).rejects.toMatchObject({ status: 403, message: WRONG_CURRENT });
    // Reject removing the password when no passkey or OIDC identity is linked.
    await expect(api.removePassword(MOCK_PASSWORD)).rejects.toMatchObject({ status: 409, message: REMOVE_LAST });
    expect(await api.me()).toMatchObject({ has_password: true });

    server.signInWithProvider({ subject: "alice-1", username: "alice" }, { link: true });
    await expect(api.removePassword(MOCK_PASSWORD)).resolves.toBeUndefined();
    expect(await api.me()).toMatchObject({
      identity: { provider: "Keycloak", username: "alice" },
      has_password: false,
    });
    await expect(api.removePassword(MOCK_PASSWORD)).resolves.toBeUndefined(); // Already passwordless: idempotent 204.
    expect(sent(server, "PUT", "/api/account/password").map((r) => r.body)).toEqual([
      { password: null, current: "not it" },
      { password: null, current: MOCK_PASSWORD },
      { password: null, current: MOCK_PASSWORD },
      { password: null, current: MOCK_PASSWORD },
    ]);

    // Re-adding a password requires no current password.
    await api.setPassword("a long password");
    expect(await api.me()).toMatchObject({ has_password: true });
  });

  it("refuses a password sign-up where the world makes accounts only through the provider", async () => {
    mockServer({ provider: "Keycloak", oidcOnly: true });
    expect(await api.auth()).toMatchObject({ password: false });
    await expect(api.signup("Bob", "a long password")).rejects.toMatchObject({
      status: 403,
      message: "This world has no password accounts. Sign up with Keycloak.",
    });
  });
});
