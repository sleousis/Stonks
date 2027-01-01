import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import type { PlatformContainer, PlatformView } from '../../api/models';
import { type PlatformLogLevel, PlatformService } from '../../api/platform.service';
import { msg, t } from '../../core/i18n/translate';
import { queryState } from '../../core/router/url-state';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { keeping } from '../../shared/keep-resource';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { Sparkline } from '../../shared/chart/sparkline';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { type SegmentOption, Segmented } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { HealthTabs } from './health-tabs';
import {
  STATE_TONE,
  STATE_WORDS,
  awayWords,
  disk,
  errorTotal,
  gb,
  mb,
  memory,
  network,
  partName,
  pct,
  serviceState,
  skew,
  sortedParts,
} from './platform-state';

/** The monitor reads every 15 to 30 s; the tab follows at that pace. */
export const PLATFORM_REFRESH_MS = 30_000;
const LOG_LINES = 200;

/** One figure of the server strip, with its sparkline when there is history. */
interface Figure {
  key: string;
  label: string;
  value: string;
  detail: string | null;
  spark: number[] | null;
  warn: boolean;
}

/**
 * System > Platform (containers plan section 5): what the app runs on, for
 * admins (platform.read). The platform parts worst first with the reasons,
 * the server strip (CPU, RAM, the WSL VM, disks, GPU, clock skew) with six
 * hours of trend, every container (state, health, CPU, RAM against its
 * limit, restarts, image), and a redacted tail of each native log file.
 *
 * Read only: nothing here starts, stops or restarts anything (a restart
 * from here would skip the drain). With no monitor it says why and how to
 * connect one; the monitor's own page on the tailnet covers the time the
 * app is down.
 */
