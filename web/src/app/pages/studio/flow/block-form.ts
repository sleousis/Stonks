import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  input,
  output,
  resource,
  signal,
} from '@angular/core';

import { FactorsService } from '../../../api/factors.service';
import type { CatalogueBlock, CatalogueSetting, FlowProblem } from '../../../api/models';
import { UniversesService } from '../../../api/universes.service';
import { formatDate } from '../../../core/format/format';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { BlockStateMark } from './block-state';
import { BlockValueMark } from './block-value';
import { FlowEditor } from './flow-editor';
import {
  type FlowEdit,
  type Part,
  givers,
  kinds,
  inputsOf,
  nameOf,
  namesRead,
  notesOf,
  percent,
  problemsOf,
  roleOf,
  ruleEdits,
  rulePart,
  say,
  sentenceOf,
  shortName,
  source,
  stateName,
  stateOf,
  suggestedEdits,
  valueWords,
} from './flow-model';
import { sizeChoices, swapEdits } from './flow-add';
import { FlowLive } from './flow-live';
import { FlowRows, type SideOption } from './flow-rows';
import { LimitLine } from './limit-line';
import { type RangeChange, TryRange } from './try-range';
import { barsPerYear, countText, limitAt, rowOfLimit, sameRow, setLimitAt } from './value-words';

/**
 * The settings of one block: what it reads, its settings and, for a rule,
 * its conditions (REQ-FLOW-MAP-4). It sits beside the list on a wide screen
 * and in a sheet on a narrow one, and the map opens the same form.
 */
@Component({
  selector: 'app-block-form',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, FlowRows, BlockStateMark, BlockValueMark, LimitLine, TryRange],
  templateUrl: './block-form.html',
  styleUrl: './block-form.scss',
})
export class BlockForm {
  protected readonly editor = inject(FlowEditor);
  /** Block values, when the page has them (REQ-FLOW-LIVE-1). */
  protected readonly live = inject(FlowLive, { optional: true });
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  /** These settings were closed, so nothing is emitted any more. */
  private gone = false;

  readonly blockId = input.required<string>();
  /** The block is gone: the parent moves focus on. */
  readonly removed = output<string>();
  readonly closed = output<void>();
  /** Shows a Done button, for the sheet on a narrow screen. */
  readonly closable = input(false);

