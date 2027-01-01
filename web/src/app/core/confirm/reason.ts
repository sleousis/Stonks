/**
 * How long a reason must be (`minLength` and `maxLength` in the API): one rule
 * for every form that asks why, so no form takes a reason the server refuses.
 * An action may ask for more (an override asks for 20 characters).
 */
export const REASON_MIN = 3;
export const REASON_MAX = 500;

export function reasonLongEnough(reason: string, min = REASON_MIN): boolean {
  return reason.trim().length >= min;
}
