import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import type { PlatformContainer, PlatformView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { PlatformPage, serverFigures } from './platform.page';
import { awayWords, memory, pct, rate, serviceState, skew, sortedParts } from './platform-state';

const NOW = '2026-12-08T10:00:00Z';

function container(patch: Partial<PlatformContainer> = {}): PlatformContainer {
  return {
    name: 'stonks-api-1',
    service: 'api',
    state: 'running',
    health: 'healthy',
    image_digest: 'sha256:abcdef123456',
    cpu_pct: 12,
    mem_mb: 2048,
    mem_limit_mb: 14336,
    mem_pct: 14.3,
    net_rx_per_s: 2048,
    net_tx_per_s: 100,
    blk_read_per_s: 0,
    blk_write_per_s: 4096,
    restarts_24h: 1,
    crashes_recent: 0,
    ooms_recent: 0,
    last_exit_code: 75,
    ...patch,
  };
}

function view(patch: Partial<PlatformView> = {}): PlatformView {
  return {
    reachable: true,
    setup: 'ok',
    reason: null,
    checked_at: NOW,
    overall: 'degraded',
    updating: false,
    parts: [
      {
        key: 'resources',
        name: 'Server resources',
        state: 'up',
        message: 'Processor, memory, disks and clock are fine.',
        reasons: [],
        age_seconds: 3,
      },
      {
        key: 'containers',
        name: 'Containers',
        state: 'degraded',
        message: 'A service is starting, busy or being updated.',
        reasons: ['api starting'],
        age_seconds: 3,
      },
    ],
    host: {
      cpu_pct: 23.4,
      ram_total_gb: 32,
      ram_available_gb: 9.5,
      ram_used_pct: 70.3,
      swap_used_gb: null,
      vm_running: true,
      vm_rss_gb: 11.2,
      disks: [{ key: 'c', readable: true, total_gb: 930, free_gb: 200, free_pct: 21.5 }],
      processes: [{ name: 'ollama', count: 1, rss_mb: 512 }],
      age_seconds: 2,
    },
    gpus: [{ util_pct: 40, vram_used_mb: 6000, vram_total_mb: 10240, temp_c: 61, power_w: 120 }],
    clock_skew_seconds: -0.42,
    services: [container()],
    log_files: [{ name: 'app', readable: true, errors: 3, warnings: 1 }],
    sparks: { 'host.cpu_pct': [10, 20, 15], 'containers.stonks-api-1.cpu_pct': [5, 12] },
    ...patch,
  } as PlatformView;
}

describe('platform words', () => {
  it('puts problems first and names states in words', () => {
    expect(sortedParts(view().parts).map((p) => p.key)).toEqual(['containers', 'resources']);
    expect(serviceState(container()).label).toBe('Running');
    expect(serviceState(container({ health: 'starting' })).tone).toBe('progress');
    expect(serviceState(container({ ooms_recent: 1 })).label).toBe('Out of memory');
    expect(serviceState(container({ state: 'exited' })).tone).toBe('negative');
  });

  it('formats figures for people', () => {
    expect(pct(23.4)).toBe('23 %');
    expect(pct(null)).toBe('–');
    expect(memory(container())).toBe('2.0 GB of 14.0 GB');
    expect(rate(2048)).toBe('2 KB/s');
    expect(skew(-0.42)).toEqual({ text: '-0.42 s', warn: false });
    expect(skew(3).warn).toBe(true);
  });

  it('says why the monitor cannot be read and what to do', () => {
    expect(awayWords(view({ setup: 'not_set_up' })).message).toContain('STONKS_MONITOR_TOKEN');
    expect(awayWords(view({ setup: 'refused' })).title).toContain('refused');
    expect(awayWords(view({ setup: 'unreachable' })).title).toContain('does not answer');
  });

  it('builds the server strip with warnings where they apply', () => {
    const figures = serverFigures(view());
    expect(figures.map((f) => f.key)).toEqual(['cpu', 'ram', 'vm', 'disk-c', 'gpu-0', 'clock']);
    expect(figures.find((f) => f.key === 'cpu')!.spark).toEqual([10, 20, 15]);
    const low = serverFigures(
      view({ host: { ...view().host!, ram_available_gb: 0.5, vm_running: false } }),
    );
    expect(low.find((f) => f.key === 'ram')!.warn).toBe(true);
    expect(low.find((f) => f.key === 'vm')!.value).toBe('Stopped');
  });
});

describe('PlatformPage', () => {
  let fixture: ComponentFixture<PlatformPage>;
  let http: HttpTestingController;
  let el: HTMLElement;

  async function load(body: PlatformView): Promise<void> {
    (await nextRequest(http, '/api/platform')).flush(body);
    await tick(5);
    fixture.detectChanges();
  }

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(PlatformPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => {
    fixture.destroy();
    http.match(() => true).forEach((r) => r.flush({ file: 'app', level: null, lines: [] }));
  });

  it('shows the parts, the server strip, the services and an error tail', async () => {
    await load(view());
    const logs = await nextRequest(http, '/api/platform/logs');
    expect(logs.request.urlWithParams).toContain('file=app');
    expect(logs.request.urlWithParams).toContain('level=error');
    logs.flush({ file: 'app', level: 'error', lines: ['ERROR the tick failed: token=***'] });
    await tick(5);
    fixture.detectChanges();
    const text = el.textContent!;
    expect(text).toContain('Needs a look');
    expect(text).toContain('api starting');
    expect(text).toContain('23 %');
    expect(text).toContain('Disk C free');
    expect(text).toContain('ollama running');
    expect(text).toContain('api');
    expect(text).toContain('3 errors in the last 5 minutes');
    expect(el.querySelector('pre.log')!.textContent).toContain('token=***');
    // Problems first.
    expect(el.querySelector('.parts li')!.getAttribute('data-state')).toBe('degraded');
  });

  it('keeps the log level in the address, so Back and a shared link return to it (REQ-UX-NAV-12)', async () => {
    await load(view());
    (await nextRequest(http, '/api/platform/logs')).flush({
      file: 'app',
      level: 'error',
      lines: [],
    });
    await tick(5);
    fixture.detectChanges();
    Array.from(el.querySelectorAll<HTMLButtonElement>('[role=radio]'))
      .find((b) => b.textContent?.trim() === 'Warnings')!
      .click();
    fixture.detectChanges();
    const warnings = await nextRequest(http, '/api/platform/logs');
    expect(warnings.request.urlWithParams).toContain('level=warning');
    warnings.flush({ file: 'app', level: 'warning', lines: [] });
    await tick(5);
    expect(TestBed.inject(Router).url).toContain('log_level=warning');
    await TestBed.inject(Router).navigateByUrl('/?log_level=all');
    await tick(5);
    fixture.detectChanges();
    const all = await nextRequest(http, '/api/platform/logs');
    expect(all.request.urlWithParams).not.toContain('level=');
  });

  it('says how to connect the monitor when it is not set up, and asks for no logs', async () => {
    await load(
      view({ reachable: false, setup: 'not_set_up', parts: [], services: [], log_files: [] }),
    );
    expect(el.textContent).toContain('The platform monitor is not connected');
    expect(http.match((r) => r.url.includes('/api/platform/logs')).length).toBe(0);
  });

  it('offers no button that changes anything', async () => {
    await load(view());
    const words = [...el.querySelectorAll('button')].map((b) => b.textContent!.trim());
    // "Starts in 24 h" is a column to sort by, not an action.
    expect(words.filter((w) => /^(Restart|Stop|Start|Kill)\b/.test(w))).toEqual([]);
  });
});
