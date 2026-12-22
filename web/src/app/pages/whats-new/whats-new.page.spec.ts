import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { MeView, WhatsNewNoteView } from '../../api/models';
import { WhatsNewService } from '../../api/whats-new.service';
import { type Permission, allowed } from '../../core/auth/permissions';
import { SessionService } from '../../core/auth/session.service';
import { FeatureFlagsService } from '../../core/features/feature-flags.service';
import { activeLanguage } from '../../core/i18n/language';
import { loadGreek } from '../../core/i18n/translate';
import { WhatsNewDot } from '../../core/whats-new/whats-new-dot';
import { StopTradingVisibility } from '../../shell/stop-visibility';
import { TRADER, VIEWER } from '../../../testing/auth-fixtures';
import { tick } from '../../../testing/http';
import { FIRST_NOTES, WhatsNewPage } from './whats-new.page';
import { byDay, firstDays, versionName } from './whats-new-view';

function note(id: string, more: Partial<WhatsNewNoteView> = {}): WhatsNewNoteView {
  return {
    id,
    date: id.slice(0, 10),
    kind: 'new',
    title: { en: `Title ${id}`, el: `Τίτλος ${id}` },
    body: { en: 'You can do this now.', el: 'Μπορείτε πλέον να το κάνετε.' },
    audience: 'everyone',
    link: null,
    version: null,
    seen: true,
    ...more,
  };
}

const NOTES = [
  note('2026-12-08-b', { link: '/orders', kind: 'better', seen: false }),
  note('2026-12-08-a', { audience: 'admins', kind: 'fixed' }),
  note('2026-12-05-welcome', { version: '1.0.0', link: '/lab' }),
];

