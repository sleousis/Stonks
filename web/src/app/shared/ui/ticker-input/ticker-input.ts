import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type ElementRef,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
  viewChild,
} from '@angular/core';

import type { InstrumentView } from '../../../api/models';
import { type InstrumentAssetClass, SearchService } from '../../../api/search.service';
import { WatchlistsService } from '../../../api/watchlists.service';
import { SessionService } from '../../../core/auth/session.service';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { mapSettledLimit } from '../../../core/http/map-limit';
import { WatchlistContextService } from '../../../core/watchlists/watchlist-context.service';
import { type PickedTickers, TickerSourcePicker } from './ticker-source-picker';
import {
  countLabel,
  looksLikeList,
  mergeMessage,
  mergeTickers,
  pickMatch,
  splitTickers,
  takeTyped,
} from './ticker-parse';
import { BusyButton } from '../busy-button';

/** Suggestions asked for while typing. */
export const SUGGEST_LIMIT = 8;
/** Wait after the last key before searching. */
export const SUGGEST_DEBOUNCE_MS = 150;
/** Chips shown before the rest collapse behind "Show all". */
export const CHIP_LIMIT = 24;
/** Lookups in flight at once when a pasted list is checked. */
const RESOLVE_CONCURRENCY = 6;
/** Results read per lookup: the exact code is usually first, but not always alone. */
const RESOLVE_LIMIT = 10;

type SaveMode = 'new' | 'existing';

/**
 * The one ticker field of the console. The value is a list of canonical ids
 * (AAPL.US). Type for ranked suggestions, paste or type a list ("aapl, msft
 * nvda"), add a whole list, index or universe with "Add a list or index", and save the
 * field as a list of your own with "Save as list".
 *
 *   <app-ticker-input [tickers]="value()" (tickersChange)="value.set($event)"
 *                     label="Tickers" idPrefix="lab" [assetClass]="'equity'" />
 *
 * `single` takes one ticker (the value has 0 or 1 ids) and hides the list
 * actions. Typed codes that match no instrument stay as flagged chips (never
 * dropped silently) and are not part of the value; `unresolvedChange`
 * reports them so a form can hold its submit.
 */
