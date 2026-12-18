import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { AssistantService } from '../../../api/assistant.service';
import { tick } from '../../../../testing/http';
import { AssistantMetricsPage, pct } from './metrics.page';

describe('AssistantMetricsPage', () => {
  it('CHAT-OBS-5: shows usage next to thumbs-down rate and unverified share, by model and prompt', async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        {
          provide: AssistantService,
          useValue: {
            metrics: vi.fn(async () => ({
              rows: [
                {
                  model: 'qwen3.5:9b',
                  promptVersion: 'v4',
                  turns: 120,
                  medianTtftS: 1.2,
                  tokensPerS: 38.4,
                  thumbsDownRate: 0.05,
                  unverifiedShare: 0.125,
                },
              ],
            })),
          },
        },
      ],
    });
    const fixture = TestBed.createComponent(AssistantMetricsPage);
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    const cells = [...(fixture.nativeElement as HTMLElement).querySelectorAll('tbody tr > *')].map(
      (c) => c.textContent?.trim(),
    );
    expect(cells).toEqual(['qwen3.5:9b', 'v4', '120', '1.2 s', '38.4', '5.0%', '12.5%']);
    expect(pct(null)).toBe('–');
  });

  it('CHAT-PRIV-10: lists use by person as counts only, with flagged figures marked', async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        {
          provide: AssistantService,
          useValue: {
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
          },
        },
      ],
    });
    const fixture = TestBed.createComponent(AssistantMetricsPage);
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('#people-title')?.textContent).toBe('Use by person');
    const cells = [...el.querySelectorAll('.people tbody tr > *')].map((c) =>
      c.textContent?.trim(),
    );
    expect(cells).toEqual(['Alice', '12', '2', '1', '1', '0', '3']);
    expect(el.querySelectorAll('.people .flagged')).toHaveLength(1);
  });
});