describe("What's new page (REQ-UX-NEWS-1)", () => {
  const me = signal<MeView | null>(TRADER);
  const assistant = signal(true);
  const declined = signal(false);
  const list = vi.fn();
  const markSeen = vi.fn();

  beforeEach(() => {
    me.set(TRADER);
    assistant.set(true);
    declined.set(false);
    list.mockReset().mockResolvedValue({ notes: NOTES, unseen: 1 });
    markSeen.mockReset().mockResolvedValue(undefined);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: WhatsNewService, useValue: { list } },
        { provide: WhatsNewDot, useValue: { markSeen } },
        {
          provide: SessionService,
          useValue: {
            me,
            consentDeclined: declined,
            canRead: () => true,
            isAdmin: () => me()?.role === 'admin',
            can: (p: Permission) => allowed(me(), p),
          },
        },
        { provide: FeatureFlagsService, useValue: { on: () => assistant() } },
        { provide: StopTradingVisibility, useValue: { show: () => true } },
      ],
    });
  });

  afterEach(() => activeLanguage.set('en'));

  async function render() {
    const fixture = TestBed.createComponent(WhatsNewPage);
    fixture.detectChanges();
    await tick();
    await fixture.whenStable();
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  const texts = (el: HTMLElement, selector: string) =>
    [...el.querySelectorAll(selector)].map((n) => n.textContent?.replace(/\s+/g, ' ').trim());

  it('groups the notes by day, with a version only where one came out', async () => {
    const { el } = await render();
    expect(el.querySelector('h1')?.textContent).toBe("What's new");
    expect(texts(el, 'h2')).toHaveLength(2);
    expect(texts(el, 'h2')[0]).toContain('December');
    expect(texts(el, '.version')).toEqual(['Version 1.0']);
    expect(el.querySelectorAll('section')[1].querySelector('.version')).not.toBeNull();
    expect(texts(el, '.kind')).toEqual(['Better', 'Fixed', 'New']);
    expect(texts(el, '.admins')).toEqual(['For admins']);
  });

  it('saves nothing for someone who only reads after a no to new terms', async () => {
    declined.set(true);
    const { el } = await render();
    expect(texts(el, 'h3')).not.toHaveLength(0);
    expect(markSeen).not.toHaveBeenCalled();
  });

  it('marks the notes it showed as seen, and says in words which were new', async () => {
    const { el } = await render();
    expect(markSeen).toHaveBeenCalledExactlyOnceWith(['2026-12-08-b']);
    expect(texts(el, 'h3')[0]).toBe('Title 2026-12-08-b (not seen before)');
    expect(el.querySelectorAll('.unseen-dot')).toHaveLength(1);
  });

  it('links to the page in the app by its menu name', async () => {
    const { el } = await render();
    expect(texts(el, '.note a')).toEqual(['Open Orders', 'Open Lab']);
    expect(el.querySelector('.note a')?.getAttribute('href')).toBe('/orders');
  });

  it('links nowhere a person cannot go', async () => {
    me.set(VIEWER);
    assistant.set(false);
    list.mockResolvedValue({
      notes: [note('2026-12-08-a', { link: '/assistant' }), NOTES[2]],
      unseen: 0,
    });
    const { el } = await render();
    expect(el.querySelectorAll('.note')).toHaveLength(2);
    expect(el.querySelectorAll('.note a')).toHaveLength(0);
  });

  it('follows the console language at once', async () => {
    const { fixture, el } = await render();
    await loadGreek();
    activeLanguage.set('el');
    fixture.detectChanges();
    expect(el.querySelector('h1')?.textContent).toBe('Τι νέο υπάρχει');
    expect(texts(el, 'h3')[1]).toBe('Τίτλος 2026-12-08-a');
    expect(texts(el, '.version')).toEqual(['Έκδοση 1.0']);
  });

  it('shows loading, then a plain empty state', async () => {
    let answer: (v: unknown) => void = () => undefined;
    list.mockReturnValue(new Promise((r) => (answer = r)));
    // Not render(): it waits for the notes, and here they are still on their way.
    const fixture = TestBed.createComponent(WhatsNewPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    answer({ notes: [], unseen: 0 });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('app-empty-state')?.textContent).toContain('Nothing new yet');
    expect(markSeen.mock.calls.flat(2)).toEqual([]);
  });

  it('says when it failed and tries again', async () => {
    list.mockRejectedValueOnce(new Error('offline'));
    const { fixture, el } = await render();
    const retry = el.querySelector<HTMLButtonElement>('app-error-state button')!;
    retry.click();
    await tick();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(el.querySelectorAll('.note')).toHaveLength(3);
  });

  it('keeps older updates behind a button', async () => {
    const days = Array.from({ length: FIRST_NOTES + 5 }, (_, i) =>
      note(
        `2026-${String(12 - Math.floor(i / 28)).padStart(2, '0')}-${String(28 - (i % 28)).padStart(2, '0')}-n`,
      ),
    );
    list.mockResolvedValue({ notes: days, unseen: 0 });
    const { fixture, el } = await render();
    expect(el.querySelectorAll('.note')).toHaveLength(FIRST_NOTES);
    el.querySelector<HTMLButtonElement>('.older')!.click();
    fixture.detectChanges();
    expect(el.querySelectorAll('.note')).toHaveLength(FIRST_NOTES + 5);
    expect(el.querySelector('.older')).toBeNull();
  });
});

describe('the view helpers', () => {
  it('names a release the short way and a fix release in full', () => {
    expect(versionName('1.0.0')).toBe('1.0');
    expect(versionName('1.0.1')).toBe('1.0.1');
    expect(versionName('2.10.0')).toBe('2.10');
  });

  it('never cuts a day in two', () => {
    const days = byDay(NOTES);
    expect(days.map((d) => [d.date, d.version, d.notes.length])).toEqual([
      ['2026-12-08', null, 2],
      ['2026-12-05', '1.0', 1],
    ]);
    expect(firstDays(days, 1)).toHaveLength(1);
    expect(firstDays(days, 3)).toHaveLength(2);
  });
});
