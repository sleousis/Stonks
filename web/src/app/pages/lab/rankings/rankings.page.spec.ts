import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { TRADER, VIEWER } from '../../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../../testing/http';
import type { RankingSystemView } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { SessionService } from '../../../core/auth/session.service';
import { RankingsPage } from './rankings.page';

const RANKING: RankingSystemView = {
  id: 'rks_1a',
  name: 'Trend first',
  version: 2,
  factor_count: 1,
  origin_id: 'rks_1a',
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-02T10:00:00Z',
  spec: {
    missing: 'middle',
    root: {
      kind: 'group',
      name: '',
      weight: 1,
      children: [{ kind: 'factor', factor: 'mom_12_1', weight: 1, direction: 'higher' }],
    },
  },
};

describe('RankingsPage', () => {
  async function open(rankings: RankingSystemView[], who = TRADER): Promise<HTMLElement> {
    TestBed.configureTestingModule({
      imports: [RankingsPage],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    const controller = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(who);
    await loading;
    const fixture = TestBed.createComponent(RankingsPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/factors/rankings')).flush(page(rankings));
    await tick(5);
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  it('lists your rankings and offers a new one', async () => {
    const el = await open([RANKING]);
    expect(el.querySelector('a[href="/lab/rankings/rks_1a"]')!.textContent).toContain(
      'Trend first',
    );
    expect(el.querySelector('a[href="/lab/rankings/new"]')).toBeTruthy();
  });

  it('says what a ranking is when there is none yet', async () => {
    const el = await open([]);
    expect(el.textContent).toContain('No rankings yet');
    expect(el.textContent).toContain('A ranking scores every name from 0 to 100');
    expect(el.querySelector('a[href="/lab/rankings/new"]')).toBeTruthy();
  });

  it('offers a viewer no new ranking', async () => {
    const el = await open([], VIEWER);
    expect(el.textContent).toContain('No rankings yet');
    expect(el.querySelector('a[href="/lab/rankings/new"]')).toBeNull();
  });
});
