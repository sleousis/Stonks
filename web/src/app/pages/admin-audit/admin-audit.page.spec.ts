import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { auditQuery } from '../../api/audit.service';
import type { AuditEntryView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, page, tick } from '../../../testing/http';
import {
  AdminAuditPage,
  actionGroups,
  actorLabel,
  credentialLabel,
  detailsLabel,
  objectLabel,
} from './admin-audit.page';

const ROW: AuditEntryView = {
  id: 7,
  created_at: '2026-12-06T10:00:00+00:00',
  actor: 'user:u_1',
  actor_name: 'Ann',
  action: 'auth.password.change',
  target_kind: 'user',
  target_id: 'u_1',
  target_name: 'Ann',
  portfolio_id: null,
  portfolio_name: null,
  ip: '127.0.0.1',
  credential_kind: 'token',
  credential_id: 'tok_1a2b',
  details: '{}',
};

describe('AdminAuditPage', () => {
  let fixture: ComponentFixture<AdminAuditPage>;
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function render(rows: AuditEntryView[] = [ROW]) {
    fixture = TestBed.createComponent(AdminAuditPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/audit')).flush(page(rows));
    (await nextRequest(controller, '/api/audit/facets')).flush({
      actions: ['auth.mfa.enrol', 'auth.password.change', 'subscription.mode'],
      target_kinds: ['portfolio', 'user'],
    });
    (await nextRequest(controller, '/api/auth/users')).flush(
      page([{ id: 'u_1', display_name: 'Ann' }]),
    );
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('lists recorded actions with the person and the object', async () => {
    const el = await render();
    expect(el.textContent).toContain('1 action recorded.');
    expect(el.textContent).toContain('Ann');
    expect(el.textContent).toContain('auth.password.change');
    expect(el.textContent).toContain('user Ann');
    expect(el.textContent).toContain('API token tok_1a2b');
    const groups = [...el.querySelectorAll('#audit-action optgroup[label="Groups"] option')];
    expect(groups.map((o) => o.textContent?.trim())).toEqual(['auth.*', 'subscription.*']);
  });

  it('applies the filters as query parameters and starts from the first page', async () => {
    const el = await render();
    const select = el.querySelector<HTMLSelectElement>('#audit-person')!;
    select.value = select.options[1].value;
    select.dispatchEvent(new Event('change'));
    const since = el.querySelector<HTMLInputElement>('#audit-since')!;
    since.value = '2026-12-01';
    since.dispatchEvent(new Event('input'));
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/audit');
    expect(req.request.url).toContain('user_id=u_1');
    expect(req.request.url).toContain('since=2026-12-01');
    expect(req.request.url).toContain('offset=0');
    req.flush(page([]));
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Nothing matches these filters.');
  });

  it('labels', () => {
    expect(credentialLabel({ credential_kind: null, credential_id: null })).toBe('');
    expect(credentialLabel({ credential_kind: 'session', credential_id: 'ab12' })).toBe(
      'Console sign-in',
    );
    expect(actorLabel(ROW)).toBe('Ann');
    expect(actorLabel({ actor: 'service:scheduler', actor_name: null })).toBe('service: scheduler');
    expect(objectLabel({ target_kind: 'user', target_id: null, target_name: null })).toBe('user');
    expect(
      objectLabel({ target_kind: 'portfolio', target_id: 'pf_abcdef12', target_name: null }),
    ).toBe('portfolio');
    const row = { portfolio_id: 'pf_abcdef12', portfolio_name: 'Growth' };
    expect(detailsLabel({ ...row, details: '{}' })).toBe('');
    expect(detailsLabel({ ...row, details: '{"hidden": "Only the owner reads this."}' })).toBe(
      'Only the owner reads the details.',
    );
    expect(detailsLabel({ ...row, details: '{"p": "pf_abcdef12", "s": "sub_123456aa"}' })).toBe(
      '{"p": "Growth", "s": "…"}',
    );
    expect(actionGroups(['b.x', 'a.y', 'a.z', 'plain'])).toEqual(['a.', 'b.']);
  });

  it('builds the API query without empty filters', () => {
    expect(auditQuery({ userId: 'u_1', action: '', since: null, targetId: ' t ' })).toEqual({
      user_id: 'u_1',
      target_id: 't',
    });
  });
});
