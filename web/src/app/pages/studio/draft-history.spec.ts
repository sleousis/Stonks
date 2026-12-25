import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { DraftRevision, DraftRevisions } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, tick } from '../../../testing/http';
import { makeDraft } from '../../../testing/studio-fixtures';
import { DraftHistory, revisionWords } from './draft-history';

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
    const back = el.querySelectorAll<HTMLButtonElement>('.version button')[1];
    expect(back.getAttribute('aria-label')).toBe('Go back to version 1');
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
    el.querySelectorAll<HTMLButtonElement>('.version button')[0].click();
    await tick(5);
    expect(controller.match(() => true)).toHaveLength(0);
  });
});
