import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { StrategyVersions } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { nextRequest, tick } from '../../../testing/http';
import { versions } from '../../../testing/version-fixtures';
import { VersionLinks } from './version-links';

const URL = '/api/strategies/mom/version-links';
const OLD = { strategy_id: 'old', strategy_name: 'Old one', status: 'active' as const };

describe('VersionLinks (REQ-LEAD-LIB-7)', () => {
  let fixture: ComponentFixture<VersionLinks>;
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    vi.spyOn(TestBed.inject(SessionService), 'can').mockReturnValue(true);
  });

  afterEach(() => controller.verify());

  async function render(answer: StrategyVersions): Promise<HTMLElement> {
    fixture = TestBed.createComponent(VersionLinks);
    fixture.componentRef.setInput('strategyId', 'mom');
    fixture.detectChanges();
    (await nextRequest(controller, URL)).flush(answer);
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('shows nothing for a strategy with no versions', async () => {
    expect((await render(versions())).textContent!.trim()).toBe('');
  });

  it('names the older and the newer one to every reader, with no way to change them', async () => {
    const el = await render(
      versions({ older: OLD, newer: { ...OLD, strategy_id: 'new', strategy_name: 'New one' } }),
    );
    expect([...el.querySelectorAll('a')].map((a) => a.getAttribute('href'))).toEqual([
      '/strategies/new',
      '/strategies/old',
    ]);
    expect(el.querySelector('button')).toBeNull();
  });

  it('starts on the strategy it was copied from and links it', async () => {
    const el = await render(versions({ can_link: true, candidates: [OLD], suggested: 'old' }));
    expect(el.querySelector('details')!.open).toBe(true);
    expect(el.querySelector('select')!.value).toBe('old');
    el.querySelector<HTMLButtonElement>('button[type=submit]')!.click();
    const req = await nextRequest(controller, URL, 'PUT');
    expect(await new Response(req.request.body as BodyInit).json()).toEqual({ strategy_id: 'old' });
    req.flush(versions({ can_link: true, older: OLD }));
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('It is a newer version of');
  });

  it('waits for a choice when nothing is suggested', async () => {
    const el = await render(versions({ can_link: true, candidates: [OLD] }));
    expect(el.querySelector('details')!.open).toBe(false);
    expect(el.querySelector<HTMLButtonElement>('button[type=submit]')!.disabled).toBe(true);
  });

  it('takes the link back', async () => {
    const el = await render(versions({ can_link: true, older: OLD }));
    el.querySelector('button')!.click();
    (await nextRequest(controller, URL, 'DELETE')).flush(versions({ can_link: true }));
    await tick();
    fixture.detectChanges();
    expect(el.textContent).not.toContain('Old one');
  });
});
