import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { AssistantService } from '../../../api/assistant.service';
import type { AssistantStatusView } from '../../../api/models';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { tick } from '../../../../testing/http';
import {
  AssistantMetricsPage,
  caseWords,
  evalPill,
  evalWords,
  pct,
  roleWords,
  tokens,
} from './metrics.page';

const ROWS = [
  {
    model: 'qwen3.5:9b',
    promptVersion: 'v4',
    turns: 120,
    medianTtftS: 1.2,
    tokensPerS: 38.4,
    thumbsDownRate: 0.05,
    unverifiedShare: 0.125,
  },
];

function status(over: Partial<AssistantStatusView> = {}): AssistantStatusView {
  return {
    configured: true,
    model: 'qwen3.5:9b',
    reachable: true,
    loaded: true,
    gpuShare: 1,
    effectiveContext: 32768,
    eval: { verified: true, lastRunAt: '2026-12-10T09:00:00Z', passRate: 0.92 },
    ...over,
  } as AssistantStatusView;
}

function api(over: Record<string, unknown> = {}) {
  return {
    metrics: vi.fn(async () => ({ rows: ROWS })),
    status: vi.fn(async () => status()),
    evalCandidates: vi.fn(async () => [
      {
        model: 'gemma4:12b',
        passRate: 0.95,
        toolCallValidity: 0.97,
        runAt: '2026-12-12T09:00:00Z',
        passes: true,
        current: false,
      },
      {
        model: 'qwen3.5:9b',
        passRate: 0.92,
        toolCallValidity: 0.95,
        runAt: '2026-12-10T09:00:00Z',
        passes: true,
        current: true,
      },
      {
        model: 'tiny:1b',
        passRate: 0.4,
        toolCallValidity: 0.9,
        runAt: '2026-12-11T09:00:00Z',
        passes: false,
        current: false,
      },
    ]),
    setDefaultModel: vi.fn(async () => undefined),
    cases: vi.fn(async () => [
      { id: 'case_1', messageId: 7, status: 'new', createdAt: '2026-12-14T10:00:00Z' },
    ]),
    caseDetail: vi.fn(async () => ({
      id: 'case_1',
      messageId: 7,
      status: 'new',
      createdAt: '2026-12-14T10:00:00Z',
      model: 'qwen3.5:9b',
      promptVersion: 'v4',
      skillId: 'sk_brief',
      skillVersion: 2,
      messages: [
        { role: 'user', content: 'What do I hold?', toolCalls: [] },
        {
          role: 'assistant',
          content: 'Account *****5678 holds 3 AAPL.',
          toolCalls: ['get_portfolio'],
        },
      ],
    })),
    promoteCase: vi.fn(async () => ({ id: 'case_1', status: 'promoted' })),
    ...over,
  };
}

async function render(service = api(), confirm = true) {
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      { provide: AssistantService, useValue: service },
      { provide: ConfirmService, useValue: { confirm: vi.fn(async () => confirm) } },
    ],
  });
  const fixture = TestBed.createComponent(AssistantMetricsPage);
  fixture.detectChanges();
  await tick();
  fixture.detectChanges();
  return { fixture, el: fixture.nativeElement as HTMLElement, service };
}