  protected readonly say = say;
  protected readonly doc = this.editor.document;
  protected readonly catalogue = this.editor.catalogue;
  protected readonly block = computed(
    () => this.doc()?.blocks?.find((b) => b.id === this.blockId()) ?? null,
  );
  protected readonly kind = computed(() => {
    const b = this.block();
    return b ? (kinds(this.catalogue()).get(b.kind) ?? null) : null;
  });
  protected readonly role = computed(() => roleOf(this.doc(), this.blockId()));
  protected readonly name = computed(() => {
    const block = this.block();
    return block ? nameOf({ block, kind: this.kind(), role: this.role() }) : '';
  });
  protected readonly sentence = computed(() => {
    const block = this.block();
    return block ? sentenceOf(block, this.doc(), this.catalogue()) : '';
  });
  protected readonly state = computed(() => stateOf(this.editor.check(), this.blockId()));
  protected readonly stateWords = computed(() => stateName(this.catalogue(), this.state()));
  /** What every view says beside the block, with the day of its list (REQ-FLOW-BLOCK-16). */
  protected readonly notes = computed(
    () => notesOf(this.editor.flow()?.notes).get(this.blockId()) ?? [],
  );
  /** The unit of a length: days on a daily strategy, candles on any other. */
  protected readonly unit = computed(() => (this.daily() ? t('days') : t('candles')));
  protected readonly daily = computed(() => (this.doc()?.decides?.interval ?? '1d') === '1d');
  /** Candles in a year on the chart of a limit. */
  protected readonly perYear = computed(() =>
    barsPerYear(this.live?.answer()?.days ?? [], this.daily()),
  );
  protected readonly problems = computed(() => problemsOf(this.editor.check(), this.blockId()));
  protected readonly isRule = computed(() => this.block()?.kind === 'decide.when');
  protected readonly rule = computed(() => rulePart(this.block()?.set));
  /** Settings a person edits here: conditions have their own editor. */
  protected readonly settings = computed(() =>
    (this.kind()?.settings ?? []).filter((s) => s.type !== 'rows' && s.type !== 'row'),
  );
  protected readonly inputs = computed(() =>
    (this.kind()?.inputs ?? []).map((i) => ({
      input: i,
      from: this.block() ? source(this.block()!, i.name) : null,
      add: i.suggested.flatMap((k) => kinds(this.catalogue()).get(k) ?? []),
      options: givers(this.doc(), this.catalogue(), i.takes, this.blockId()).map((b) => ({
        id: b.id,
        label: shortName(this.doc(), this.catalogue(), b.id),
      })),
    })),
  );
  /** Every number a condition can compare, by the name the rule reads it under. */
  protected readonly sides = computed<SideOption[]>(() => {
    const block = this.block();
    if (!block) return [];
    // A name a condition reads with nothing connected, such as a connection
    // pulled off on the map. It shows as open, and its block under a new name.
    const read = namesRead(this.rule().rows);
    const open = [...read].filter((name) => !source(block, name));
    const free = (id: string): string => {
      let name = id;
      for (let n = 2; read.has(name) || source(block, name); n++) name = `${id}_${n}`;
      return name;
    };
    const options: SideOption[] = givers(this.doc(), this.catalogue(), 'number', block.id).map(
      (b) => {
        const named = inputsOf(block).find(([, from]) => from === b.id)?.[0];
        const label = shortName(this.doc(), this.catalogue(), b.id);
        return { side: named ?? free(b.id), from: b.id, label };
      },
    );
    // An input the rule reads that no longer reaches a block still shows.
    for (const name of [...Object.keys(block.in ?? {}), ...open]) {
      if (!options.some((o) => o.side === name)) {
        const known = shortName(this.doc(), this.catalogue(), name);
        options.push({ side: name, label: t('{name} (not connected)', { name: known }) });
      }
    }
    return options;
  });

  /** What this block says on the day shown. */
  protected readonly value = computed(() => this.live?.byId().get(this.blockId()));
  /** Switched off by a person: the strategy works as if it was not there. */
  protected readonly off = computed(() => this.block()?.off === true);
  /** The server says which blocks a strategy still works without. */
  protected readonly canSwitchOff = computed(
    () => !this.off() && !!this.editor.check()?.optional?.includes(this.blockId()),
  );
  /** What the score is worth beside other strategies, on the block that ranks. */
  protected readonly scale = computed(() =>
    this.block()?.kind === 'decide.hold' ? say(this.editor.check()?.scale) : '',
  );
  /**
   * When the value became known: the day of its last candle, or the day the
   * company published. Left out when that is simply the day shown.
   */
  protected readonly knownText = computed(() => {
    const v = this.value();
    if (!v) return '';
    if (v.published) {
      return t('From the report published on {day}.', { day: formatDate(v.published) });
    }
    const known = v.known_at?.slice(0, 10);
    return known && known !== this.live?.answer()?.day?.slice(0, 10)
      ? t('Known since {day}.', { day: formatDate(known) })
      : '';
  });
  /** The day the values are for, in the person's date style. */
  protected readonly dayText = computed(() => formatDate(this.live?.answer()?.day ?? null));
  /** "Yes for 7 of 20 stocks", beside the limit line. */
  protected readonly yesCount = computed(() => countText(this.value()));
  /** Every way to size the money, on the block that does it. */
  protected readonly sizeKinds = computed(() => sizeChoices(this.block(), this.catalogue()));
  /** What each held stock takes on the day, the biggest first. */
  protected readonly sizes = computed(() => {
    const lane = this.kind()?.lane;
    if (lane !== 'how_much' && lane !== 'holdings') return [];
    return Object.entries(this.value()?.holdings?.weights ?? {})
      .sort(([, a], [, b]) => b - a)
      .map(([name, weight]) => ({ name, weight: percent(weight) }));
  });
  /** Held names with no price on the day: their stops stay armed (REQ-FLOW-TIME-3). */
  protected readonly unpriced = computed(() => this.value()?.holdings?.unpriced ?? []);
  /** Each condition that compares a measure with a fixed number, on its chart (REQ-FLOW-LIVE-12). */
  protected readonly limits = computed(() => {
    const live = this.live;
    const block = this.block();
    if (!live || !block) return [];
    return (this.value()?.rows ?? []).flatMap((row) => {
      const chart = live.byId().get(row.reads)?.chart ?? [];
      if (!chart.some((x) => typeof x === 'number')) return [];
      return [
        {
          row,
          chart,
          reads: shortName(this.doc(), this.catalogue(), row.reads),
          limit: limitAt(block.set, row.path, !!row.flipped),
          // A condition changed since the values were worked out: its line waits for them.
          locked: !sameRow(block, row),
        },
      ];
    });
  });

