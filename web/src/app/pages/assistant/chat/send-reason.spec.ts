import { COPY } from './copy';
import { COUNTER_FROM, MAX_CHARS, type SendContext, sendView } from './send-reason';

const T = Date.UTC(2026, 11, 5, 13, 0);

function c(partial: Partial<SendContext>): SendContext {
  return {
    text: 'hello',
    readyChips: 0,
    pendingUploads: 0,
    online: true,
    block: null,
    running: false,
    otherChatRunning: false,
    now: T,
    timeZone: 'Europe/Berlin',
    locale: 'en-GB',
    ...partial,
  };
}

describe('sendView', () => {
  it('CHAT-CONV-22: Send is disabled only with a visible reason', () => {
    const cases: Partial<SendContext>[] = [
      { text: '' },
      { text: 'x'.repeat(MAX_CHARS + 1) },
      { block: { reason: 'model_offline', until: T + 5000 } },
      { block: { reason: 'rate_limited', until: T + 60_000 } },
      { block: { reason: 'daily_cap', until: Date.UTC(2026, 11, 5, 23, 0) } },
      { block: { reason: 'frozen', until: T + 600_000, text: 'too many changes' } },
      { block: { reason: 'not_configured' } },
      { block: { reason: 'remote_model' } },
    ];
    for (const p of cases) {
      const v = sendView(c(p));
      expect(v.disabled).toBe(true);
      expect(v.reason).toBeTruthy();
    }
    const ok = sendView(c({}));
    expect(ok.disabled).toBe(false);
    expect(ok.reason).toBeNull();
  });

  it('CHAT-CONV-22: the reasons say what to do, with times in Berlin', () => {
    expect(sendView(c({ text: '' })).reason).toBe(COPY['C-SEND-1']);
    expect(
      sendView(c({ block: { reason: 'daily_cap', until: Date.UTC(2026, 11, 5, 23, 0) } })).reason,
    ).toContain('00:00');
    expect(sendView(c({ block: { reason: 'model_offline', until: T + 5000 } })).reason).toContain(
      '5 s',
    );
  });

  it('CHAT-CONV-22: uploads, offline and another chat are notes beside an enabled Send', () => {
    const up = sendView(c({ pendingUploads: 1 }));
    expect(up.disabled).toBe(false);
    expect(up.note).toBe(COPY['C-SEND-2']);
    expect(sendView(c({ online: false })).note).toBe(COPY['C-SEND-4']);
    expect(sendView(c({ otherChatRunning: true })).note).toBe(COPY['C-SEND-8']);
  });

  it('CHAT-CONV-3: Send becomes Queue with text and Stop when empty while a turn runs; Stop is never disabled', () => {
    expect(sendView(c({ running: true })).mode).toBe('queue');
    const stop = sendView(c({ running: true, text: '' }));
    expect(stop.mode).toBe('stop');
    expect(stop.disabled).toBe(false);
    expect(
      sendView(c({ running: true, text: '', block: { reason: 'not_configured' } })).disabled,
    ).toBe(false);
  });

  it('CHAT-CONV-6: the counter shows from 80% of the limit', () => {
    expect(sendView(c({ text: 'x'.repeat(COUNTER_FROM - 1) })).counter).toBeNull();
    expect(sendView(c({ text: 'x'.repeat(COUNTER_FROM) })).counter).toBe('6,400 of 8,000');
    expect(sendView(c({ text: 'x'.repeat(MAX_CHARS + 1) })).over).toBe(true);
  });

  it('CHAT-CONV-22: chips alone can be sent', () => {
    expect(sendView(c({ text: '', readyChips: 1 })).disabled).toBe(false);
  });

  it('CHAT-QUEUE-1: at the 10-row limit Queue is disabled with the limit as its reason', () => {
    const v = sendView(c({ running: true, queueFull: true }));
    expect(v.mode).toBe('queue');
    expect(v.disabled).toBe(true);
    expect(v.reason).toBe(COPY['C-QUEUE-full']);
    expect(sendView(c({ running: true, text: '', queueFull: true })).mode).toBe('stop');
  });

  it('CHAT-PHONE-17, CHAT-CONV-24: offline, a failed status check does not block Send; the message waits instead', () => {
    const v = sendView(c({ online: false, block: { reason: 'model_offline', until: T + 5000 } }));
    expect(v.disabled).toBe(false);
    expect(v.reason).toBeNull();
    expect(v.note).toBe(COPY['C-SEND-4']);
  });

  it('CHAT-PHONE-17: offline, a known block such as the daily cap still holds', () => {
    const v = sendView(
      c({ online: false, block: { reason: 'daily_cap', until: Date.UTC(2026, 11, 5, 23, 0) } }),
    );
    expect(v.disabled).toBe(true);
  });
});
