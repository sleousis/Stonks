/**
 * The fields of `el` that refuse a paste. Password managers and one-time
 * codes rely on paste, and typing a secret by hand is a memory test
 * (WCAG 3.3.8, REQ-QUAL-A11Y-7).
 */
export function pasteIsBlocked(el: HTMLElement): string[] {
  const fields = [...el.querySelectorAll<HTMLInputElement>('input:not([type=checkbox])')];
  if (!fields.length) throw new Error('no field to paste into');
  return fields
    .filter((f) => !f.dispatchEvent(new Event('paste', { bubbles: true, cancelable: true })))
    .map((f) => f.id);
}
