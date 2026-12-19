import { TestBed } from '@angular/core/testing';

import type { EvidenceView, YearCoverageView, YearGradesView } from '../../api/models';
import {
  EvidenceSection,
  badYears,
  gradeShares,
  shortTables,
  yearsText,
} from './evidence-section';

const MIXED: YearGradesView = {
  year: 2023,
  counts: { loaded_later: 9, seen_live: 1 },
  total: 10,
  point_in_time: false,
};
const CLEAN: YearGradesView = {
  year: 2024,
  counts: { seen_live: 10 },
  total: 10,
  point_in_time: true,
};

const EVIDENCE: EvidenceView = {
  sentence: '',
  statements: [MIXED, CLEAN],
  sectors: [{ year: 2023, counts: { date_assumed: 3 }, total: 3, point_in_time: false }],
  estimates: [],
  coverage: [],
  non_us: { tickers: ['SAP.XETRA'], first_live: '2026-12-03', sentence: '' },
};

const SHORT: YearCoverageView = {
  year: 2023,
  active: 10,
  active_with_value: 10,
  delisted: 4,
  delisted_with_value: 1,
  gap_points: 75,
  warn: true,
};

function render(
  evidence: EvidenceView | null,
  coverage: YearCoverageView[] | null = [],
): HTMLElement {
  TestBed.configureTestingModule({ imports: [EvidenceSection] });
  const fixture = TestBed.createComponent(EvidenceSection);
  fixture.componentRef.setInput('evidence', evidence);
  fixture.componentRef.setInput('coverage', coverage);
  fixture.detectChanges();
  return fixture.nativeElement;
}

describe('EvidenceSection', () => {
  it('joins runs of years', () => {
    expect(yearsText([2015, 2016, 2017, 2020])).toBe('2015 to 2017 and 2020');
    expect(yearsText([2019])).toBe('2019');
  });

  it('picks the years that are not point in time and orders each mix', () => {
    expect(badYears(EVIDENCE.statements)).toEqual([2023]);
    expect(gradeShares(MIXED).map((g) => g.grade)).toEqual(['loaded_later', 'seen_live']);
  });

  it('says which years are not point in time, with each year and the non-US date', () => {
    const el = render(EVIDENCE, [SHORT]);
    const text = el.textContent!;
    expect(text).toContain('Not point in time: statements in 2023 and sector labels in 2023.');
    expect(text).toContain('loaded later 90%');
    expect(text).toContain('not point in time before');
    expect(text).toContain('In 2023 delisted names have a value less often');
  });

  it('says every year is fine when it is', () => {
    const el = render({
      ...EVIDENCE,
      statements: [CLEAN],
      sectors: [],
      non_us: null,
    });
    expect(el.textContent).toContain('Every year reads values as they were known then.');
  });

  it('names the statement table whose delisted values are short', () => {
    const clean = { ...SHORT, year: 2024, delisted_with_value: 4, gap_points: 0, warn: false };
    const byTable = { income_statement: [clean], balance_sheet: [SHORT, clean] };
    expect(shortTables(byTable)).toEqual([{ table: 'balance_sheet', years: [2023] }]);
    const el = render({ ...EVIDENCE, by_table: byTable, coverage: [SHORT] }, null);
    const text = el.textContent!;
    expect(text).toContain('In 2023 delisted names have a balance sheet less often');
    expect(text).not.toContain('a value less often');
  });

  it('reads the coverage from the evidence when none is given', () => {
    const el = render({ ...EVIDENCE, coverage: [SHORT] }, null);
    expect(el.textContent).toContain('In 2023 delisted names have a value less often');
  });

  it('stays hidden without data to grade', () => {
    const el = render(null);
    expect(el.querySelector('section')).toBeNull();
  });
});
