import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ThemeService } from '../theme/theme.service';
import { PrivacyService } from '../privacy/privacy.service';
import { lastPreview, rememberPreview } from '../../pages/going-live/preview-memory';
import { readAdvancedOpen, writeAdvancedOpen } from '../../pages/lab/lab-memory';
import { recallScroll, rememberScroll } from '../../pages/assistant/chat/chat-view';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';

/**
 * Pins the keys and stored values of console preferences that had no spec of
 * their own, so saved browsers keep their choices across refactors.
 */

function blockStorage(): void {
  for (const m of ['getItem', 'setItem', 'removeItem'] as const) {
    vi.spyOn(Storage.prototype, m).mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
  }
}

describe('stored console preferences', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    localStorage.clear();
    sessionStorage.clear();
    delete document.documentElement.dataset['theme'];
    delete document.documentElement.dataset['privacy'];
  });

  describe('theme', () => {
    it('reads stonks.theme and keeps only light or dark', () => {
      localStorage.setItem('stonks.theme', 'dark');
      expect(TestBed.inject(ThemeService).mode()).toBe('dark');
    });

    it('an unknown value reads as system', () => {
      localStorage.setItem('stonks.theme', 'purple');
      expect(TestBed.inject(ThemeService).mode()).toBe('system');
    });

    it('writes the mode and removes the key for system', () => {
      const theme = TestBed.inject(ThemeService);
      theme.setMode('light');
      TestBed.tick();
      expect(localStorage.getItem('stonks.theme')).toBe('light');
      theme.setMode('system');
      TestBed.tick();
      expect(localStorage.getItem('stonks.theme')).toBeNull();
    });

    it('blocked storage still applies the theme', () => {
      blockStorage();
      const theme = TestBed.inject(ThemeService);
      expect(theme.mode()).toBe('system');
      theme.setMode('dark');
      TestBed.tick();
      expect(document.documentElement.dataset['theme']).toBe('dark');
    });
  });

  describe('privacy', () => {
    it('stores on as "on" and removes the key when off', () => {
      const privacy = TestBed.inject(PrivacyService);
      privacy.set(true);
      expect(localStorage.getItem('stonks.privacy')).toBe('on');
      privacy.set(false);
      expect(localStorage.getItem('stonks.privacy')).toBeNull();
    });

    it('blocked storage reads as shown and never throws', () => {
      blockStorage();
      const privacy = TestBed.inject(PrivacyService);
      expect(privacy.hidden()).toBe(false);
      expect(() => privacy.set(true)).not.toThrow();
      expect(privacy.hidden()).toBe(true);
    });
  });

  describe('going live preview memory', () => {
    it('keeps the time per portfolio under stonks.preview.<id>', () => {
      rememberPreview('pf_1', '2026-12-01T10:00:00.000Z');
      expect(localStorage.getItem('stonks.preview.pf_1')).toBe('2026-12-01T10:00:00.000Z');
      expect(lastPreview('pf_1')).toBe('2026-12-01T10:00:00.000Z');
      expect(lastPreview('pf_2')).toBeNull();
    });

    it('blocked storage reads as never previewed', () => {
      blockStorage();
      expect(() => rememberPreview('pf_1')).not.toThrow();
      expect(lastPreview('pf_1')).toBeNull();
    });
  });

  describe('lab advanced section', () => {
    it('stores open or closed', () => {
      writeAdvancedOpen(true);
      expect(localStorage.getItem('stonks.lab.advanced')).toBe('open');
      expect(readAdvancedOpen()).toBe(true);
      writeAdvancedOpen(false);
      expect(localStorage.getItem('stonks.lab.advanced')).toBe('closed');
      expect(readAdvancedOpen()).toBe(false);
    });

    it('falls back to the old view key only when the new key is missing', () => {
      localStorage.setItem('stonks.lab.view', 'advanced');
      expect(readAdvancedOpen()).toBe(true);
      localStorage.setItem('stonks.lab.advanced', 'closed');
      expect(readAdvancedOpen()).toBe(false);
      localStorage.setItem('stonks.lab.advanced', 'junk');
      expect(readAdvancedOpen()).toBe(false);
    });

    it('blocked storage reads as closed', () => {
      blockStorage();
      expect(readAdvancedOpen()).toBe(false);
      expect(() => writeAdvancedOpen(true)).not.toThrow();
    });
  });

  describe('chat scroll positions', () => {
    it('keeps rounded positions per chat in one sessionStorage map', () => {
      rememberScroll('c1', 120.6);
      rememberScroll('c2', 40);
      expect(JSON.parse(sessionStorage.getItem('stonks.assistant.scroll')!)).toEqual({
        c1: 121,
        c2: 40,
      });
      expect(recallScroll('c1')).toBe(121);
      expect(recallScroll('c3')).toBeNull();
      expect(localStorage.getItem('stonks.assistant.scroll')).toBeNull();
    });

    it('a broken map recalls nothing', () => {
      sessionStorage.setItem('stonks.assistant.scroll', 'null');
      expect(recallScroll('c1')).toBeNull();
      sessionStorage.setItem('stonks.assistant.scroll', '{"c1":"x"}');
      expect(recallScroll('c1')).toBeNull();
    });

    it('blocked storage never throws', () => {
      blockStorage();
      expect(() => rememberScroll('c1', 10)).not.toThrow();
      expect(recallScroll('c1')).toBeNull();
    });
  });

  describe('data table sort and filters', () => {
    interface Row {
      ticker: string;
    }
    const columns: TableColumn<Row>[] = [{ key: 'ticker', label: 'Ticker' }];

    @Component({
      selector: 'app-host',
      imports: [DataTable],
      template: `<app-data-table
        [rows]="rows"
        [columns]="columns"
        caption="T"
        storageKey="pinned"
      />`,
    })
    class Host {
      rows: Row[] = [{ ticker: 'a' }, { ticker: 'b' }];
      columns = columns;
    }

    it('reads and writes stonks.table.<key> as JSON', async () => {
      localStorage.setItem(
        'stonks.table.pinned',
        JSON.stringify({ sort: { key: 'ticker', dir: 'desc' }, facets: {} }),
      );
      const fixture = TestBed.createComponent(Host);
      await fixture.whenStable();
      const first = fixture.nativeElement.querySelector('tbody tr td')?.textContent?.trim();
      expect(first).toBe('b');
      expect(JSON.parse(localStorage.getItem('stonks.table.pinned')!)).toEqual({
        sort: { key: 'ticker', dir: 'desc' },
        facets: {},
      });
    });

    it('a broken stored value is ignored', async () => {
      localStorage.setItem('stonks.table.pinned', '{oops');
      const fixture = TestBed.createComponent(Host);
      await fixture.whenStable();
      const first = fixture.nativeElement.querySelector('tbody tr td')?.textContent?.trim();
      expect(first).toBe('a');
    });

    it('blocked storage still renders', async () => {
      blockStorage();
      const fixture = TestBed.createComponent(Host);
      await fixture.whenStable();
      expect(fixture.nativeElement.querySelectorAll('tbody tr').length).toBe(2);
    });
  });
});