describe('AssistantMetricsPage', () => {
  it('CHAT-OBS-5: shows usage next to thumbs-down rate and unverified share, by model and prompt', async () => {
    const { el } = await render();
    const table = el.querySelector('section[aria-labelledby="figures-title"] table')!;
    const cells = [...table.querySelectorAll('tbody tr > *')].map((c) => c.textContent?.trim());
    expect(cells).toEqual(['qwen3.5:9b', 'v4', '120', '1.2 s', '38.4', '5.0%', '12.5%']);
    expect(pct(null)).toBe('–');
  });

  it('CHAT-PERF-14: a loaded model is held to the 3 s and 8 s goal, once there are enough answers', async () => {
    const row = (onGoal: boolean | null, answers = 64) => ({
      metrics: vi.fn(async () => ({
        rows: [{ ...ROWS[0], warm: { answers, p50S: 2.1, p95S: 9.4, onGoal } }],
      })),
    });
    const { el } = await render(api(row(false)));
    const line = el.querySelector('[data-testid="speed-goal"]')!.textContent!;
    expect(line).toContain('Slower than the goal');
    expect(line).toContain('half the answers start within 2.1 s and 19 in 20 within 9.4 s');
    TestBed.resetTestingModule();
    const few = (await render(api(row(null, 4)))).el.querySelector('[data-testid="speed-goal"]')!;
    expect(few.querySelector('app-status-pill')).toBeNull();
    expect(few.textContent).toContain('Too few answers to judge yet: 4 so far.');
  });

  it('CHAT-OBS-12: shows whether the model answers, is loaded, its GPU share and real context', async () => {
    const { el } = await render();
    const facts = el.querySelector('[data-testid="model-facts"]')!.textContent!;
    expect(facts).toContain('qwen3.5:9b');
    expect(facts).toContain('Responds');
    expect(facts).toContain('Loaded');
    expect(facts).toContain('100.0%');
    expect(facts).toContain('32,768 tokens');
  });

  it('CHAT-OBS-9: says when the model was last checked and how it scored, or that it is unchecked', async () => {
    const { el } = await render();
    expect(el.querySelector('[data-testid="model-check"]')!.textContent).toContain('92.0%');
    const changed = evalWords(
      status({ eval: { verified: false, lastRunAt: '2026-12-10T09:00:00Z', passRate: 0.92 } }),
    );
    expect(changed).toContain('This version has not passed the check');
    expect(evalWords(status({ eval: { verified: false } }))).toBe(
      'This model has never been checked.',
    );
    expect(tokens(null)).toBe('–');
  });

  it('CHAT-OBS-9: says passed only for a full score', async () => {
    const { el } = await render(); // 92%
    const line = el.querySelector('[data-testid="model-check"]')!.textContent!;
    expect(line).toContain('Missed some checks');
    expect(line).not.toContain('Passed its checks');
    const at = (verified: boolean, passRate: number) =>
      evalPill(status({ eval: { verified, passRate, lastRunAt: '2026-12-10T09:00:00Z' } })).label;
    expect(at(true, 1)).toBe('Passed its checks');
    expect(at(false, 1)).toBe('Needs a check');
  });

  it('CHAT-OBS-8: lists checked models best first and makes a passing one the default', async () => {
    const { el, fixture, service } = await render();
    const rows = [...el.querySelectorAll('[data-testid="candidates"] tbody tr')];
    expect(rows.map((r) => r.querySelector('th')!.textContent!.trim())).toEqual([
      'gemma4:12b',
      'qwen3.5:9b',
      'tiny:1b',
    ]);
    expect(rows[1].textContent).toContain('Default');
    expect(rows[2].textContent).toContain('Below the default');
    expect(rows[2].querySelector('button')).toBeNull();
    rows[0].querySelector('button')!.click();
    await tick();
    fixture.detectChanges();
    expect(service.setDefaultModel).toHaveBeenCalledWith('gemma4:12b');
  });

  it('CHAT-OBS-8: a cancelled confirm changes nothing', async () => {
    const { el, service } = await render(api(), false);
    (el.querySelector('[data-testid="candidates"] tbody tr button') as HTMLButtonElement).click();
    await tick();
    expect(service.setDefaultModel).not.toHaveBeenCalled();
  });

  it('CHAT-OBS-6: reads a shared answer, then adds it to the checks in one action', async () => {
    const { el, fixture, service } = await render();
    const item = el.querySelector('[data-testid="cases"] li')!;
    expect(item.textContent).toContain('Not reviewed');
    const [read, promote] = [...item.querySelectorAll('button')] as HTMLButtonElement[];
    expect(read.getAttribute('aria-expanded')).toBe('false');
    read.click();
    await tick();
    fixture.detectChanges();
    expect(read.getAttribute('aria-expanded')).toBe('true');
    const body = el.querySelector('#case-case_1')!.textContent!;
    expect(body).toContain('*****5678');
    expect(body).toContain('skill sk_brief version 2');
    expect(body).toContain('Used: get_portfolio');
    promote.click();
    await tick();
    expect(service.promoteCase).toHaveBeenCalledWith('case_1');
    expect(service.cases).toHaveBeenCalledTimes(2);
  });

  it('shows each section its own error, and empty states', async () => {
    const { el } = await render(
      api({
        evalCandidates: vi.fn(async () => []),
        cases: vi.fn(async () => {
          throw new Error('down');
        }),
      }),
    );
    expect(el.textContent).toContain('No model has been checked yet');
    expect(el.textContent).toContain('Could not load the shared answers');
    // the other sections still render
    expect(el.querySelector('[data-testid="model-facts"]')).not.toBeNull();
  });

  it('words for roles and case states', () => {
    expect(roleWords('user')).toBe('Person');
    expect(roleWords('odd')).toBe('odd');
    expect(caseWords('promoted')).toBe('In the checks');
  });

  it('CHAT-PRIV-10: lists use by person as counts only, with flagged figures marked', async () => {
    const { el } = await render(
      api({
        metrics: vi.fn(async () => ({
          rows: [],
          people: [
            {
              userId: 'usr_1',
              name: 'Alice',
              toolCalls: 12,
              writes: 2,
              refused: 1,
              injectionFlags: 1,
              freezes: 0,
              sharedCases: 3,
            },
          ],
        })),
      }),
    );
    expect(el.querySelector('#people-title')?.textContent).toBe('Use by person');
    const cells = [...el.querySelectorAll('.people tbody tr > *')].map((c) =>
      c.textContent?.trim(),
    );
    expect(cells).toEqual(['Alice', '12', '2', '1', '1', '0', '3']);
    expect(el.querySelectorAll('.people .flagged')).toHaveLength(1);
  });

  it('CHAT-PRIV-10: shows no use by person section when nobody used the assistant', async () => {
    const { el } = await render();
    expect(el.querySelector('#people-title')).toBeNull();
  });
});
