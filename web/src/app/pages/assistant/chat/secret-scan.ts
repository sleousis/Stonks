import { msg } from '../../../core/i18n/translate';

/**
 * Text that looks like a secret (CHAT-SAFE-19). The composer asks C-WARN-1
 * before such a message is sent. Returns the kind in words, or null.
 */
const PATTERNS: { kind: string; re: RegExp }[] = [
  {
    kind: msg('a TOTP seed'),
    re: /otpauth:\/\/|\b(?:totp|2fa|mfa)\s*(?:seed|secret|key)?\s*[:=]?\s*[A-Z2-7]{16,}\b/i,
  },
  {
    kind: msg('an API key'),
    re: /\b(?:sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{30,})\b|\b(?:api[_-]?key|token|secret)\s*[:=]\s*\S{12,}/i,
  },
  { kind: msg('a password'), re: /\b(?:password|passwd|pwd|passwort)\s*(?:is|[:=])\s*\S{4,}/i },
  { kind: msg('an IBAN'), re: /\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,4})?\b/ },
];

export function secretKind(text: string): string | null {
  for (const p of PATTERNS) {
    if (p.re.test(text)) {
      if (p.kind === 'an IBAN' && !ibanValid(text.match(p.re)![0])) continue;
      return p.kind;
    }
  }
  return null;
}

/** ISO 13616 mod-97 check, so order numbers are not mistaken for IBANs. */
export function ibanValid(raw: string): boolean {
  const s = raw.replace(/\s+/g, '').toUpperCase();
  if (s.length < 15 || s.length > 34) return false;
  const moved = s.slice(4) + s.slice(0, 4);
  let rem = 0;
  for (const ch of moved) {
    const v = /\d/.test(ch) ? ch : String(ch.charCodeAt(0) - 55);
    for (const d of v) rem = (rem * 10 + Number(d)) % 97;
  }
  return rem === 1;
}