  /** The path of the condition a person used last, or null before any. */
  private readonly inUse = signal<string | null>(null);
  /** The limit that stays in view in a phone's sheet: the one in use, else the first. */
  protected readonly pinned = computed(() => {
    const paths = this.limits().map((l) => l.row.path);
    const used = this.inUse();
    return paths.find((p) => p === used) ?? paths[0] ?? null;
  });

  /** Focus moved to a limit or to a condition's row: that limit is the one in use. */
  protected useCondition(event: Event): void {
    const at = event.target as HTMLElement | null;
    const limit = at?.closest<HTMLElement>('[data-limit]')?.dataset['limit'];
    const row = at?.closest<HTMLElement>('[data-focus]')?.dataset['focus'];
    const set = this.block()?.set;
    const paths = this.limits().map((l) => l.row.path);
    const path = limit ?? paths.find((p) => rowOfLimit(set, p) === row);
    if (path) this.inUse.set(path);
  }

  protected moveLimit(path: string, flipped: boolean, limit: number, final: boolean): void {
    const block = this.block();
    if (!block?.set) return;
    const top = /^\w+/.exec(path)?.[0];
    if (!top) return;
    const next = setLimitAt(block.set, path, limit, flipped);
    this.apply(
      [{ op: 'set_fields', id: block.id, set: { [top]: next[top] } }],
      t('the limit in {name}', { name: this.name() }),
      final ? undefined : `limit:${block.id}:${path}`,
    );
  }

  constructor() {
    inject(DestroyRef).onDestroy(() => (this.gone = true));
  }

  /** Focus the heading, so a keyboard user starts at the top of the settings. */
  focus(): void {
    this.host.nativeElement.querySelector<HTMLElement>('.form-title')?.focus();
  }

  private apply(edits: FlowEdit[], what: string, join?: string): void {
    const keep = this.focusKey();
    void this.editor.apply(edits, { label: what, join }).then(() => this.restoreFocus(keep));
  }

  /** The row or field that has focus, by where it sits. */
  private focusKey(): string | null {
    const el = document.activeElement as HTMLElement | null;
    if (!el || !this.host.nativeElement.contains(el)) return null;
    return (
      el.closest<HTMLElement>('[data-focus]')?.dataset['focus'] ?? (el.id ? `#${el.id}` : null)
    );
  }

  /**
   * A change can swap the control in use (a condition turned into "is not",
   * a row removed). Focus then stays in the same row, or the nearest one
   * left, never on the page body (REQ-FLOW-A11Y-1).
   */
  private restoreFocus(key: string | null): void {
    // An added block opens its own settings, so this form may be gone by now.
    if (!key || this.gone) return;
    afterNextRender(
      () => {
        const host = this.host.nativeElement;
        const now = document.activeElement;
        if (now && now !== document.body && host.contains(now)) return;
        const focusable = 'button, select, input, textarea';
        let target: HTMLElement | null = null;
        if (key.startsWith('#')) target = host.querySelector<HTMLElement>(key);
        for (let k = key; !target && k.includes('.'); k = k.slice(0, k.lastIndexOf('.'))) {
          const row = host.querySelector<HTMLElement>(`[data-focus="${CSS.escape(k)}"]`);
          target = row?.querySelector<HTMLElement>(focusable) ?? null;
        }
        (target ?? host.querySelector<HTMLElement>('.form-title'))?.focus();
      },
      { injector: this.injector },
    );
  }