@Component({
  selector: 'app-platform-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    RefreshNote,
    GuardedSection,
    PageHeader,
    HealthTabs,
    UpdatedAgo,
    StatusPill,
    Sparkline,
    DataTable,
    TableCell,
    Segmented,
    LoadingState,
    EmptyState,
    ErrorState,
    TranslatePipe,
  ],
  template: `
    <app-page-header
      [title]="'Dashboard' | t"
      [description]="'What the app runs on: the server, its containers and their logs.' | t"
    >
      <app-updated-ago [at]="auto.updatedAt()" />
    </app-page-header>
    @if (auto.stale()) {
      <app-refresh-note [at]="auto.updatedAt()" (retry)="auto.refresh()" />
    }
    <app-health-tabs />

    @if (view.error(); as err) {
      <app-error-state
        [title]="'Could not load the platform' | t"
        [error]="err"
        (retry)="view.reload()"
      />
    } @else if (!view.hasValue()) {
      <app-loading-state [label]="'Reading the platform monitor' | t" [rows]="4" />
    } @else {
      @let v = view.value();
      @if (!v.reachable) {
        @let away = awayOf(v);
        <app-empty-state [title]="away.title" [message]="away.message">
          <a class="btn" [href]="docs" target="_blank" rel="noopener">{{
            'How to set up the monitor' | t
          }}</a>
        </app-empty-state>
      } @else {
        @if (v.updating) {
          <p class="callout" role="status">
            {{ 'An update is in progress. A service may stop and start again on its own.' | t }}
          </p>
        }

        <section *appSection class="page-section" aria-labelledby="parts-title">
          <div class="section-head">
            <h2 id="parts-title">{{ 'Parts' | t }}</h2>
          </div>
          <ul class="parts">
            @for (p of parts(); track p.key) {
              <li [attr.data-state]="p.state">
                <span class="part-name">{{ name(p) }}</span>
                <app-status-pill
                  [status]="p.state"
                  [tone]="stateTone[p.state]"
                  [label]="stateWords[p.state] | t"
                />
                <span class="part-message">
                  {{ p.message }}
                  @if (p.reasons.length) {
                    <span class="reasons">{{ p.reasons.join('; ') }}</span>
                  }
                </span>
              </li>
            }
          </ul>
        </section>

        <section *appSection class="page-section" aria-labelledby="server-title">
          <div class="section-head">
            <h2 id="server-title">{{ 'Server' | t }}</h2>
          </div>
          @if (figures().length) {
            <div class="figures">
              @for (f of figures(); track f.key) {
                <div class="figure" [class.warn]="f.warn">
                  <span class="label">{{ f.label }}</span>
                  <span class="value num">{{ f.value }}</span>
                  @if (f.detail) {
                    <span class="detail">{{ f.detail }}</span>
                  }
                  @if (f.spark) {
                    <app-sparkline
                      class="spark"
                      [values]="f.spark"
                      [label]="'{name}, last 6 hours' | t: { name: f.label }"
                    />
                  }
                </div>
              }
            </div>
          } @else {
            <p class="muted">{{ 'No server reading yet.' | t }}</p>
          }
          @if (programs(); as list) {
            <p class="programs muted">{{ list }}</p>
          }
        </section>

        <section *appSection class="page-section" aria-labelledby="services-title">
          <div class="section-head">
            <h2 id="services-title">{{ 'Services' | t }}</h2>
          </div>
          <app-data-table
            urlKey="containers"
            [caption]="'Containers on this server' | t"
            [rows]="v.services"
            [columns]="columns"
            [rowKey]="serviceKey"
            [empty]="{
              title: 'No containers here yet' | t,
              message: 'The app runs natively on this PC, or the monitor has no bridge set.' | t,
            }"
          >
            <ng-template appCell="state" [appCellOf]="v.services" let-r>
              @let s = state(r);
              <app-status-pill [status]="r.state" [tone]="s.tone" [label]="s.label" />
            </ng-template>
            <ng-template appCell="cpu_pct" [appCellOf]="v.services" let-r>
              <span class="cell-spark">
                <span class="num">{{ pct(r.cpu_pct) }}</span>
                @if (spark(v, 'containers.' + r.name + '.cpu_pct'); as s) {
                  <app-sparkline class="spark" [values]="s" />
                }
              </span>
            </ng-template>
          </app-data-table>
        </section>

        <section *appSection class="page-section" aria-labelledby="logs-title">
          <div class="section-head">
            <h2 id="logs-title">{{ 'Logs' | t }}</h2>
            <span class="muted">{{ errorsLine(v) }}</span>
          </div>
          @if (v.log_files.length) {
            <div class="log-controls">
              @if (fileOptions().length > 1) {
                <app-segmented
                  [label]="'Log file' | t"
                  [options]="fileOptions()"
                  [translate]="false"
                  [value]="file()"
                  (valueChange)="setFile($event)"
                />
              }
              <app-segmented [label]="'Lines' | t" [options]="levels" [(value)]="level" />
            </div>
            @if (logs.error()) {
              <p class="muted">{{ 'The monitor did not send this log.' | t }}</p>
            } @else if (logs.hasValue()) {
              @let lines = logs.value().lines;
              @if (lines.length) {
                <pre class="log" tabindex="0" [attr.aria-label]="'Log lines' | t">{{
                  lines.join(
                    '
'
                  )
                }}</pre>
              } @else {
                <p class="muted">{{ 'No lines to show.' | t }}</p>
              }
            } @else {
              <app-loading-state [label]="'Reading the log' | t" [rows]="3" />
            }
            <p class="hint">
              {{ 'Tokens, emails and chat ids show as ***. Container logs stay in Dozzle.' | t }}
            </p>
          } @else {
            <p class="muted">{{ 'The monitor watches no log files.' | t }}</p>
          }
        </section>
      }
    }
  `,
  styles: `
    @use 'breakpoints' as bp;

    .parts {
      display: grid;
      margin: 0;
      padding: 0;
      border-top: 2px solid var(--rule-strong);
      list-style: none;

      li {
        display: grid;
        grid-template-columns: 11rem auto minmax(0, 1fr);
        gap: var(--space-2) var(--space-4);
        align-items: baseline;
        padding: var(--space-3) 0;
        border-bottom: 1px solid var(--rule);
      }
    }
    .part-name {
      font-weight: var(--weight-semibold);
    }
    .part-message {
      color: var(--ink-2);
      font-size: var(--text-md);
    }
    .reasons {
      display: block;
      margin-top: 2px;
      color: var(--muted);
      font-size: var(--text-sm);
    }

    .figures {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(10.5rem, 1fr));
      border-top: 2px solid var(--rule-strong);
      border-bottom: 1px solid var(--rule);
      overflow: hidden;
    }
    .figure {
      display: grid;
      align-content: start;
      gap: 2px;
      min-width: 0;
      margin-top: -1px;
      margin-inline-start: -1px;
      padding: var(--space-3) var(--space-4);
      border-top: 1px solid var(--rule);
      border-inline-start: 1px solid var(--rule);
    }
    .figure.warn {
      background: var(--warn-soft);
    }
    .figure.warn .value {
      color: var(--warn);
    }
    .label,
    .detail {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .value {
      font-family: var(--font-mono);
      font-size: var(--text-stat);
      font-variant-numeric: tabular-nums;
      line-height: 1.2;
    }
    .spark {
      --spark: var(--ink-2);
      width: 100%;
      height: 24px;
      margin-top: var(--space-1);
    }
    .spark[data-tone] {
      --spark: var(--ink-2);
    }
    .programs {
      margin-top: var(--space-3);
      font-size: var(--text-sm);
    }
    .cell-spark {
      display: inline-flex;
      gap: var(--space-2);
      align-items: center;
    }
    .cell-spark .spark {
      width: 64px;
      height: 18px;
      margin: 0;
    }

    .log-controls {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-3);
      margin-bottom: var(--space-3);
    }
    .log {
      max-height: 28rem;
      margin: 0;
      padding: var(--space-3);
      overflow: auto;
      border: 1px solid var(--rule);
      border-radius: var(--r-control);
      background: var(--sunk);
      color: var(--ink);
      font-family: var(--font-mono);
      font-size: var(--text-xs);
      line-height: 1.55;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
    .log:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .hint {
      margin-top: var(--space-2);
      color: var(--muted);
      font-size: var(--text-sm);
    }

    @include bp.phone {
      .parts li {
        grid-template-columns: minmax(0, 1fr) auto;
      }
      .part-message {
        grid-column: 1 / -1;
      }
      .figures {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
      .figure {
        padding: var(--space-3);
      }
      .log {
        max-height: 60vh;
      }
    }
  `,
})
export class PlatformPage {
  private readonly api = inject(PlatformService);

