import { DOCUMENT } from '@angular/common';
import {
  type AfterRenderRef,
  DestroyRef,
  Injectable,
  Injector,
  afterNextRender,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router } from '@angular/router';
import { filter } from 'rxjs';

import { SessionService } from '../auth/session.service';
import { t } from '../i18n/translate';
import { ToastService } from '../notify/toast.service';
import { readStored, writeStored } from '../storage/stored';
import {
  KEPT_FORM,
  KEPT_FORM_KEY,
  type KeptField,
  type KeptForm,
  forgetKeptForm,
} from './kept-form';

/** Typed text older than this is not put back: the prices and the plan moved on. */
export const KEPT_FORM_MAX_AGE_MS = 12 * 3_600_000;
/** How long to wait for a field before saying that some text is still kept. */
export const RESTORE_GRACE_MS = 3_000;

type Field = HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
const FIELDS = 'input, textarea, select';
/** Never stored, whatever was typed: files, and anything that may be a secret. */
const SKIP_TYPES = new Set(['password', 'file', 'hidden', 'submit', 'button', 'reset', 'image']);
const SECRET = /passw|secret|token|api.?key|one-time-code|recovery|otp|mfa|cc-|\bcode\b/i;

/**
 * Keeps a half-filled form when the session ends (REQ-ACCT-SESS-13).
 *
 * The moment a session ends (idle, its longest age, signed out elsewhere,
 * the account disabled), what the person typed on the page is put aside in
 * this tab's storage, the sign-in page says so, and after the same person
 * signed in and is back on the page it is typed back into the same fields.
 * Nothing is sent: they still press the button. Choices that are not typed
 * text or a native field (ticker chips, segmented buttons) are not kept, and
 * the message says to pick them again. Text for a form that has to
 * be opened first (a sheet) waits until it is.
 *
 * Works on the page's own fields, so no form needs code for it. A field is
 * known by its id, else its name. Passwords, codes, keys and files are
 * never kept, nor anything in a `data-no-keep` element; another person, an
 * own Sign out or 12 hours drop it.
 */
@Injectable({ providedIn: 'root' })
export class FormKeeperService {
  private readonly doc = inject(DOCUMENT);
  private readonly injector = inject(Injector);
  private readonly router = inject(Router);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
  /** Fields the person changed since they were drawn. */
  private edited = new Set<Field>();
  private readonly pendingSignal = signal(read());
  private stop: (() => void) | null = null;
  /** Typing back must not count as the person's own edit. */
  private restoring = false;

  /** Something typed is kept for after sign-in. */
  readonly pending = this.pendingSignal.asReadonly();

  /** Follow edits and page changes until `destroyRef` goes (the shell's lifetime). */
  watch(destroyRef: DestroyRef): void {
    const onEdit = (event: Event) => {
      const el = event.target;
      if (!this.restoring && isField(el) && keepable(el)) this.edited.add(el);
    };
    this.doc.addEventListener('input', onEdit, { capture: true });
    this.doc.addEventListener('change', onEdit, { capture: true });
    destroyRef.onDestroy(() => {
      this.doc.removeEventListener('input', onEdit, { capture: true });
      this.doc.removeEventListener('change', onEdit, { capture: true });
      this.stop?.();
    });
    this.router.events
      .pipe(
        filter((e) => e instanceof NavigationEnd),
        takeUntilDestroyed(destroyRef),
      )
      .subscribe(() => {
        this.stop?.();
        this.restore();
      });
  }

  /** The session just ended, with the page still there: put aside what `userId` typed. */
  keep(userId = this.session.me()?.user_id): void {
    const typed = [...this.edited].filter((el) => el.isConnected);
    this.edited = new Set();
    if (!userId || !typed.length) return;
    const all = [...this.doc.querySelectorAll<Field>(FIELDS)];
    const fields: KeptField[] = [];
    for (const el of typed) {
      const key = fieldKey(el, all);
      if (!key) continue;
      const box = isBox(el);
      if (box ? el.type === 'radio' && !el.checked : !el.value) continue;
      fields.push({ key, value: el.value, ...(box ? { checked: el.checked } : {}) });
    }
    if (!fields.length) return;
    this.save({ userId, path: pathOf(this.router.url), at: Date.now(), fields });
  }