  // ---- conditions ------------------------------------------------------------
  protected setRuleForm(form: string): void {
    const block = this.block();
    if (!block) return;
    const next = form === 'any' ? 'any' : form === 'not' ? 'not' : 'all';
    const { rows } = this.rule();
    const kept = next === 'not' ? rows.slice(0, 1) : rows;
    this.apply(ruleEdits(block, next, kept), t('how {name} decides', { name: this.name() }));
  }

  protected setRows(rows: Part[]): void {
    const block = this.block();
    if (!block) return;
    this.apply(
      ruleEdits(
        block,
        this.rule().form,
        rows,
        new Map(this.sides().flatMap((o) => (o.from ? [[o.side, o.from] as const] : []))),
      ),
      t('the conditions of {name}', {
        name: this.name(),
      }),
    );
  }

  // ---- connections -----------------------------------------------------------
  protected connect(input: string, from: string, label: string): void {
    const block = this.block();
    if (!block) return;
    const edit: FlowEdit = from
      ? { op: 'connect', to: block.id, input, from }
      : { op: 'disconnect', to: block.id, input };
    this.apply([edit], t('what {what} reads', { what: label }));
  }

  /** Another way to size: same block, same place, same connections. */
  protected swapSize(kind: string): void {
    const block = this.block();
    const next = this.sizeKinds().find((k) => k.kind === kind);
    if (!block || !next || next.kind === block.kind) return;
    this.apply(
      swapEdits(block, next, this.doc(), this.catalogue()),
      t('how much money goes into each'),
    );
  }

  // ---- settings --------------------------------------------------------------
  protected current(s: CatalogueSetting): unknown {
    const set = this.block()?.set ?? {};
    return s.name in set ? set[s.name] : s.default;
  }

  protected isShare(s: CatalogueSetting): boolean {
    return s.unit === 'share';
  }

  /** A number as the field shows it: a share as a percent. */
  protected shown(s: CatalogueSetting): string {
    const v = this.current(s);
    if (typeof v !== 'number') return '';
    return this.isShare(s) ? String(Math.round(v * 10000) / 100) : String(v);
  }

  protected setNumber(s: CatalogueSetting, raw: string): void {
    const text = raw.trim();
    let value: number | null = null;
    if (text !== '') {
      const n = Number(text);
      if (!Number.isFinite(n)) return;
      value = this.isShare(s) ? n / 100 : s.type === 'whole' ? Math.round(n) : n;
    }
    this.set(s, value);
  }

  protected setChoices(s: CatalogueSetting, id: string, on: boolean): void {
    const now = this.current(s);
    const list = Array.isArray(now) ? (now as string[]) : [];
    const next = on ? [...new Set([...list, id])] : list.filter((x) => x !== id);
    this.set(s, next);
  }

  protected has(s: CatalogueSetting, id: string): boolean {
    const now = this.current(s);
    return Array.isArray(now) && now.includes(id);
  }

  protected setTexts(s: CatalogueSetting, raw: string): void {
    const items = raw
      .split(/[\s,;]+/)
      .map((x) => x.trim().toUpperCase())
      .filter(Boolean);
    this.set(s, items.length ? [...new Set(items)] : null);
  }

  protected textsShown(s: CatalogueSetting): string {
    const v = this.current(s);
    return Array.isArray(v) ? v.join(', ') : '';
  }

  protected set(s: CatalogueSetting, value: unknown): void {
    const block = this.block();
    if (!block) return;
    this.apply(
      [{ op: 'set_fields', id: block.id, set: { [s.name]: value } }],
      t('{what} of {name}', { what: say(s.label).toLowerCase(), name: this.name() }),
    );
  }

  // ---- lists, factors and formulas -------------------------------------------
  private readonly universes = inject(UniversesService);
  private readonly factorLibrary = inject(FactorsService);

  protected isList(s: CatalogueSetting): boolean {
    return this.block()?.kind === 'names.stored' && s.name === 'universe';
  }

