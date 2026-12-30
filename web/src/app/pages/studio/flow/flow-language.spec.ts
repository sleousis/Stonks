import { activeLanguage } from '../../../core/i18n/language';
import { CATALOGUE, SAMPLES } from '../../../../testing/block-fixtures';
import SAID from '../../../../testing/flow-sentences.json';
import { nameOf, sellsWords, sentenceOf, stepLanes } from './flow-model';

type Language = 'en' | 'el';

/** A strategy as the step list says it, one line per block. */
function said(sample: string): string[] {
  const doc = SAMPLES[sample];
  const lines = stepLanes(doc, CATALOGUE).flatMap((lane) =>
    lane.rows.map((r) => `${nameOf(r)} | ${sentenceOf(r.block, doc, CATALOGUE)}`),
  );
  return [...lines, sellsWords(doc)];
}

/**
 * Ten strategies, whole, in both languages (REQ-FLOW-LANG-2). The expected
 * text was read by a person: change `flow-sentences.json` only after reading
 * the new sentences in both languages.
 */
describe('a strategy in whole sentences', () => {
  afterEach(() => activeLanguage.set('en'));

  it('has ten samples per language', () => {
    expect(Object.keys(SAMPLES)).toHaveLength(10);
    expect(Object.keys(SAID.en).sort()).toEqual(Object.keys(SAMPLES).sort());
    expect(Object.keys(SAID.el).sort()).toEqual(Object.keys(SAMPLES).sort());
  });

  for (const language of ['en', 'el'] as Language[]) {
    for (const sample of Object.keys(SAMPLES)) {
      it(`says ${sample} in ${language}`, () => {
        activeLanguage.set(language);
        expect(said(sample)).toEqual((SAID[language] as Record<string, string[]>)[sample]);
      });
    }
  }

  it('leaves no English word in a Greek sentence but codes and symbols', () => {
    activeLanguage.set('el');
    const words = Object.keys(SAMPLES)
      .flatMap(said)
      .join(' ')
      .match(/[A-Za-z][A-Za-z.]*[A-Za-z]/g);
    const kept = /^(RSI|VIX|SPY\.US|AAPL\.US|MSFT\.US|ATR|ROE|stop|F-Score|Score|P)$/;
    expect([...new Set(words)].filter((w) => !kept.test(w))).toEqual([]);
  });
});