  private save(form: KeptForm | null): void {
    this.pendingSignal.set(form);
    if (form) writeStored(KEPT_FORM_KEY, form, KEPT_FORM, 'session');
    else forgetKeptForm();
  }

  /** Back on the page, signed in: type it in again as the fields appear. */
  private restore(): void {
    const form = this.pendingSignal();
    const me = this.session.me();
    if (!form || !me) return;
    if (me.user_id !== form.userId || Date.now() - form.at > KEPT_FORM_MAX_AGE_MS) {
      this.save(null);
      return;
    }
    if (pathOf(this.router.url) !== form.path) return;

    const left = new Map(form.fields.map((f) => [f.key, f]));
    let changed = false;
    let told = false;
    const put = () => {
      const all = [...this.doc.querySelectorAll<Field>(FIELDS)];
      for (const el of all) {
        const key = fieldKey(el, all);
        const kept = key ? left.get(key) : undefined;
        if (!kept || !keepable(el)) continue;
        const done = this.type(el, kept);
        if (done === 'not yet') continue;
        left.delete(key!);
        if (done === 'typed') changed = true;
      }
      if (left.size) return;
      this.stop?.();
      this.save(null);
      if (changed && !told) {
        this.toasts.info(
          t(
            'You were signed out before you finished. Check the form, pick any ticker or option again, then send it yourself.',
          ),
          t('What you typed is back'),
        );
      }
    };
    const watcher = new MutationObserver(put);
    const grace = setTimeout(() => {
      // Still waiting for a field: part of the form is closed, or gone.
      told = true;
      this.toasts.info(
        t(
          'You were signed out before this page saved what you typed. Open the same form again and your text comes back.',
        ),
        t('Not everything you typed is back yet'),
      );
    }, RESTORE_GRACE_MS);
    let first: AfterRenderRef | null = null;
    this.stop = () => {
      first?.destroy();
      watcher.disconnect();
      clearTimeout(grace);
      this.stop = null;
    };
    // Only once the page is drawn: before that its form is not connected to
    // the fields yet, and would write its empty start over the text.
    first = afterNextRender(
      () => {
        watcher.observe(this.doc.body, { childList: true, subtree: true });
        put();
      },
      { injector: this.injector },
    );
  }

  /**
   * Put one kept value in its field, as if typed. `not yet` while the field
   * cannot take it. i18n-ok: the answers are states, nobody reads them.
   */
  private type(el: Field, kept: KeptField): 'typed' | 'same' | 'not yet' {
    if (isBox(el) ? el.checked === !!kept.checked : el.value === kept.value) return 'same';
    if (el.disabled) return 'not yet';
    if (el instanceof HTMLSelectElement && ![...el.options].some((o) => o.value === kept.value)) {
      return 'not yet'; // its choices are still loading
    }
    this.restoring = true;
    try {
      if (isBox(el)) {
        el.click();
      } else {
        el.value = kept.value;
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
      }
    } finally {
      this.restoring = false;
    }
    this.edited.add(el);
    return 'typed';
  }
}

function read(): KeptForm | null {
  return readStored(KEPT_FORM_KEY, KEPT_FORM, null, 'session');
}

function pathOf(url: string): string {
  return url.split(/[?#]/)[0];
}

function isField(el: unknown): el is Field {
  return el instanceof Element && el.matches(FIELDS);
}

function isBox(el: Field): el is HTMLInputElement {
  return el instanceof HTMLInputElement && (el.type === 'checkbox' || el.type === 'radio');
}

function keepable(el: Field): boolean {
  if (SKIP_TYPES.has(el.type)) return false;
  if (SECRET.test(`${el.id} ${el.name} ${el.getAttribute('autocomplete') ?? ''}`)) return false;
  return !el.closest('[data-no-keep]');
}

/** The field's id, else its name; with its place among fields of the same name. */
function fieldKey(el: Field, all: readonly Field[]): string | null {
  if (isBox(el) && el.type === 'radio') return el.name ? `${el.name}=${el.value}` : el.id || null;
  if (el.id) return `#${el.id}`;
  const name = el.name || el.getAttribute('formcontrolname') || el.getAttribute('aria-label');
  if (!name) return null;
  const same = all.filter(
    (o) =>
      !o.id &&
      (o.name || o.getAttribute('formcontrolname') || o.getAttribute('aria-label')) === name,
  );
  return `${name}:${same.indexOf(el)}`;
}