  protected isFormula(s: CatalogueSetting): boolean {
    return this.block()?.kind === 'measure.formula' && s.name === 'expression';
  }

  protected isFactor(s: CatalogueSetting): boolean {
    return this.block()?.kind === 'measure.formula' && s.name === 'factor';
  }

  /** The stored lists this person may read. */
  protected readonly lists = resource({
    params: () => (this.block()?.kind === 'names.stored' ? {} : undefined),
    loader: () => this.universes.list(),
  });
  protected readonly listOptions = computed(() => {
    const found = this.lists.hasValue()
      ? this.lists.value().map((u) => ({
          id: u.id,
          label: u.name && u.name !== u.id ? `${u.name} (${u.id})` : u.id,
        }))
      : [];
    const now = this.block()?.set?.['universe'];
    // The list in use always shows, also while the others load.
    if (typeof now === 'string' && now && !found.some((u) => u.id === now)) {
      found.unshift({ id: now, label: now });
    }
    return found;
  });

  /** Factors with a formula: one from company reports has none to run here. */
  private readonly factors = resource({
    params: () => (this.block()?.kind === 'measure.formula' ? {} : undefined),
    loader: () => this.factorLibrary.list(),
  });
  protected readonly factorOptions = computed(() =>
    this.factors.hasValue() ? this.factors.value().factors.filter((f) => !!f.expression) : [],
  );

  /** A factor takes the place of a typed formula, and the other way round. */
  protected setEither(s: CatalogueSetting, value: string): void {
    const other = s.name === 'factor' ? 'expression' : 'factor';
    const block = this.block();
    if (!block) return;
    this.apply(
      [
        {
          op: 'set_fields',
          id: block.id,
          set: value ? { [s.name]: value, [other]: null } : { [s.name]: null },
        },
      ],
      t('{what} of {name}', { what: say(s.label).toLowerCase(), name: this.name() }),
    );
  }

  /** The words of a choice nobody made. */
  protected emptyChoice(s: CatalogueSetting): string {
    return s.name === 'every' ? t('The candles of the strategy') : t('Not set');
  }

  protected words(s: CatalogueSetting): string {
    return valueWords(s, this.current(s), this.doc());
  }

  protected bounds(s: CatalogueSetting): string {
    const pct = this.isShare(s);
    const show = (n: number): string => (pct ? `${Math.round(n * 10000) / 100}%` : String(n));
    const low = s.minimum ?? s.above;
    const high = s.maximum ?? s.below;
    if (low !== null && high !== null)
      return t('From {low} to {high}.', { low: show(low), high: show(high) });
    if (low !== null) return t('More than {low}.', { low: show(low) });
    if (high !== null) return t('Less than {high}.', { high: show(high) });
    return '';
  }

  protected setRange(change: RangeChange): void {
    this.apply([change.edit], change.label);
  }

  // ---- problems and removing -------------------------------------------------
  protected fix(p: FlowProblem): void {
    this.apply(p.fix.edits as FlowEdit[], say(p.fix.text));
  }

  /** One action, and one Undo (REQ-FLOW-WIRE-6). */
  protected setOff(off: boolean): void {
    const block = this.block();
    if (!block) return;
    const name = this.name();
    this.apply(
      [{ op: 'set_off', id: block.id, off }],
      off ? t('switch off {name}', { name }) : t('switch on {name}', { name }),
    );
  }

  /** Add a block that fits an open connection, and connect it there. */
  protected addFor(input: string, kind: CatalogueBlock): void {
    const block = this.block();
    if (!block) return;
    const { edits } = suggestedEdits(kind, this.doc(), this.catalogue(), block.id, input);
    this.apply(edits, t('add {name}', { name: say(kind.name) }));
  }

  protected remove(): void {
    const block = this.block();
    if (!block) return;
    const name = this.name();
    void this.editor
      .apply([{ op: 'remove_block', id: block.id }], { label: t('remove {name}', { name }) })
      .then((ok) => {
        // The page may already have closed these settings when the block went.
        if (ok && !this.gone) this.removed.emit(block.id);
      });
  }
}