@Component({
  selector: 'app-ticker-input',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TickerSourcePicker, TranslatePipe],
  styleUrl: './ticker-input.scss',
  host: { '[class.has-error]': '!!error()' },
  template: `
    <div class="field ti">
      <div class="ti-label-row">
        <label [id]="ids().label" [for]="ids().input">{{ label() | t }}</label>
        @if (!single() && value().length) {
          <span class="ti-count num" aria-hidden="true">{{ value().length }}</span>
        }
      </div>

      @if (chips().length || unknown().length) {
        <ul class="ti-chips" [attr.aria-label]="'{name} added' | t: { name: label() | t }">
          @for (t of chips(); track t) {
            <li class="ti-chip">
              <span class="ti-chip-id">{{ t }}</span>
              <button
                type="button"
                class="ti-chip-x"
                [attr.aria-label]="'Remove {ticker}' | t: { ticker: t }"
                [disabled]="disabled()"
                (click)="remove(t)"
              >
                <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
                  <path d="M3 3l6 6M9 3l-6 6" stroke="currentColor" stroke-width="1.5" />
                </svg>
              </button>
            </li>
          }
          @if (hiddenCount() > 0) {
            <li class="ti-more">
              <button type="button" class="btn btn-link" (click)="showAll.set(true)">
                <span class="num">+{{ hiddenCount() }}</span> {{ 'more. Show all' | t }}
              </button>
            </li>
          }
          @for (t of unknown(); track t) {
            <li class="ti-chip ti-chip-unknown">
              <span class="ti-chip-id">{{ t }}</span>
              <span class="visually-hidden">{{ 'not found' | t }}</span>
              <button
                type="button"
                class="ti-chip-x"
                [attr.aria-label]="'Remove {ticker}, not found' | t: { ticker: t }"
                (click)="dropUnknown(t)"
              >
                <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
                  <path d="M3 3l6 6M9 3l-6 6" stroke="currentColor" stroke-width="1.5" />
                </svg>
              </button>
            </li>
          }
        </ul>
      }
      @if (unknown().length) {
        <p class="ti-unknown-note">
          {{
            unknown().length === 1
              ? ('No instrument matches {what}. Fix the spelling or remove it.'
                | t: { what: unknown()[0] })
              : ('No instrument matches {what}. Fix the spelling or remove them.'
                | t: { what: countLabel(unknown().length, 'code') })
          }}
        </p>
      }

      <div
        class="ti-combo"
        [class.ti-sheet]="focused()"
        (focusin)="focused.set(true)"
        (focusout)="onFocusOut($event)"
        tabindex="-1"
      >
        <div class="ti-sheet-head">
          <span class="ti-sheet-title">{{ label() | t }}</span>
          <button type="button" class="btn btn-compact" (click)="done()">{{ 'Done' | t }}</button>
        </div>
        <input
          #field
          class="input ti-input"
          type="text"
          role="combobox"
          autocomplete="off"
          autocapitalize="characters"
          spellcheck="false"
          aria-autocomplete="list"
          [id]="ids().input"
          [attr.aria-expanded]="listOpen()"
          [attr.aria-controls]="ids().list"
          [attr.aria-activedescendant]="activeId()"
          [attr.aria-describedby]="describedBy()"
          [attr.aria-invalid]="error() ? true : null"
          [placeholder]="placeholderText()"
          [disabled]="disabled()"
          [value]="text()"
          (input)="onInput($any($event.target).value)"
          (paste)="onPaste($event)"
          (keydown)="onKey($event)"
        />
        @if (error(); as e) {
          <!-- Phones: this sheet covers the message under the field. Screen readers hear that one. -->
          <p class="ti-sheet-error" aria-hidden="true">{{ e | t }}</p>
        }
        <ul
          class="ti-list"
          role="listbox"
          [id]="ids().list"
          [attr.aria-labelledby]="ids().label"
          [hidden]="!listOpen()"
        >
          @for (s of suggestions(); track s.id; let i = $index) {
            <!-- The combobox input owns the keyboard (aria-activedescendant); options take the pointer. -->
            <!-- eslint-disable-next-line @angular-eslint/template/click-events-have-key-events, @angular-eslint/template/interactive-supports-focus -->
            <li
              role="option"
              class="ti-option"
              [id]="ids().list + '-' + i"
              [attr.aria-selected]="i === active()"
              [class.active]="i === active()"
              (mousedown)="$event.preventDefault()"
              (mouseenter)="active.set(i)"
              (click)="pick(s)"
            >
              <span class="ti-opt-id">{{ s.id }}</span>
              <span class="ti-opt-name">{{ s.name || '' }}</span>
              <span class="ti-opt-meta">
                {{ s.exchange || '' }}
                @if (s.is_delisted) {
                  <span class="ti-delisted">{{ 'Delisted' | t }}</span>
                }
                @if (has(s.id)) {
                  <span class="ti-in">{{ 'Added' | t }}</span>
                }
              </span>
            </li>
          }
        </ul>
        @if (listOpen() && !suggestions().length) {
          <p class="ti-list-note" role="status">
            @if (searching()) {
              {{ 'Searching' | t }}
            } @else if (searchFailed()) {
              {{ 'Could not search. Type again to retry.' | t }}
            } @else {
              {{ 'No instrument matches {what}.' | t: { what: text().trim() } }}
            }
          </p>
        }
      </div>

      @if (hintText(); as h) {
        <p class="hint" [id]="ids().hint">{{ h | t }}</p>
      }
      @if (error(); as e) {
        <p class="error" [id]="ids().error" role="alert">{{ e | t }}</p>
      }
      @if (maxNote(); as m) {
        <p class="hint ti-max" [id]="ids().max">{{ m }}</p>
      }

      @if (!single()) {
        <div class="ti-actions">
          <button
            type="button"
            class="btn btn-compact"
            [disabled]="disabled()"
            [attr.aria-haspopup]="'dialog'"
            (click)="pickerOpen.set(true)"
          >
            {{ 'Add a list or index' | t }}
          </button>
          @if (canSave() && value().length >= 2) {
            <button
              type="button"
              class="btn btn-compact btn-ghost"
              [attr.aria-expanded]="saveOpen()"
              [attr.aria-controls]="ids().save"
              (click)="toggleSave()"
            >
              {{ 'Save as list' | t }}
            </button>
          }
          @if (value().length && !disabled()) {
            <button type="button" class="btn btn-compact btn-ghost" (click)="clearAll()">
              {{ 'Clear all' | t }}
            </button>
          }
          @if (showAll() && value().length > chipLimit) {
            <button type="button" class="btn btn-link" (click)="showAll.set(false)">
              {{ 'Show fewer' | t }}
            </button>
          }
        </div>
      }

      @if (saveOpen() && canSave()) {
        <form
          class="ti-save"
          [id]="ids().save"
          (submit)="$event.preventDefault(); $event.stopPropagation(); save()"
        >
          <fieldset class="ti-save-mode">
            <legend class="visually-hidden">{{ 'Save to' | t }}</legend>
            <label class="check">
              <input
                type="radio"
                [name]="ids().save + '-mode'"
                [checked]="saveMode() === 'new'"
                (change)="saveMode.set('new')"
              />
              {{ 'A new list' | t }}
            </label>
            <label class="check">
              <input
                type="radio"
                [name]="ids().save + '-mode'"
                [checked]="saveMode() === 'existing'"
                [disabled]="!lists.lists().length"
                (change)="saveMode.set('existing')"
              />
              {{ 'One of my lists' | t }}
            </label>
          </fieldset>
          @if (saveMode() === 'new') {
            <div class="field">
              <label [for]="ids().save + '-name'">{{ 'List name' | t }}</label>
              <input
                class="input"
                maxlength="80"
                autocomplete="off"
                [id]="ids().save + '-name'"
                [value]="saveName()"
                (input)="saveName.set($any($event.target).value)"
              />
            </div>
          } @else {
            <div class="field">
              <label [for]="ids().save + '-list'">{{ 'List' | t }}</label>
              <select
                class="input"
                [id]="ids().save + '-list'"
                [value]="saveTarget()"
                (change)="saveTarget.set($any($event.target).value)"
              >
                @for (w of lists.lists(); track w.id) {
                  <option [value]="w.id">{{ w.name }} ({{ w.tickers.length }})</option>
                }
              </select>
            </div>
          }
          @if (saveError(); as e) {
            <p class="error" role="alert">{{ e }}</p>
          }
          <div class="ti-save-actions">
            <button type="button" class="btn btn-compact" (click)="saveOpen.set(false)">
              {{ 'Cancel' | t }}
            </button>
            <button
              type="submit"
              class="btn btn-compact btn-primary"
              [disabled]="saveMode() === 'new' ? !saveName().trim() : !saveTarget()"
              [appBusy]="saving()"
            >
              {{
                saving()
                  ? ('Saving' | t)
                  : saveMode() === 'new'
                    ? ('Save {count}' | t: { count: countLabel(value().length) })
                    : ('Add {count}' | t: { count: countLabel(value().length) })
              }}
            </button>
          </div>
        </form>
      }

      <p class="ti-notice" role="status" aria-live="polite">
        @if (checking()) {
          {{ 'Checking {count}' | t: { count: countLabel(checking()) } }}
        } @else if (notice(); as n) {
          {{ n }}
          @if (undoable()) {
            <button type="button" class="btn btn-link" (click)="undo()">{{ 'Undo' | t }}</button>
          }
        }
      </p>
    </div>

    @if (!single()) {
      <app-ticker-source-picker
        [open]="pickerOpen()"
        [idPrefix]="idPrefix()"
        [canFetch]="canFetch()"
        (picked)="addPicked($event)"
        (dismiss)="pickerOpen.set(false)"
      />
    }
  `,
})
export class TickerInput {
  private readonly search = inject(SearchService);
  private readonly watchlists = inject(WatchlistsService);
  private readonly session = inject(SessionService);
  protected readonly lists = inject(WatchlistContextService);

