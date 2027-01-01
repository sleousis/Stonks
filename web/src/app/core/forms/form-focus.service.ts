import { DOCUMENT } from '@angular/common';
import type { HttpInterceptorFn } from '@angular/common/http';
import { type DestroyRef, Injectable, Injector, afterNextRender, inject } from '@angular/core';
import { tap } from 'rxjs';

import { type ApiError, toApiError } from '../http/api-error';

type Field = HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
const FIELDS = 'input:not([type="hidden"]), textarea, select';
const INVALID = '[aria-invalid="true"]';
const FOCUSABLE = 'input, textarea, select, button, a[href], [tabindex]';
const DIALOG = 'dialog, [role="dialog"], [role="alertdialog"]';
/** A save that answers later than this no longer moves the focus. */
export const FOLLOW_MS = 60_000;

interface Attempt {
  stop: () => void;
}

/**
 * Moves focus to the first failing field after a failed save
 * (REQ-UX-PAGE-11, WCAG 3.3.1).
 *
 * Works on the page's own fields, so no form needs code for it. When a form
 * is sent, the first control with `aria-invalid="true"` gets the focus, right
 * after the form's own check or when the server's answer marks one later. A
 * server refusal that names its fields (`errors` or `field` of the problem)
 * marks the matching control, when the form did not mark any itself. Typed
 * values are never touched. Someone who already clicked or typed elsewhere
 * keeps their place.
 *
 * A control matches a field by `data-field`, `name`, `formControlName`, or
 * the end of its id: `ingest-start-date` is `start_date`.
 * A panel that saves without a `<form>` calls `follow(panel)` itself.
 */
@Injectable({ providedIn: 'root' })
export class FormFocusService {
  private readonly doc = inject(DOCUMENT);
  private readonly injector = inject(Injector);
  private readonly attempts = new Map<HTMLElement, Attempt>();
  /** Controls marked here, with the value `aria-invalid` had before. */
  private readonly marked = new Map<Field, string | null>();
  /** Controls linked here to the sentence that says what is wrong. */
  private readonly described = new Map<Field, string>();

  /** Follow every form until `destroyRef` goes (the shell's lifetime). */
  watch(destroyRef: DestroyRef): void {
    const onSubmit = (event: Event) => {
      if (event.target instanceof HTMLFormElement) this.follow(event.target);
    };
    const onEdit = (event: Event) => this.unmark(event.target as Field);
    this.doc.addEventListener('submit', onSubmit, { capture: true });
    this.doc.addEventListener('input', onEdit, { capture: true });
    this.doc.addEventListener('change', onEdit, { capture: true });
    destroyRef.onDestroy(() => {
      this.doc.removeEventListener('submit', onSubmit, { capture: true });
      this.doc.removeEventListener('input', onEdit, { capture: true });
      this.doc.removeEventListener('change', onEdit, { capture: true });
      for (const attempt of [...this.attempts.values()]) attempt.stop();
    });
  }

  /** A save just started in `group`: focus its first failing field once there is one. */
  follow(group: HTMLElement): void {
    this.attempts.get(group)?.stop();
    for (const el of new Set([...this.marked.keys(), ...this.described.keys()]))
      if (group.contains(el)) this.unmark(el);

    const check = () => {
      if (!group.isConnected || focusFirstInvalid(group)) stop();
    };
    // The person moved on. The code prompt over a form is part of its save.
    const onUser = (event: Event) => {
      const target = event.target;
      const dialog = target instanceof Element ? target.closest(DIALOG) : null;
      if (!dialog || dialog.contains(group)) stop();
    };
    const marks = new MutationObserver(check);
    const timer = setTimeout(() => stop(), FOLLOW_MS);
    const stop = () => {
      marks.disconnect();
      clearTimeout(timer);
      this.doc.removeEventListener('pointerdown', onUser, { capture: true });
      this.doc.removeEventListener('keydown', onUser, { capture: true });
      if (this.attempts.get(group) === attempt) this.attempts.delete(group);
    };
    const attempt: Attempt = { stop };
    this.attempts.set(group, attempt);
    this.doc.addEventListener('pointerdown', onUser, { capture: true });
    this.doc.addEventListener('keydown', onUser, { capture: true });
    afterNextRender(
      () => {
        if (this.attempts.get(group) !== attempt) return;
        marks.observe(group, {
          attributeFilter: ['aria-invalid'],
          childList: true,
          subtree: true,
        });
        check();
      },
      { injector: this.injector },
    );
  }

