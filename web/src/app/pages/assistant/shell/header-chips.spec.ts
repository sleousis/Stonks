import { TestBed } from '@angular/core/testing';

import { COPY } from './copy';
import { HeaderChips, envelopeText } from './header-chips';
import { chat, status } from './testing';

function render(inputs: Record<string, unknown>) {
  const fixture = TestBed.createComponent(HeaderChips);
  for (const [k, v] of Object.entries(inputs)) fixture.componentRef.setInput(k, v);
  fixture.detectChanges();
  return { fixture, el: fixture.nativeElement as HTMLElement };
}

describe('HeaderChips', () => {
  it('CHAT-CONV-23 and CHAT-SAFE-6: shows the envelope, skill, portfolio with stamp, model and context', () => {
    const { el } = render({
      status: status(),
      researchOnly: false,
      chat: chat('a', '2026-12-06T08:00:00Z', {
        skillName: 'review',
        portfolioName: 'Main',
        portfolioLive: true,
        thinking: true,
      }),
      contextPct: 62,
    });
    const text = el.textContent!;
    expect(text).toContain(COPY['C-ENV-2']);
    expect(text).toContain('review');
    expect(text).toContain('Main');
    expect(el.querySelector('app-mode-stamp')).not.toBeNull();
    expect(text).toContain('Context 62%');
  });

  it('CHAT-SAFE-6: a viewer or a halted desk reads Research only; no skill reads No skill', () => {
    const { el } = render({
      status: status(),
      researchOnly: true,
      chat: chat('a', '2026-12-06T08:00:00Z'),
    });
    expect(el.textContent).toContain(COPY['C-ENV-1']);
    expect(el.textContent).toContain(COPY['C-HEAD-1']);
  });

  it('CHAT-SKILL-12: a deleted pinned skill reads Skill deleted, never its old name', () => {
    const { el } = render({
      status: status(),
      researchOnly: false,
      chat: chat('a', '2026-12-06T08:00:00Z', { skillName: null, skillDeleted: true }),
    });
    const chip = el.querySelector('button.chip.gone')!;
    expect(chip.textContent).toContain(COPY['C-HEAD-1-GONE']);
    expect(el.textContent).not.toContain(COPY['C-HEAD-1']);
  });

  it('CHAT-SAFE-6: a freeze reads Paused until HH:MM with the reason', () => {
    const s = status({
      envelope: {
        mode: 'frozen',
        frozenUntil: '2026-12-06T13:30:00Z',
        reason: 'admin review',
        liveSuggestions: false,
        researchWrites: [],
      },
    });
    expect(envelopeText(s, true, 'Europe/Berlin')).toBe('Paused until 14:30: admin review');
  });

  it('CHAT-CONV-23: each chip opens its sheet in one tap', () => {
    const { el, fixture } = render({ status: status(), chat: chat('a', '2026-12-06T08:00:00Z') });
    const seen: string[] = [];
    fixture.componentInstance.opened.subscribe((s) => seen.push(s));
    for (const b of el.querySelectorAll<HTMLButtonElement>('button.chip')) b.click();
    expect(seen).toEqual(['envelope', 'skill', 'model', 'more']);
  });

  it('CHAT-CONV-23: the skill, portfolio and Thinking chips are removed in one tap', () => {
    const { el, fixture } = render({
      status: status(),
      chat: chat('a', '2026-12-06T08:00:00Z', {
        skillName: 'review',
        portfolioName: 'Main',
        thinking: true,
      }),
    });
    const removed: string[] = [];
    fixture.componentInstance.removed.subscribe((s) => removed.push(s));
    const buttons = [...el.querySelectorAll<HTMLButtonElement>('button.remove')];
    expect(buttons.map((b) => b.getAttribute('aria-label'))).toEqual([
      'Remove skill review',
      'Unpin portfolio Main',
      'Turn Thinking off',
    ]);
    for (const b of buttons) b.click();
    expect(removed).toEqual(['skill', 'portfolio', 'thinking']);
  });

  it('CHAT-CONV-23: nothing to remove shows no remove buttons', () => {
    const { el } = render({ status: status(), chat: chat('a', '2026-12-06T08:00:00Z') });
    expect(el.querySelectorAll('button.remove')).toHaveLength(0);
  });

  it('spec 9.8: with the keyboard open the row is one summary chip', () => {
    const { el } = render({
      status: status(),
      chat: chat('a', '2026-12-06T08:00:00Z', { portfolioName: 'Main' }),
      compact: true,
    });
    expect(el.querySelectorAll('button')).toHaveLength(1);
    expect(el.textContent).toContain('Main PAPER');
  });

  it('CHAT-SAFE-6: the phone row keeps what the assistant may do in sight, then More', () => {
    const { el, fixture } = render({
      status: status(),
      chat: chat('a', '2026-12-06T08:00:00Z'),
      phoneRow: true,
    });
    const buttons = [...el.querySelectorAll<HTMLButtonElement>('button')];
    expect(buttons.map((b) => b.getAttribute('aria-label'))).toEqual([
      expect.stringMatching(/^What the assistant can do: /),
      'Chat settings: No skill',
    ]);
    const seen: string[] = [];
    fixture.componentInstance.opened.subscribe((s) => seen.push(s));
    for (const b of buttons) b.click();
    expect(seen).toEqual(['envelope', 'more']);
  });

  it('CHAT-A11Y-2: every chip has a name', () => {
    const { el } = render({ status: status(), chat: chat('a', '2026-12-06T08:00:00Z') });
    for (const b of el.querySelectorAll('button'))
      expect((b.getAttribute('aria-label') ?? b.textContent ?? '').trim()).toBeTruthy();
  });

  it('CHAT-A11Y-24: the model chip name contains its visible text (label in name)', () => {
    const { el } = render({ status: status(), chat: chat('a', '2026-12-06T08:00:00Z') });
    const chip = [...el.querySelectorAll('button')].find((b) =>
      b.textContent!.includes('qwen3.5'),
    )!;
    const squash = (t: string) => t.replace(/\s+/g, ' ').trim();
    const visible = squash(
      [...chip.querySelectorAll('span:not(.visually-hidden)')].map((x) => x.textContent).join(' '),
    );
    const name = squash(chip.getAttribute('aria-label') ?? chip.textContent!);
    expect(visible).toBe('qwen3.5:9b-q4_K_M Tools Images Thinking');
    expect(name).toContain(visible);
    expect(name.startsWith('Model')).toBe(true);
  });

  it('CHAT-LIST-11: a pinned portfolio deleted or archived since reads "No longer exists"', () => {
    const { el } = render({
      status: status(),
      chat: chat('a', '2026-12-06T08:00:00Z', { portfolioName: 'Old', portfolioGone: true }),
    });
    const chip = [...el.querySelectorAll<HTMLButtonElement>('button.chip')].find((b) =>
      b.textContent?.includes('Old'),
    );
    expect(chip?.textContent).toContain('No longer exists');
    expect(chip?.getAttribute('aria-label')).toBe('Portfolio: Old, no longer exists');
    expect(chip?.querySelector('app-mode-stamp')).toBeNull();
  });
});
