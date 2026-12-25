import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { DrainStatus } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, tick } from '../../../testing/http';
import { RestartCard } from './restart-card';

const NOW = '2026-12-13T10:00:00Z';

function drain(patch: Partial<DrainStatus> = {}): DrainStatus {
  return {
    id: 'd1',
    state: 'draining',
    origin: 'console',
    reason: 'new disk',
    started_at: NOW,
    deadline_at: '2026-12-13T10:10:00Z',
    expires_at: '2026-12-13T10:15:00Z',
    items: [
      {
        participant: 'jobs',
        kind: 'lab_run',
        label: 'lab run Momentum',
        state: 'busy',
        owner: 'Ana',
        since: NOW,
      },
      { participant: 'chat', kind: 'chat', label: 'chats', state: 'quiet' },
    ],
    blockers: [],
    force: false,
    ...patch,
  };
}

describe('RestartCard (REQ-OPS-CD-55, CD-56)', () => {
  let fixture: ComponentFixture<RestartCard>;
  let http: HttpTestingController;
  const confirm = vi.fn();

  beforeEach(() => {
    confirm.mockReset().mockResolvedValue('new disk');
    TestBed.configureTestingModule({
      providers: [
        provideApi(),
        provideHttpClientTesting(),
        { provide: ConfirmService, useValue: { confirmWithReason: confirm } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(RestartCard);
    fixture.detectChanges();
  });

  const el = () => fixture.nativeElement as HTMLElement;
  const button = (text: string) =>
    [...el().querySelectorAll('button')].find((b) => b.textContent?.trim() === text);

  async function settle(): Promise<void> {
    await tick(5);
    fixture.detectChanges();
  }

  async function show(status: DrainStatus | null): Promise<void> {
    const get = await nextRequest(http, '/api/ops/drain');
    if (status) get.flush(status);
    else get.flush(null, { status: 204, statusText: 'No Content' });
    await settle();
  }

  it('asks why, then prepares a restart that leaves by itself', async () => {
    await show(null);
    expect(button('Force the restart')).toBeUndefined();
    button('Restart')!.click();
    const post = await nextRequest(http, '/api/ops/drain', 'POST');
    // no deadline: the server's own setting applies
    expect(post.request.body).toEqual({
      origin: 'console',
      reason: 'new disk',
      exit_when_drained: true,
    });
    post.flush(drain());
    await show(drain());
    const text = el().textContent!;
    expect(text).toContain('Preparing to restart: "new disk"');
    expect(text).toContain('lab run Momentum');
    expect(text).toContain('Ana, since');
    expect(text).not.toContain('chats');
    expect(button('Restart')).toBeUndefined();
  });

  it('names when a running job should end (REQ-OPS-CD-59)', async () => {
    const [busy, ...rest] = drain().items ?? [];
    await show(drain({ items: [{ ...busy!, eta: '2026-12-13T10:25:00Z' }, ...rest] }));
    expect(el().textContent).toContain('done about');
  });

  it('sends nothing when the dialog is cancelled', async () => {
    confirm.mockResolvedValue(null);
    await show(null);
    button('Restart')!.click();
    await settle();
    expect(http.match((r) => r.method === 'POST')).toHaveLength(0);
  });

  it('cancels a restart under way', async () => {
    await show(drain());
    button('Cancel the restart')!.click();
    (await nextRequest(http, '/api/ops/drain/cancel', 'POST')).flush(drain());
    await show(drain({ state: 'cancelled', ended_at: NOW }));
    expect(el().textContent).toContain('The last restart was cancelled');
    expect(button('Restart')).toBeTruthy();
  });

  it('forces only with a reason and the typed phrase', async () => {
    await show(drain());
    button('Force the restart')!.click();
    const post = await nextRequest(http, '/api/ops/drain/force', 'POST');
    expect(confirm.mock.calls[0][0]).toEqual(
      expect.objectContaining({ tone: 'danger', typedConfirmation: 'FORCE RESTART' }),
    );
    expect(post.request.body).toEqual({ reason: 'new disk', confirmation: 'FORCE RESTART' });
    post.flush(drain({ force: true }));
    await show(drain({ force: true }));
    expect(button('Force the restart')!.disabled).toBe(true);
    expect(el().textContent).toContain('Forced');
  });

  it('says why the last restart was put off', async () => {
    await show(
      drain({
        state: 'expired',
        ended_at: NOW,
        blockers: [{ kind: 'lab_run', label: 'lab run Momentum is running' }],
      } as Partial<DrainStatus>),
    );
    const last = el().querySelector('[data-testid="restart-last"]')!;
    expect(last.textContent).toContain('lab run Momentum is running. Nothing was stopped.');
    expect(last.getAttribute('data-tone')).toBe('warn');
  });

  it('waits while the app is away', async () => {
    await show(drain({ state: 'exiting' }));
    expect(button('Cancel the restart')).toBeUndefined();
    const poll = await nextRequest(http, '/api/ops/drain', 'GET', 5000);
    poll.error(new ProgressEvent('error'));
    await settle();
    expect(el().querySelector('[data-testid="restart-away"]')).toBeTruthy();
    expect(button('Restart')).toBeUndefined();
  }, 10_000);

  it('shows what continued after the restart', async () => {
    const get = await nextRequest(http, '/api/ops/drain');
    get.flush(drain({ state: 'exited', ended_at: NOW }));
    (await nextRequest(http, '/api/ops/drain/resume-report')).flush({
      drain_id: 'd1',
      complete: true,
      items: [{ kind: 'ingest', label: 'prices', paused_as: 'parked', outcome: 'resumed' }],
    });
    await settle();
    expect(el().textContent).toContain('Continued');
    expect(el().textContent).toContain('prices');
    expect(button('Restart')).toBeTruthy();
  });
});
