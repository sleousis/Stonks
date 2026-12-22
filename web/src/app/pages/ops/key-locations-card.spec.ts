import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { KeyLocationsView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ADMIN } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { KeyLocationsCard, OWNER_AWAY_URL } from './key-locations-card';

const KEYS = ['backup_keys', 'secret_keys', 'bucket_access'] as const;
const EMPTY: KeyLocationsView = {
  keys: KEYS.map((key) => ({ key, place: null, who_else: null, confirmed_at: null })),
  due: true,
  confirm_by: null,
};
const DONE: KeyLocationsView = {
  keys: KEYS.map((key) => ({
    key,
    place: 'The safe',
    who_else: 'nobody',
    confirmed_at: '2026-12-14T10:00:00Z',
  })),
  due: false,
  confirm_by: '2027-12-14T10:00:00Z',
};

describe('KeyLocationsCard (REQ-OPS-ABS-4)', () => {
  let fixture: ComponentFixture<KeyLocationsCard>;
  let http: HttpTestingController;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  async function setup(view: KeyLocationsView): Promise<void> {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
    const signingIn = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(ADMIN);
    await signingIn;
    fixture = TestBed.createComponent(KeyLocationsCard);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, '/api/key-locations')).flush(view);
    await settle();
  }

  function type(id: string, value: string): void {
    const input = el.querySelector<HTMLInputElement>(`#${id}`)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function fillAll(): void {
    for (const key of KEYS) {
      type(`${key}-place`, 'The safe');
      type(`${key}-who_else`, 'nobody');
    }
  }

  const submit = () => el.querySelector('form')!.dispatchEvent(new Event('submit'));

  afterEach(() => http.verify());

  it('asks for every place, and links the page to print', async () => {
    await setup(EMPTY);
    expect(el.textContent).toContain('Due');
    expect(el.querySelectorAll('input').length).toBe(6);
    expect(el.querySelector('a')!.getAttribute('href')).toBe(OWNER_AWAY_URL);
    submit();
    await settle();
    expect(el.querySelectorAll('[role="alert"]').length).toBe(6);
  });

  it('saves every place and shows it as confirmed', async () => {
    await setup(EMPTY);
    fillAll();
    submit();
    const post = await nextRequest(http, '/api/key-locations/confirm', 'POST');
    const one = { place: 'The safe', who_else: 'nobody' };
    expect(post.request.body).toEqual({ backup_keys: one, secret_keys: one, bucket_access: one });
    post.flush(DONE);
    await settle();
    expect(el.textContent).toContain('Confirmed');
    expect(el.textContent).toContain('Confirm again by');
  });

  it('confirms what is saved in one press', async () => {
    await setup({ ...DONE, due: true });
    submit();
    const post = await nextRequest(http, '/api/key-locations/confirm', 'POST');
    expect(post.request.body.secret_keys.place).toBe('The safe');
    post.flush(DONE);
    await settle();
  });

  it('marks the field that holds a key and keeps what was typed', async () => {
    await setup(EMPTY);
    fillAll();
    type('secret_keys-place', 'a pasted key');
    submit();
    (await nextRequest(http, '/api/key-locations/confirm', 'POST')).flush(
      {
        title: 'Invalid request',
        status: 422,
        detail: 'This looks like a key.',
        errors: [{ field: 'secret_keys.place', code: 'looks_like_a_key', message: 'x' }],
      },
      { status: 422, statusText: 'Unprocessable' },
    );
    await settle();
    expect(el.querySelector('#secret_keys-place-error')?.textContent).toContain('looks like a key');
    expect(el.querySelector<HTMLInputElement>('#backup_keys-place')!.value).toBe('The safe');
  });
});
