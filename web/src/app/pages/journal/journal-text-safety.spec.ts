import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal, type Type } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { nextRequest, tick } from '../../../testing/http';
import { JournalPlaybooks } from './journal-playbooks';
import { JournalTrades } from './journal-trades';

/**
 * REQ-BOOKS-SEC-1: review text, playbook text and notes are shown as text
 * only. A script payload typed into one is printed, never parsed or run.
 */
const PAYLOAD = '<img src=x onerror="window.__xss=1"><script>window.__xss=1</script>';

function ranPayload(): boolean {
  return (window as unknown as { __xss?: number }).__xss !== undefined;
}

async function settle(fixture: ComponentFixture<unknown>): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await tick(5);
    fixture.detectChanges();
  }
}

function page(items: unknown[]) {
  return { items, total: items.length, limit: 500, offset: 0 };
}

describe('Journal text safety', () => {
  function setup<T>(component: Type<T>) {
    TestBed.configureTestingModule({
      imports: [component],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: SessionService,
          useValue: {
            me: signal(null),
            can: () => false,
            whyNot: () => 'Traders only.',
            csrfToken: () => null,
            status: signal('signed-in'),
          },
        },
      ],
    });
    const controller = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(component);
    fixture.detectChanges();
    return { controller, fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('prints a playbook name and rules holding markup as text', async () => {
    const { controller, fixture, el } = setup(JournalPlaybooks);
    (await nextRequest(controller, '/api/journal/playbooks')).flush(
      page([
        {
          id: 'pb_1',
          name: PAYLOAD,
          description: PAYLOAD,
          archived: false,
          created_at: '2026-03-01T00:00:00Z',
        },
      ]),
    );
    (await nextRequest(controller, '/api/journal/trades')).flush({ ...page([]), total: 3 });
    await settle(fixture);
    const list = el.querySelector('.playbooks')!;
    expect(list.querySelector('.pb-chip')?.textContent).toContain(PAYLOAD);
    expect(list.querySelector('.pb-rules')?.textContent).toContain(PAYLOAD);
    expect(list.querySelector('img, script')).toBeNull();
    expect(ranPayload()).toBe(false);
    controller.verify();
  });

  it('prints the review of a trade that is gone as text', async () => {
    const { controller, fixture, el } = setup(JournalTrades);
    (await nextRequest(controller, '/api/journal/trades')).flush({
      items: [],
      total: 0,
      limit: 25,
      offset: 0,
    });
    (await nextRequest(controller, '/api/journal/orphaned-reviews')).flush(
      page([
        {
          trade_id: 1_000_000_000_001,
          ticker: 'UP.US',
          entry_at: '2026-03-02T00:00:00Z',
          exit_at: null,
          tags: [],
          mistakes: [],
          playbook_id: null,
          playbook_name: null,
          followed_plan: null,
          review: PAYLOAD,
          updated_by: 'user:usr_a',
          updated_at: '2026-03-12T10:00:00+00:00',
        },
      ]),
    );
    await settle(fixture);
    const section = el.querySelector('[aria-labelledby="orphans-title"]')!;
    expect(section.textContent).toContain(PAYLOAD);
    expect(section.querySelector('img, script')).toBeNull();
    expect(ranPayload()).toBe(false);
    controller.verify();
  });
});