  protected readonly docs =
    'https://github.com/sleousis/Stonks/blob/main/docs/monitoring.md#the-console-platform-tab';
  protected readonly stateWords = STATE_WORDS;
  protected readonly stateTone = STATE_TONE;
  protected readonly pct = pct;
  protected readonly name = partName;
  protected readonly state = serviceState;
  protected readonly awayOf = awayWords;
  protected readonly serviceKey = (r: PlatformContainer) => r.name;

  protected readonly view = keeping(resource({ loader: () => this.api.overview() }));
  protected readonly auto = autoRefresh(() => [this.view, this.logs], {
    everyMs: PLATFORM_REFRESH_MS,
  });

  protected readonly parts = computed(() =>
    this.view.hasValue() ? sortedParts(this.view.value().parts) : [],
  );

  // ---- logs ------------------------------------------------------------------
  /** The picked log file; the first watched file until someone picks. */
  private readonly picked = signal<string | null>(null);
  protected readonly fileOptions = computed<SegmentOption[]>(() =>
    this.view.hasValue()
      ? this.view.value().log_files.map((f) => ({ value: f.name, label: f.name }))
      : [],
  );
  protected readonly file = computed(() => this.picked() ?? this.fileOptions()[0]?.value ?? '');
  /** The log level, kept in the address (`?log_level=warning`, REQ-UX-NAV-12). */
  protected readonly level = queryState<'all' | 'error' | 'warning'>('log_level', 'error', [
    'error',
    'warning',
    'all',
  ]);
  protected readonly levels: SegmentOption<'all' | 'error' | 'warning'>[] = [
    { value: 'error', label: msg('Errors') },
    { value: 'warning', label: msg('Warnings') },
    { value: 'all', label: msg('All') },
  ];
  protected readonly logs = keeping(
    resource({
      params: () => {
        const file = this.file();
        if (!file || !this.view.hasValue() || !this.view.value().reachable) return undefined;
        const level = this.level();
        return { file, level: (level === 'all' ? null : level) as PlatformLogLevel };
      },
      loader: ({ params }) => this.api.logs(params.file, params.level, LOG_LINES),
    }),
    () => `${this.file()} ${this.level()}`,
  );

  protected setFile(name: string): void {
    this.picked.set(name);
  }

  // ---- figures ---------------------------------------------------------------
  protected readonly figures = computed<Figure[]>(() =>
    this.view.hasValue() ? serverFigures(this.view.value()) : [],
  );

  protected readonly programs = computed(() => {
    const host = this.view.hasValue() ? this.view.value().host : null;
    const list = (host?.processes ?? []).map((p) =>
      p.count > 0
        ? t('{name} running, {memory}', { name: p.name, memory: mb(p.rss_mb) })
        : t('{name} not running', { name: p.name }),
    );
    return list.length ? list.join(' · ') : null;
  });

