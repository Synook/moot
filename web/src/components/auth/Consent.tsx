// Sign-up age and terms consent checkbox (`GET /api/auth`'s `consent`). Avoids
// HTML `required` so the Login form's Log in button can submit without ticking it.

import type { ChangeEvent, Ref } from "react";
import { TERMS_PATH, type Consent } from "../../moot";
import styles from "./Login.module.css";

/** Build the age requirement phrase and terms flag for the consent label. */
function says(consent: Consent): { age: string | null; terms: boolean } {
  return { age: consent.min_age > 0 ? `I am at least ${consent.min_age}` : null, terms: consent.terms };
}

/** Validation message shown when a player tries to sign up without ticking consent. */
export function consentRefusal(consent: Consent): string {
  const { age, terms } = says(consent);
  const must = [age && `be at least ${consent.min_age}`, terms && "accept the terms"].filter(Boolean).join(" and ");
  return `Tick the box to sign up. You must ${must}.`;
}

/** Link to the terms page opening in a new tab so in-progress form fields stay intact. */
export function TermsLink({ children = "terms", className = "link" }: { children?: string; className?: string }) {
  return (
    <a className={className} href={TERMS_PATH} target="_blank" rel="noopener">
      {children}
    </a>
  );
}

interface Props {
  consent: Consent;
  checked: boolean;
  onChange: (checked: boolean) => void;
  inputRef?: Ref<HTMLInputElement>;
}

/** Required sign-up checkbox for minimum age and/or terms acceptance. */
export function ConsentCheck({ consent, checked, onChange, inputRef }: Props) {
  const { age, terms } = says(consent);
  return (
    <label className={styles.consent}>
      <input
        ref={inputRef}
        type="checkbox"
        aria-required="true"
        checked={checked}
        onChange={(e: ChangeEvent<HTMLInputElement>) => onChange(e.target.checked)}
      />
      <span>
        {age}
        {age && terms && " and "}
        {terms && (
          <>
            {age ? "accept the " : "I accept the "}
            <TermsLink />
          </>
        )}
      </span>
    </label>
  );
}
