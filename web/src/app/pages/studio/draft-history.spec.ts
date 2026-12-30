import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { DraftRevision, DraftRevisions } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, tick } from '../../../testing/http';
import { makeDraft } from '../../../testing/studio-fixtures';
import { DraftHistory, changeWords, revisionWords } from './draft-history';

function revision(number: number, change: DraftRevision['change'], extra = {}): DraftRevision {
  return {
    number,
    change,
    name: 'RSI dip buyer',
    spec: {},
    source_code: null,
    restored_from: null,
    created_at: '2026-12-01T09:00:00Z',
    updated_at: '2026-12-01T09:00:00Z',
    ...extra,
  };
}

const PAGE: DraftRevisions = {
  items: [revision(3, 'renamed'), revision(2, 'edited'), revision(1, 'created')],
  total: 3,
  limit: 50,
  offset: 0,
  current: 3,
};

describe('DraftHistory (REQ-STRAT-STUDIO-18)', () => {
  let fixture: ComponentFixture<DraftHistory>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    confirm = vi.fn().mockResolvedValue(true);
    TestBed.configureTestingModule({
      imports: [DraftHistory],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ConfirmService, useValue: { confirm } },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(DraftHistory);
    fixture.componentRef.setInput('draft', makeDraft());
    fixture.componentRef.setInput('canEdit', true);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => controller.verify());

  async function open(): Promise<void> {
    const details = el.querySelector('details')!;
    details.open = true;
    details.dispatchEvent(new Event('toggle'));
    fixture.detectChanges();
    (await nextRequest(controller, '/api/studio/drafts/draft_abc123/revisions')).flush(PAGE);
    for (let i = 0; i < 3; i++) {
      await tick(5);
      fixture.detectChanges();
    }
  }

  it('says what made each version', () => {
    expect(revisionWords(revision(1, 'created'))).toBe('Created');
    expect(revisionWords(revision(4, 'restored', { restored_from: 2 }))).toBe(
      'Went back to version 2',
    );
    expect(revisionWords(revision(2, 'renamed', { name: 'X' }))).toBe('Renamed to X');
  });

  it('loads only when opened, newest first, the current one marked', async () => {
    expect(controller.match(() => true)).toHaveLength(0);
    await open();
    const rows = [...el.querySelectorAll('.version')];
    expect(rows.map((r) => r.querySelector('.v-num')!.textContent!.trim())).toEqual([
      '3',
      '2',
      '1',
    ]);
    expect(rows[0].textContent).toContain('Now');
    expect(rows[0].querySelector('button')).toBeNull();
    expect(el.textContent).toContain('3 versions');
  });

  it('goes back to a version after asking, and hands the draft up', async () => {
    const restored = vi.fn();
    fixture.componentInstance.restored.subscribe(restored);
    await open();
    const back = el.querySelector<HTMLButtonElement>('[aria-label="Go back to version 1"]')!;
    back.click();
    await tick();
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Go back to version 1?' }),
    );
    const req = await nextRequest(
      controller,
      '/api/studio/drafts/draft_abc123/revisions/1/restore',
      'POST',
    );
    const next = makeDraft({ updated_at: '2026-12-01T10:00:00Z' });
    req.flush(next);
    await tick(5);
    expect(restored).toHaveBeenCalledWith(next);
  });

  it('does not go back when the person cancels', async () => {
    confirm.mockResolvedValue(false);
    await open();
    el.querySelector<HTMLButtonElement>('[aria-label="Go back to version 2"]')!.click();
    await tick(5);
    expect(controller.match(() => true)).toHaveLength(0);
  });

  it('says the changes of a version and what it was used for (REQ-FLOW-VER-1)', async () => {
    const said = ['One.', 'Two.', 'Three.', 'Four.'].map((en) => ({ en, el: '' }));
    expect(changeWords(revision(2, 'edited', { changes: said }))).toEqual([
      'One.',
      'Two.',
      'And 2 more.',
    ]);
    expect(changeWords(revision(2, 'edited', { changes: said.slice(0, 3) }))).toHaveLength(3);
    expect(changeWords(revision(1, 'created', { changes: [] }))).toEqual(['Created']);
    PAGE.items[1] = revision(2, 'edited', { tested: true, on_trial: true, after_lockbox: true });
    await open();
    const marks = [...el.querySelectorAll('.version')][1].querySelectorAll('.v-mark');
    expect([...marks].map((m) => m.textContent!.trim())).toEqual([
      'On trial',
      'Tested',
      'Made after you looked',
    ]);
  });

  it('compares a version with the one it has now, or another (REQ-FLOW-VER-3)', async () => {
    await open();
    const button = el.querySelector<HTMLButtonElement>(
      '[aria-label="Compare version 1 with another"]',
    )!;
    button.click();
    fixture.detectChanges();
    expect(button.getAttribute('aria-expanded')).toBe('true');
    const first = await nextRequest(controller, '/api/studio/drafts/draft_abc123/compare');
    expect(first.request.urlWithParams).toContain('first=1&second=3');
    const pick = el.querySelector<HTMLSelectElement>('#v-with-1')!;
    pick.value = '2';
    pick.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const second = await nextRequest(controller, '/api/studio/drafts/draft_abc123/compare');
    expect(second.request.urlWithParams).toContain('first=1&second=2');
  });
});