  protected spark(view: PlatformView, key: string): number[] | null {
    const values = view.sparks[key];
    return values && values.length > 1 ? values : null;
  }

  protected errorsLine(view: PlatformView): string {
    const n = errorTotal(view);
    return n === 1
      ? t('1 error in the last 5 minutes')
      : t('{n} errors in the last 5 minutes', { n });
  }

  protected readonly columns: TableColumn<PlatformContainer>[] = [
    { key: 'service', label: msg('Service'), mobile: 'title' },
    { key: 'state', label: msg('State'), value: (r) => serviceState(r).label },
    { key: 'cpu_pct', label: msg('CPU'), value: (r) => r.cpu_pct ?? null, align: 'end' },
    { key: 'mem_mb', label: msg('RAM'), value: (r) => memory(r) },
    { key: 'restarts_24h', label: msg('Starts in 24 h'), format: 'integer' },
    { key: 'image_digest', label: msg('Image'), value: (r) => r.image_digest ?? '–', priority: 2 },
    { key: 'net', label: msg('Network'), value: (r) => network(r), priority: 3, sortable: false },
    { key: 'disk', label: msg('Disk'), value: (r) => disk(r), priority: 3, sortable: false },
    {
      key: 'last_exit_code',
      label: msg('Last exit code'),
      value: (r) => (r.last_exit_code == null ? '–' : String(r.last_exit_code)),
      priority: 3,
    },
    { key: 'name', label: msg('Container'), priority: 3 },
  ];
}

/** The server strip: CPU, RAM, VM, GPU, clock and each disk. */
export function serverFigures(view: PlatformView): Figure[] {
  const out: Figure[] = [];
  const spark = (key: string) => {
    const v = view.sparks[key];
    return v && v.length > 1 ? v : null;
  };
  const host = view.host;
  if (host) {
    out.push({
      key: 'cpu',
      label: t('CPU'),
      value: pct(host.cpu_pct),
      detail: null,
      spark: spark('host.cpu_pct'),
      warn: (host.cpu_pct ?? 0) >= 95,
    });
    out.push({
      key: 'ram',
      label: t('RAM used'),
      value: pct(host.ram_used_pct),
      detail:
        host.ram_available_gb == null
          ? null
          : t('{free} free', { free: gb(host.ram_available_gb) }),
      spark: spark('host.ram_used_pct'),
      warn: host.ram_available_gb != null && host.ram_available_gb < 1,
    });
    if (host.vm_running !== null && host.vm_running !== undefined) {
      out.push({
        key: 'vm',
        label: t('WSL VM'),
        value: host.vm_running ? gb(host.vm_rss_gb) : t('Stopped'),
        detail: host.vm_running ? t('memory in use') : null,
        spark: spark('host.vm_rss_gb'),
        warn: !host.vm_running,
      });
    }
    for (const d of host.disks) {
      out.push({
        key: `disk-${d.key}`,
        label: t('Disk {name} free', { name: d.key.toUpperCase() }),
        value: d.readable ? pct(d.free_pct) : t('Unreadable'),
        detail: d.free_gb == null ? null : gb(d.free_gb),
        spark: null,
        warn: !d.readable || (d.free_pct ?? 100) < 15,
      });
    }
  }
  view.gpus.forEach((g, i) => {
    const used =
      g.vram_used_mb != null && g.vram_total_mb ? g.vram_used_mb / g.vram_total_mb : null;
    out.push({
      key: `gpu-${i}`,
      label: view.gpus.length > 1 ? t('GPU {n}', { n: i + 1 }) : t('GPU'),
      value: pct(g.util_pct),
      detail: t('{used} of {total} memory, {temp}', {
        used: mb(g.vram_used_mb),
        total: mb(g.vram_total_mb),
        temp: g.temp_c == null ? '–' : `${Math.round(g.temp_c)} °C`,
      }),
      spark: i === 0 ? spark('gpu.vram_used_pct') : null,
      warn: (used ?? 0) >= 0.95 || (g.temp_c ?? 0) >= 85,
    });
  });
  if (view.clock_skew_seconds !== null && view.clock_skew_seconds !== undefined) {
    const s = skew(view.clock_skew_seconds);
    out.push({
      key: 'clock',
      label: t('Clock skew'),
      value: s.text,
      detail: t('VM against Windows'),
      spark: null,
      warn: s.warn,
    });
  }
  return out;
}