  /** Canonical ids (AAPL.US). */
  readonly tickers = input<readonly string[]>([]);
  readonly label = input(msg('Tickers'));
  /** Prefix of every element id inside, unique per page. */
  readonly idPrefix = input('tickers');
  /** Narrow suggestions and typed codes to one asset class. */
  readonly assetClass = input<InstrumentAssetClass | null>(null);
  /** At most this many tickers (null: no cap). */
  readonly max = input<number | null>(null);
  /** One ticker only: picking another replaces it; no list actions. */
  readonly single = input(false);
  readonly error = input<string | null>(null);
  readonly hint = input<string | null>(null);
  readonly placeholder = input<string | null>(null);
  readonly disabled = input(false);
  /** Offer "Save as list" (off where the form around it already saves a list). */
  readonly allowSave = input(true);

  /** The new value after every change. */
  readonly tickersChange = output<string[]>();
  /** Typed codes no instrument matched (flagged chips, not in the value). */
  readonly unresolvedChange = output<string[]>();

  protected readonly countLabel = countLabel;
  protected readonly chipLimit = CHIP_LIMIT;

  /** The field's own copy, so it works with or without two-way binding. */
  protected readonly value = linkedSignal<string[]>(() => [...this.tickers()]);
  protected readonly text = signal('');
  protected readonly suggestions = signal<InstrumentView[]>([]);
  protected readonly searching = signal(false);
  protected readonly searchFailed = signal(false);
  protected readonly active = signal(-1);
  protected readonly focused = signal(false);
  protected readonly unknown = signal<string[]>([]);
  protected readonly checking = signal(0);
  /** How many typed codes the field is still checking (0 once settled). */
  readonly pendingChecks = this.checking.asReadonly();
  protected readonly notice = signal<string | null>(null);
  private readonly undoValue = signal<string[] | null>(null);
  protected readonly undoable = computed(() => this.undoValue() !== null);
  protected readonly showAll = signal(false);
  protected readonly pickerOpen = signal(false);

