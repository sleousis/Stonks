import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';

import type { OutsideChannelView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { OutsideChannels, canSend } from './outside-channels';

const NONE: OutsideChannelView[] = [
  {
    channel: 'webpush',
    available: false,
    needs: 'STONKS_VAPID_PUBLIC_KEY and STONKS_VAPID_PRIVATE_KEY',
  },
  { channel: 'email', available: false, needs: 'STONKS_SMTP_HOST and STONKS_SMTP_FROM' },
  { channel: 'telegram', available: false, needs: 'STONKS_TELEGRAM_BOT_TOKEN' },
];

function render(channels: OutsideChannelView[] | null, admin = false): HTMLElement {
  TestBed.configureTestingModule({
    providers: [{ provide: SessionService, useValue: { isAdmin: signal(admin) } }],
  });
  const fixture = TestBed.createComponent(OutsideChannels);
  fixture.componentRef.setInput('channels', channels);
  fixture.detectChanges();
  return fixture.nativeElement as HTMLElement;
}

describe('OutsideChannels (REQ-NOTIF-PREF-14, REQ-NOTIF-PREF-16)', () => {
  it('says alerts stay in the Inbox, with no server setting for someone who cannot set it', () => {
    const el = render(NONE);
    expect(el.textContent).toContain('Alerts show in your Inbox only');
    expect(el.textContent).toContain('An admin can set them up.');
    expect(el.textContent).not.toContain('STONKS_');
  });

  it('names what to set for an admin', () => {
    const el = render(NONE, true);
    const needs = [...el.querySelectorAll('li')].map((li) =>
      li.textContent?.replace(/\s+/g, ' ').trim(),
    );
    expect(needs).toEqual([
      'Push: STONKS_VAPID_PUBLIC_KEY and STONKS_VAPID_PRIVATE_KEY',
      'Email: STONKS_SMTP_HOST and STONKS_SMTP_FROM',
      'Telegram: STONKS_TELEGRAM_BOT_TOKEN',
    ]);
    expect(el.textContent).not.toContain('An admin can');
  });

  it('names only the missing ones when some work', () => {
    const el = render([{ ...NONE[0], available: true }, NONE[1], NONE[2]]);
    expect(el.textContent).toContain('Not set up on this server: Email, Telegram');
    expect(el.textContent).not.toContain('Inbox only');
  });

  it('shows nothing while every channel works, or before the server answered', () => {
    expect(render([{ ...NONE[0], available: true }]).textContent?.trim()).toBe('');
    expect(canSend(null, 'webpush')).toBe(true);
    expect(canSend(NONE, 'webpush')).toBe(false);
  });
});
