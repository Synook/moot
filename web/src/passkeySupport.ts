// Lightweight WebAuthn feature detection loaded eagerly before showing passkey UI.
// Full passkey flows live in `passkeys.ts` and are loaded on demand.

/** Returns whether this browser supports WebAuthn passkeys. */
export function passkeysSupported(): boolean {
  return typeof window.PublicKeyCredential === "function" && typeof navigator.credentials?.get === "function";
}

/** Returns whether the browser supports conditional UI passkey autofill. */
export async function conditionalAvailable(): Promise<boolean> {
  if (!passkeysSupported()) return false;
  const ask = (window.PublicKeyCredential as { isConditionalMediationAvailable?: () => Promise<boolean> })
    .isConditionalMediationAvailable;
  try {
    return typeof ask === "function" ? (await ask.call(window.PublicKeyCredential)) === true : false;
  } catch {
    return false;
  }
}