  protected readonly saveOpen = signal(false);
  protected readonly saveMode = signal<SaveMode>('new');
  protected readonly saveName = signal('');
  protected readonly saveTarget = signal('');
  protected readonly saving = signal(false);
  protected readonly saveError = signal<string | null>(null);

  private readonly field = viewChild<ElementRef<HTMLInputElement>>('field');
  private timer: ReturnType<typeof setTimeout> | null = null;
  private searchSeq = 0;
  private readonly cache = new Map<string, string | null>();

  protected readonly ids = computed(() => {
    const p = this.idPrefix();
    return {
      label: `${p}-label`,
      input: `${p}-input`,
      list: `${p}-suggestions`,
      hint: `${p}-hint`,
      error: `${p}-error`,
      max: `${p}-max`,
      save: `${p}-save`,
    };
  });

  protected readonly describedBy = computed(() => {
    const ids = this.ids();
    const parts = [];
    if (this.hintText()) parts.push(ids.hint);
    if (this.error()) parts.push(ids.error);
    if (this.maxNote()) parts.push(ids.max);
    return parts.join(' ') || null;
  });

  /** What the short placeholder has no room for, under the field. */
  protected readonly hintText = computed(
    () => this.hint() ?? (this.single() || this.error() ? null : msg('You can also paste a list.')),
  );

  protected readonly placeholderText = computed(() => {
    const p = this.placeholder();
    if (p) return t(p);
    if (this.single()) {
      return this.value().length ? t('Type to replace') : t('Ticker or name, e.g. AAPL');
    }
    return t('Ticker or name');
  });

  /** A search for the current text has answered. */
  private readonly searched = signal(false);
  protected readonly listOpen = computed(
    () =>
      this.focused() &&
      this.text().trim().length > 0 &&
      (this.suggestions().length > 0 || this.searching() || this.searched()),
  );

  protected readonly activeId = computed(() => {
    const i = this.active();
    return this.listOpen() && i >= 0 && i < this.suggestions().length
      ? `${this.ids().list}-${i}`
      : null;
  });

  protected readonly chips = computed(() => {
    const v = this.value();
    return this.showAll() || v.length <= CHIP_LIMIT ? v : v.slice(0, CHIP_LIMIT);
  });
  protected readonly hiddenCount = computed(() => this.value().length - this.chips().length);

  protected readonly maxNote = computed(() => {
    const max = this.max();
    if (max == null || this.single()) return null;
    const n = this.value().length;
    return n >= max
      ? t('This field takes at most {count}. Remove one to add another.', {
          count: countLabel(max),
        })
      : null;
  });

  protected readonly canSave = computed(
    () => !this.single() && this.allowSave() && this.session.can('portfolio.manage'),
  );
  protected readonly canFetch = computed(() => this.session.can('lab.run'));

  constructor() {
    inject(DestroyRef).onDestroy(() => this.clearTimer());
  }

  // Typing and suggestions

  protected onInput(raw: string): void {
    const { complete, rest } = takeTyped(raw);
    this.text.set(rest);
    // The signal may not change ("" before and after a lone comma), so the
    // binding would leave the committed text in the box: set it directly.
    const el = this.field()?.nativeElement;
    if (el && el.value !== rest) el.value = rest;
    if (complete.length) void this.addTokens(complete);
    this.scheduleSearch();
  }