  /** A write was refused: mark the fields it names in the forms that wait for an answer. */
  refused(err: ApiError): void {
    const fields = namedFields(err);
    if (!fields.length || !this.attempts.size) return;
    const groups = [...this.attempts.keys()];
    // After the form's own handling, so its own marks win.
    afterNextRender(
      () => {
        for (const group of groups) {
          if (!this.attempts.has(group) || group.querySelector(INVALID)) continue;
          for (const el of matchingFields(group, fields)) {
            this.mark(el);
          }
        }
      },
      { injector: this.injector },
    );
  }

  /**
   * A form's own check failed on the control with this id: mark it until it
   * is changed, and put the focus there. For a form that shows one sentence
   * instead of a message per field. `messageId` is that sentence: it is linked
   * to the control as long as the mark stands, so a screen reader reads why
   * (WCAG 3.3.1).
   */
  fail(id: string, messageId?: string): void {
    afterNextRender(
      () => {
        const el = this.doc.getElementById(id) as Field | null;
        if (!el) return;
        this.mark(el);
        if (messageId) this.describe(el, messageId);
        focusControl(el);
      },
      { injector: this.injector },
    );
  }

  private mark(el: Field): void {
    const before = el.getAttribute('aria-invalid');
    if (before === 'true') return;
    this.marked.set(el, before);
    el.setAttribute('aria-invalid', 'true');
  }

  private describe(el: Field, messageId: string): void {
    const ids = describedBy(el);
    if (ids.includes(messageId)) return;
    this.described.set(el, messageId);
    el.setAttribute('aria-describedby', [messageId, ...ids].join(' '));
  }

  /** Back to what it was: the person changed the field, or sent the form again. */
  private unmark(el: Field): void {
    const messageId = this.described.get(el);
    if (messageId) {
      this.described.delete(el);
      const ids = describedBy(el).filter((id) => id !== messageId);
      if (ids.length) el.setAttribute('aria-describedby', ids.join(' '));
      else el.removeAttribute('aria-describedby');
    }
    const before = this.marked.get(el);
    if (before === undefined) return;
    this.marked.delete(el);
    if (before === null) el.removeAttribute('aria-invalid');
    else el.setAttribute('aria-invalid', before);
  }
}

/** Tells the form that waits which fields a refused write named. Sees the final answer, after a retry. */
export const formErrorsInterceptor: HttpInterceptorFn = (req, next) => {
  if (req.method === 'GET') return next(req);
  const focus = inject(FormFocusService);
  return next(req).pipe(tap({ error: (err: unknown) => focus.refused(toApiError(err)) }));
};

const describedBy = (el: Element): string[] =>
  (el.getAttribute('aria-describedby') ?? '').split(/\s+/).filter(Boolean);

/** The fields a refusal names, as their last word path: `tickers.0` is `tickers`. */
function namedFields(err: ApiError): string[] {
  const named = err.problem['field'];
  const all = err.fieldErrors.map((f) => f.field);
  if (typeof named === 'string') all.push(named);
  return all
    .map((f) =>
      f
        .split('.')
        .filter((p) => p && !/^\d+$/.test(p))
        .pop(),
    )
    .filter((f): f is string => !!f && f !== 'request')
    .map(plain);
}

/** "startDate", "start_date" and "start-date" are one name. */
function plain(name: string): string {
  return name
    .replace(/([a-z])([A-Z])/g, '$1-$2')
    .replace(/[^A-Za-z0-9]+/g, '-')
    .toLowerCase();
}

function matchingFields(group: HTMLElement, fields: readonly string[]): Field[] {
  const all = [...group.querySelectorAll<Field>(FIELDS)].filter((el) => !el.disabled);
  return all.filter((el) => {
    const names = [
      el.getAttribute('data-field'),
      el.name,
      el.getAttribute('formcontrolname'),
      el.id,
    ].flatMap((n) => (n ? [plain(n)] : []));
    const id = plain(el.id);
    return fields.some((f) => names.includes(f) || id.endsWith(`-${f}`));
  });
}

/** Focus the first failing control of `group` that can take it. */
export function focusFirstInvalid(group: HTMLElement): boolean {
  for (const el of group.querySelectorAll<HTMLElement>(INVALID)) {
    const target = el.matches(FOCUSABLE) ? el : el.querySelector<HTMLElement>(FOCUSABLE);
    if (target && focusControl(target)) return true;
  }
  return false;
}

/** Focus one control, opening every closed section around it. False when it cannot take focus. */
function focusControl(el: HTMLElement): boolean {
  if ((el as Field).disabled) return false;
  let box = el.closest('details');
  while (box) {
    box.open = true;
    box = box.parentElement?.closest('details') ?? null;
  }
  el.focus();
  return el.ownerDocument.activeElement === el;
}
