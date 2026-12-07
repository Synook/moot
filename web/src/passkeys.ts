// Client-side WebAuthn passkey flows (registration, passwordless signup, and
// modal/conditional login) via `navigator.credentials`, loaded on demand.
// Converts base64url challenge/ID fields between server JSON and ArrayBuffers
// and translates browser `DOMException` failures into player-facing messages.

import { api, errorText, type Me, type Passkey, type PasskeyCredential } from "./moot";

/** Encodes bytes as unpadded base64url. */
export function toBase64url(bytes: ArrayBuffer | ArrayBufferView): string {
  // Use ArrayBuffer.isView instead of instanceof so buffers from other realms work.
  const view = ArrayBuffer.isView(bytes)
    ? new Uint8Array(bytes.buffer, bytes.byteOffset, bytes.byteLength)
    : new Uint8Array(bytes);
  let binary = "";
  for (const byte of view) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** Decodes base64url (or standard base64, padded or unpadded) into an ArrayBuffer. */
export function fromBase64url(text: string): ArrayBuffer {
  const base64 = text.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(base64 + "=".repeat((4 - (base64.length % 4)) % 4));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes.buffer;
}

type Json = Record<string, unknown>;
const isRecord = (value: unknown): value is Json => typeof value === "object" && value !== null;

/** Unwraps server WebAuthn options, accepting either raw options or a `{ publicKey }` envelope. */
function unwrap(options: unknown): Json {
  if (!isRecord(options)) throw new Error("The server sent no options for the passkey.");
  return isRecord(options.publicKey) ? options.publicKey : options;
}

/** Decodes `excludeCredentials` / `allowCredentials` descriptor lists into ArrayBuffer IDs. */
function descriptors(list: unknown): PublicKeyCredentialDescriptor[] | undefined {
  if (!Array.isArray(list)) return undefined;
  return list.filter(isRecord).map((d) => ({ ...d, id: fromBase64url(String(d.id)) }) as PublicKeyCredentialDescriptor);
}

/** Decodes server JSON into `PublicKeyCredentialCreationOptions` for `navigator.credentials.create`. */
export function creationOptions(json: unknown): PublicKeyCredentialCreationOptions {
  const options = unwrap(json);
  const user = isRecord(options.user) ? options.user : {};
  const excluded = descriptors(options.excludeCredentials);
  return {
    ...options,
    challenge: fromBase64url(String(options.challenge)),
    user: { ...user, id: fromBase64url(String(user.id)) },
    ...(excluded ? { excludeCredentials: excluded } : {}),
  } as PublicKeyCredentialCreationOptions;
}

/** Decodes server JSON into `PublicKeyCredentialRequestOptions` for `navigator.credentials.get`. */
export function requestOptions(json: unknown): PublicKeyCredentialRequestOptions {
  const options = unwrap(json);
  const allowed = descriptors(options.allowCredentials);
  return {
    ...options,
    challenge: fromBase64url(String(options.challenge)),
    ...(allowed ? { allowCredentials: allowed } : {}),
  } as PublicKeyCredentialRequestOptions;
}

/** Serializes a browser `PublicKeyCredential` into base64url JSON for the server. */
export function encodeCredential(credential: PublicKeyCredential): PasskeyCredential {
  const response = credential.response as AuthenticatorResponse & Partial<AuthenticatorAttestationResponse> &
    Partial<AuthenticatorAssertionResponse>;
  const encoded: Record<string, string | string[]> = { clientDataJSON: toBase64url(response.clientDataJSON) };
  if (response.attestationObject) encoded.attestationObject = toBase64url(response.attestationObject);
  if (response.authenticatorData) encoded.authenticatorData = toBase64url(response.authenticatorData);
  if (response.signature) encoded.signature = toBase64url(response.signature);
  if (response.userHandle) encoded.userHandle = toBase64url(response.userHandle);
  const transports = typeof response.getTransports === "function" ? response.getTransports() : null;
  if (Array.isArray(transports)) encoded.transports = transports;
  const results = typeof credential.getClientExtensionResults === "function" ? credential.getClientExtensionResults() : {};
  return {
    id: credential.id,
    rawId: toBase64url(credential.rawId),
    type: credential.type,
    response: encoded,
    clientExtensionResults: { ...results } as Record<string, unknown>,
  };
}

/** Guesses a default passkey label from the browser user agent. */
export function deviceName(agent = navigator.userAgent): string {
  if (/iPhone/.test(agent)) return "iPhone";
  if (/iPad/.test(agent)) return "iPad";
  if (/Android/.test(agent)) return "Android";
  if (/CrOS/.test(agent)) return "Chromebook";
  if (/Macintosh|Mac OS X/.test(agent)) return "Mac";
  if (/Windows/.test(agent)) return "Windows";
  if (/Linux/.test(agent)) return "Linux";
  return "";
}

/** Registers a new passkey on this device for the signed-in account. */
export async function addPasskey(name: string | undefined): Promise<Passkey> {
  const { options } = await api.passkeyRegisterOptions();
  const made = await navigator.credentials.create({ publicKey: creationOptions(options) });
  if (!made) throw new DOMException("No passkey was made.", "NotAllowedError");
  return api.registerPasskey(name, encodeCredential(made as PublicKeyCredential));
}

/** Creates a new passwordless account by registering a passkey on this device. */
export async function signUpWithPasskey({
  login,
  invite,
  accept = false,
  name,
}: {
  login: string;
  invite?: string;
  accept?: boolean;
  name?: string;
}): Promise<Me> {
  const { options } = await api.passkeySignupOptions(login, invite, accept);
  const made = await navigator.credentials.create({ publicKey: creationOptions(options) });
  if (!made) throw new DOMException("No passkey was made.", "NotAllowedError");
  return api.passkeySignup(encodeCredential(made as PublicKeyCredential), name || undefined);
}

/**
 * Thrown when fetching WebAuthn login options fails before prompting the user
 * (e.g. rate limiting or network error). Wraps the underlying error in `refusal`.
 */
export class NoOptions extends Error {
  readonly refusal: unknown;

  constructor(refusal: unknown) {
    super(errorText(refusal));
    this.name = "NoOptions";
    this.refusal = refusal;
  }
}

/**
 * Authenticates with a passkey via modal prompt or conditional UI autofill
 * (`conditional: true`). Throws `NoOptions` if fetching server options fails.
 */
export async function signInWithPasskey({
  login,
  conditional = false,
  signal,
}: { login?: string; conditional?: boolean; signal?: AbortSignal } = {}): Promise<Me> {
  let options: unknown;
  try {
    ({ options } = await api.passkeyLoginOptions(conditional ? undefined : login));
  } catch (err) {
    throw new NoOptions(err);
  }
  signal?.throwIfAborted();
  const used = await navigator.credentials.get({
    publicKey: requestOptions(options),
    ...(conditional ? { mediation: "conditional" as CredentialMediationRequirement } : {}),
    ...(signal ? { signal } : {}),
  });
  if (!used) throw new DOMException("No passkey was used.", "NotAllowedError");
  return api.passkeyLogin(encodeCredential(used as PublicKeyCredential));
}

/** Returns whether `error` is an expected WebAuthn `AbortError`. */
export function aborted(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

/** Player-facing messages mapped from WebAuthn `DOMException` names. */
export const PASSKEY_REFUSALS: Readonly<Record<string, string>> = {
  NotAllowedError: "No passkey was used. It was cancelled or took too long.",
  InvalidStateError: "This device already has a passkey for your account.",
  SecurityError: "Passkeys don't work at this address.",
  NotSupportedError: "This device has no passkey this world can use.",
};

/** Formats a WebAuthn `DOMException` or server error into player-facing text. */
export function passkeyErrorText(error: unknown): string {
  if (error instanceof DOMException && Object.hasOwn(PASSKEY_REFUSALS, error.name)) return PASSKEY_REFUSALS[error.name];
  return errorText(error);
}