  protected onPaste(event: ClipboardEvent): void {
    const pasted = event.clipboardData?.getData('text') ?? '';
    if (!looksLikeList(pasted)) return; // one word: let it land in the field and search
    event.preventDefault();
    const tokens = splitTickers(this.text() + ' ' + pasted);
    this.text.set('');
    this.closeList();
    void this.addTokens(tokens);
  }

  protected onKey(event: KeyboardEvent): void {
    const n = this.suggestions().length;
    switch (event.key) {
      case 'ArrowDown':
        if (!this.listOpen() || !n) return;
        event.preventDefault();
        this.active.set((this.active() + 1) % n);
        return;
      case 'ArrowUp':
        if (!this.listOpen() || !n) return;
        event.preventDefault();
        this.active.set(this.active() <= 0 ? n - 1 : this.active() - 1);
        return;
      case 'Enter': {
        const text = this.text().trim();
        if (!text) return;
        event.preventDefault();
        const i = this.active();
        if (this.listOpen() && i >= 0 && i < n) {
          this.pick(this.suggestions()[i]);
        } else {
          this.text.set('');
          this.closeList();
          void this.addTokens(splitTickers(text));
        }
        return;
      }
      case 'Escape':
        if (this.listOpen()) {
          event.preventDefault();
          event.stopPropagation();
          this.closeList();
        }
        return;
      case 'Backspace':
        if (this.text() === '' && this.value().length && !this.disabled()) {
          event.preventDefault();
          this.remove(this.value()[this.value().length - 1]);
        }
        return;
    }
  }

  protected pick(s: InstrumentView): void {
    this.text.set('');
    this.closeList();
    if (this.single()) {
      this.emit([s.id]);
      this.unknown.set([]);
      this.unresolvedChange.emit([]);
      this.notice.set(null);
    } else {
      this.merge([s.id]);
    }
    this.field()?.nativeElement.focus();
  }

  protected has(id: string): boolean {
    return this.value().includes(id);
  }

  protected onFocusOut(event: FocusEvent): void {
    const next = event.relatedTarget as Node | null;
    const host = event.currentTarget as HTMLElement;
    if (next && host.contains(next)) return;
    this.focused.set(false);
    this.commitText();
  }

  /** Phones: close the full-screen sheet. */
  protected done(): void {
    this.commitText();
    this.focused.set(false);
    this.field()?.nativeElement.blur();
  }

  /** Text left in the box is added, never lost when focus moves on. */
  private commitText(): void {
    const text = this.text().trim();
    if (text) {
      this.text.set('');
      const el = this.field()?.nativeElement;
      if (el) el.value = '';
      void this.addTokens(splitTickers(text));
    }
    this.closeList();
  }

  private scheduleSearch(): void {
    this.clearTimer();
    const q = this.text().trim();
    this.searched.set(false);
    if (!q) {
      this.closeList();
      return;
    }
    this.searching.set(true);
    this.timer = setTimeout(() => void this.runSearch(q), SUGGEST_DEBOUNCE_MS);
  }

  private async runSearch(q: string): Promise<void> {
    const seq = ++this.searchSeq;
    try {
      const page = await this.search.instruments(q, SUGGEST_LIMIT, this.assetClass());
      if (seq !== this.searchSeq) return;
      this.suggestions.set(page.items);
      this.active.set(page.items.length ? 0 : -1);
      this.searchFailed.set(false);
    } catch {
      if (seq !== this.searchSeq) return;
      this.suggestions.set([]);
      this.active.set(-1);
      this.searchFailed.set(true);
    } finally {
      if (seq === this.searchSeq) {
        this.searching.set(false);
        this.searched.set(true);
      }
    }
  }

  private closeList(): void {
    this.clearTimer();
    this.searchSeq++;
    this.suggestions.set([]);
    this.active.set(-1);
    this.searching.set(false);
    this.searched.set(false);
  }

  private clearTimer(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }

  // Adding and removing

