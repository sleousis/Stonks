// The numbers of a strategy the lab may try, as pure functions over the
// server's document and catalogue (REQ-STRAT-STUDIO-20). Which numbers those
// are comes from `can_try` in the catalogue, never from a list here.

import type { BlockCatalogue, CatalogueBlock, FlowBlock, FlowDocument } from '../../../api/models';
import { t } from '../../../core/i18n/translate';
import {
  blocksOf,
  isRow,
  kinds,
  lengthWords,
  nameOf,
  percent,
  roleOf,
  rowWords,
  say,
} from './flow-model';

/** The lowest and the highest value to try. */
export type Range = [number, number];

/** One number of a block the lab may try. */
export interface Triable {
  /** The setting, or the place of a condition: `period`, `all[0]`. */
  field: string;
  /** "Length", or the condition in words: "RSI is under 30". */
  what: string;
  /** A setting. Else the number of a condition, whose words say it already. */
  setting: boolean;
  value: number;
  range: Range | null;
  whole: boolean;
  /** Written as a percent. */
  share: boolean;
  candles: boolean;
  /** The bounds of the setting. A number in a condition has none. */
  low: number | null;
  high: number | null;
}

/** The ranges a block has, by field. */
export function rangesOf(block: FlowBlock): Record<string, Range> {
  return Object.fromEntries(
    Object.entries(block.try ?? {}).filter((e): e is [string, Range] => {
      const v = e[1];
      return Array.isArray(v) && v.length === 2 && v.every((x) => typeof x === 'number');
    }),
  );
}

/** Every condition with one fixed number, by the server's way to it (`all[1][0]`). */
function numbered(set: Record<string, unknown>): { at: string; row: unknown[]; value: number }[] {
  const out: { at: string; row: unknown[]; value: number }[] = [];
  const read = (part: unknown, at: string): void => {
    if (isRow(part)) {
      const sides = [part[0], part[2]].filter((v): v is number => typeof v === 'number');
      if (sides.length === 1) out.push({ at, row: part, value: sides[0] });
    } else if (part && typeof part === 'object') {
      for (const [form, inner] of Object.entries(part)) open(form, inner, at);
    }
  };
  // The form says whether a list holds rows: three rows look like one row.
  const open = (form: string, value: unknown, at: string): void => {
    if (form !== 'all' && form !== 'any') read(value, at);
    else if (Array.isArray(value)) value.forEach((p, i) => read(p, `${at}[${i}]`));
  };
  for (const form of ['all', 'any', 'not', 'is']) {
    if (set[form] != null) open(form, set[form], form);
  }
  return out;
}

/** Every number of a block the lab may try, with the range it has now. */
export function triables(
  block: FlowBlock,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
): Triable[] {
  const kind = kinds(catalogue).get(block.kind);
  const can = kind?.settings.filter((s) => s.can_try) ?? [];
  const ranges = rangesOf(block);
  const set = block.set ?? {};
  const out: Triable[] = [];
  for (const s of can) {
    if (s.type !== 'whole' && s.type !== 'number') continue;
    const value = s.name in set ? set[s.name] : s.default;
    if (typeof value !== 'number') continue;
    out.push({
      field: s.name,
      what: say(s.label),
      setting: true,
      value,
      range: ranges[s.name] ?? null,
      whole: s.type === 'whole',
      share: s.unit === 'share',
      candles: s.unit === 'candles',
      low: s.minimum,
      high: s.maximum,
    });
  }
  if (can.some((s) => s.type === 'rows' || s.type === 'row')) {
    for (const { at, row, value } of numbered(set)) {
      out.push({
        field: at,
        what: rowWords(row as Parameters<typeof rowWords>[0], block, doc, catalogue),
        setting: false,
        value,
        range: ranges[at] ?? null,
        whole: false,
        share: false,
        candles: false,
        low: null,
        high: null,
      });
    }
  }
  return out;
}

/** A first range around the value, half of it to each side, inside the bounds. */
export function firstRange(x: Pick<Triable, 'value' | 'whole' | 'low' | 'high'>): Range {
  const side = Math.abs(x.value) / 2 || 1;
  const tidy = (n: number): number => (x.whole ? Math.round(n) : Number(n.toPrecision(2)));
  const low = Math.max(x.low ?? -Infinity, Math.min(x.value, tidy(x.value - side)));
  const high = Math.min(x.high ?? Infinity, Math.max(x.value, tidy(x.value + side)));
  return [low, high];
}

/** "7 to 21 days", "4% to 12%" or "20 to 35". */
export function rangeWords(
  x: Pick<Triable, 'share' | 'candles'>,
  [low, high]: Range,
  doc: FlowDocument | null,
): string {
  const last = x.share ? percent(high) : x.candles ? lengthWords(high, doc) : String(high);
  return t('{low} to {high}', { low: x.share ? percent(low) : String(low), high: last });
}

/** What the lab tries of one block, one sentence each. Empty with no range. */
export function triesOf(
  block: FlowBlock,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
): string[] {
  if (!block.try) return [];
  return triables(block, doc, catalogue).flatMap((x) => {
    if (!x.range) return [];
    const words = { range: rangeWords(x, x.range, doc), what: x.what };
    // A condition already names its block in quotes.
    return x.what.includes('“') || x.what.includes('«')
      ? [t('The lab tries {range} for: {what}.', words)]
      : [t('The lab tries {range} for “{what}”.', words)];
  });
}

/** Every range of the strategy, each with the name of its block: what a lab run tries. */
export function allTries(
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
  unused: readonly string[] = [],
): { id: string; name: string; what: string; range: string }[] {
  const byKind: ReadonlyMap<string, CatalogueBlock> = kinds(catalogue);
  return blocksOf(doc)
    .filter((b) => b.try && !unused.includes(b.id))
    .flatMap((block) =>
      triables(block, doc, catalogue).flatMap((x) =>
        x.range
          ? [
              {
                id: block.id,
                name: nameOf({
                  block,
                  kind: byKind.get(block.kind) ?? null,
                  role: roleOf(doc, block.id),
                }),
                what: x.what,
                range: rangeWords(x, x.range, doc),
              },
            ]
          : [],
      ),
    );
}
