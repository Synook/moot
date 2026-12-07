// Unit tests for WebAuthn base64url encoding, option decoding, credential
// serialization, device naming, and browser error formatting.

import { describe, expect, it } from "vitest";
import {
  creationOptions,
  deviceName,
  encodeCredential,
  fromBase64url,
  PASSKEY_REFUSALS,
  passkeyErrorText,
  requestOptions,
  toBase64url,
} from "./passkeys";

const bytes = (...values: number[]) => new Uint8Array(values);
const asBytes = (buffer: BufferSource) =>
  Array.from(ArrayBuffer.isView(buffer) ? new Uint8Array(buffer.buffer) : new Uint8Array(buffer));

describe("base64url", () => {
  it("encodes bytes without padding, with - and _ for + and /", () => {
    expect(toBase64url(bytes())).toBe("");
    expect(toBase64url(bytes(0xfb, 0xff))).toBe("-_8");
    expect(toBase64url(bytes(0xfb, 0xff).buffer)).toBe("-_8");
    expect(toBase64url(new TextEncoder().encode("Moot!"))).toBe("TW9vdCE");
    // Respects byteOffset and byteLength on sliced TypedArray views.
    expect(toBase64url(new Uint8Array(bytes(1, 0xfb, 0xff, 2).buffer, 1, 2))).toBe("-_8");
  });

  it("decodes it, padded or not, into an ArrayBuffer of the bytes it stands for", () => {
    expect(fromBase64url("-_8")).toBeInstanceOf(ArrayBuffer);
    expect(asBytes(fromBase64url("-_8"))).toEqual([0xfb, 0xff]);
    expect(asBytes(fromBase64url("-_8="))).toEqual([0xfb, 0xff]);
    expect(new TextDecoder().decode(fromBase64url("TW9vdCE"))).toBe("Moot!");
    const random = crypto.getRandomValues(new Uint8Array(33));
    expect(asBytes(fromBase64url(toBase64url(random)))).toEqual(Array.from(random));
  });
});

describe("the server's options", () => {
  it("to make a passkey: the challenge, the user's id and those to exclude, decoded; the rest as they came", () => {
    const options = creationOptions({
      challenge: "AQID",
      rp: { name: "The First Room" },
      user: { id: "OA", name: "alice", displayName: "Alice" },
      pubKeyCredParams: [{ type: "public-key", alg: -7 }],
      excludeCredentials: [{ type: "public-key", id: "-_8", transports: ["internal"] }],
      authenticatorSelection: { residentKey: "required" },
    });
    expect(asBytes(options.challenge)).toEqual([1, 2, 3]);
    expect(asBytes(options.user.id)).toEqual([0x38]);
    expect(options.user).toMatchObject({ name: "alice", displayName: "Alice" });
    expect(options.excludeCredentials!.map((c) => [c.type, asBytes(c.id), c.transports])).toEqual([
      ["public-key", [0xfb, 0xff], ["internal"]],
    ]);
    expect(options.rp).toEqual({ name: "The First Room" });
    expect(options.authenticatorSelection).toEqual({ residentKey: "required" });
    // Accepts options wrapped in a `publicKey` envelope.
    expect(asBytes(creationOptions({ publicKey: { challenge: "AQID", user: { id: "OA" } } }).challenge)).toEqual([1, 2, 3]);
  });

  it("to sign in: the challenge and those allowed, decoded; none allowed is any the browser offers", () => {
    const options = requestOptions({
      challenge: "AQID",
      allowCredentials: [{ type: "public-key", id: "-_8" }],
      userVerification: "preferred",
    });
    expect(asBytes(options.challenge)).toEqual([1, 2, 3]);
    expect(options.allowCredentials!.map((c) => asBytes(c.id))).toEqual([[0xfb, 0xff]]);
    expect(options.userVerification).toBe("preferred");
    expect(requestOptions({ challenge: "AQID" })).not.toHaveProperty("allowCredentials");
    expect(() => requestOptions(null)).toThrow(/no options/);
  });
});

describe("the credential, for the server", () => {
  const data = (text: string) => new TextEncoder().encode(text).buffer;

  it("made: its raw id, client data, attestation object and transports, base64url", () => {
    const made = {
      id: "-_8",
      rawId: bytes(0xfb, 0xff).buffer,
      type: "public-key",
      response: { clientDataJSON: data("{}"), attestationObject: bytes(1, 2).buffer, getTransports: () => ["internal"] },
      getClientExtensionResults: () => ({ credProps: { rk: true } }),
    } as unknown as PublicKeyCredential;
    expect(encodeCredential(made)).toEqual({
      id: "-_8",
      rawId: "-_8",
      type: "public-key",
      response: { clientDataJSON: "e30", attestationObject: "AQI", transports: ["internal"] },
      clientExtensionResults: { credProps: { rk: true } },
    });
  });

  it("used: its authenticator data, signature and user handle, where it has one", () => {
    const used = (userHandle: ArrayBuffer | null) =>
      ({
        id: "AQ",
        rawId: bytes(1).buffer,
        type: "public-key",
        response: { clientDataJSON: data("{}"), authenticatorData: bytes(2).buffer, signature: bytes(3).buffer, userHandle },
        getClientExtensionResults: () => ({}),
      }) as unknown as PublicKeyCredential;
    expect(encodeCredential(used(bytes(0x38).buffer)).response).toEqual({
      clientDataJSON: "e30",
      authenticatorData: "Ag",
      signature: "Aw",
      userHandle: "OA",
    });
    expect(encodeCredential(used(null)).response).not.toHaveProperty("userHandle");
  });
});

describe("passkeys, in words", () => {
  it("names this device for a passkey, roughly", () => {
    expect(deviceName("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)")).toBe("iPhone");
    expect(deviceName("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5)")).toBe("Mac");
    expect(deviceName("Mozilla/5.0 (Linux; Android 15; Pixel 9)")).toBe("Android");
    expect(deviceName("Mozilla/5.0 (Windows NT 10.0; Win64; x64)")).toBe("Windows");
    expect(deviceName("Mozilla/5.0 (X11; CrOS x86_64 16002.0.0)")).toBe("Chromebook");
    expect(deviceName("Mozilla/5.0 (X11; Linux x86_64)")).toBe("Linux");
    expect(deviceName("curl/8")).toBe("");
  });

  it("says what went wrong as the browser means it, plainly, or as the server said", () => {
    expect(passkeyErrorText(new DOMException("x", "NotAllowedError"))).toBe("No passkey was used. It was cancelled or took too long.");
    expect(passkeyErrorText(new DOMException("x", "InvalidStateError"))).toBe(
      "This device already has a passkey for your account.",
    );
    expect(passkeyErrorText(new DOMException("x", "SecurityError"))).toBe(PASSKEY_REFUSALS.SecurityError);
    expect(passkeyErrorText(new DOMException("x", "NotSupportedError"))).toBe(PASSKEY_REFUSALS.NotSupportedError);
    // Browser refusal messages must be concise statements without colons or semicolons.
    expect(Object.values(PASSKEY_REFUSALS).filter((text) => /[:;]/.test(text))).toEqual([]);
    expect(passkeyErrorText(new Error("That passkey is not one this world knows."))).toBe(
      "That passkey is not one this world knows.",
    );
  });
});