  /** Typed or pasted tokens: resolve each to an id, flag the ones that match nothing. */
  private async addTokens(tokens: string[]): Promise<void> {
    if (!tokens.length) return;
    if (this.single()) tokens = tokens.slice(0, 1);
    const unseen = tokens.filter((t) => !this.has(t));
    this.checking.update((n) => n + unseen.length);
    const results = await mapSettledLimit(unseen, RESOLVE_CONCURRENCY, (t) => this.resolve(t));
    this.checking.update((n) => Math.max(0, n - unseen.length));
    const found: string[] = [];
    const missing: string[] = [];
    results.forEach((r, i) => {
      const id = r.status === 'fulfilled' ? r.value : null;
      if (id) found.push(id);
      else missing.push(unseen[i]);
    });
    if (missing.length) {
      const next = [...new Set([...this.unknown(), ...missing])];
      this.unknown.set(next);
      this.unresolvedChange.emit(next);
    }
    if (this.single()) {
      if (found.length) this.emit([found[0]]);
      return;
    }
    const dupes = tokens.length - unseen.length;
    const r = mergeTickers(this.value(), found, this.max());
    if (r.added.length) this.emit(r.tickers);
    this.report({ ...r, duplicates: r.duplicates + dupes });
  }

  /** The id a typed token means, or null. Cached for the life of the field. */
  private async resolve(token: string): Promise<string | null> {
    const key = `${this.assetClass() ?? ''}:${token}`;
    if (this.cache.has(key)) return this.cache.get(key)!;
    const page = await this.search.instruments(token, RESOLVE_LIMIT, this.assetClass());
    const id = pickMatch(
      token,
      page.items.map((i) => i.id),
    );
    this.cache.set(key, id);
    return id;
  }

  /** Ids known to be real (a suggestion, a list, an index, a universe). */
  private merge(ids: readonly string[]): void {
    const r = mergeTickers(this.value(), ids, this.max());
    if (r.added.length) this.emit(r.tickers);
    this.report(r);
  }

  protected addPicked(p: PickedTickers): void {
    this.pickerOpen.set(false);
    const r = mergeTickers(this.value(), p.tickers, this.max());
    if (r.added.length) this.emit(r.tickers);
    this.report(r, p.name);
  }

  private report(r: ReturnType<typeof mergeTickers>, from = ''): void {
    this.notice.set(mergeMessage(r, this.max(), from));
  }

  protected remove(id: string): void {
    this.emit(this.value().filter((t) => t !== id));
    this.notice.set(null);
  }

  protected dropUnknown(token: string): void {
    const next = this.unknown().filter((t) => t !== token);
    this.unknown.set(next);
    this.unresolvedChange.emit(next);
    this.field()?.nativeElement.focus();
  }

  protected clearAll(): void {
    const before = this.value();
    if (!before.length) return;
    this.emit([]);
    this.showAll.set(false);
    this.undoValue.set(before);
    this.notice.set(t('Cleared {count}.', { count: countLabel(before.length) }));
  }

  protected undo(): void {
    const before = this.undoValue();
    if (!before) return;
    this.emit(before);
    this.notice.set(t('Put back {count}.', { count: countLabel(before.length) }));
  }

  /** Every change goes through here; any change ends the chance to undo a clear. */
  private emit(next: string[]): void {
    this.undoValue.set(null);
    this.value.set(next);
    this.tickersChange.emit(next);
  }

  // Save as list

  protected toggleSave(): void {
    const open = !this.saveOpen();
    this.saveOpen.set(open);
    this.saveError.set(null);
    if (open) {
      void this.lists.load();
      if (!this.saveTarget()) this.saveTarget.set(this.lists.lists()[0]?.id ?? '');
    }
  }

  protected async save(): Promise<void> {
    if (this.saving()) return;
    const tickers = this.value();
    this.saving.set(true);
    this.saveError.set(null);
    try {
      if (this.saveMode() === 'new') {
        const name = this.saveName().trim();
        if (!name) return;
        await this.watchlists.create({ name, tickers });
        this.notice.set(t('Saved {count} to {name}.', { count: countLabel(tickers.length), name }));
        this.saveName.set('');
      } else {
        const target = this.lists.lists().find((w) => w.id === this.saveTarget());
        if (!target) return;
        const r = mergeTickers(target.tickers, tickers);
        await this.watchlists.update(target.id, { tickers: r.tickers });
        this.notice.set(
          r.duplicates
            ? t('Added {count} to {name}, {n} already there.', {
                count: countLabel(r.added.length),
                name: target.name,
                n: r.duplicates,
              })
            : t('Added {count} to {name}.', {
                count: countLabel(r.added.length),
                name: target.name,
              }),
        );
      }
      this.saveOpen.set(false);
      await this.lists.load(true);
    } catch (err) {
      this.saveError.set(
        err instanceof Error && err.message
          ? err.message
          : t('Could not save the list. Try again.'),
      );
    } finally {
      this.saving.set(false);
    }
  }
}
