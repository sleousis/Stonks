import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  resource,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router } from '@angular/router';
import { map } from 'rxjs';

import { IngestService } from '../../api/ingest.service';
import { LabService } from '../../api/lab.service';
import type { AssetClassCosts, CostModelPreset, CostModelSettings } from '../../api/models';
import { SystemService } from '../../api/system.service';
import { SessionService } from '../../core/auth/session.service';
import { FeatureFlagsService } from '../../core/features/feature-flags.service';
import { formatDateTime, formatMoney, formatNumber } from '../../core/format/format';
import { type ThemeMode, ThemeService } from '../../core/theme/theme.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DisplayPrefs } from '../../shared/ui/display-prefs';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PublishingGateCard } from '../going-live/publishing-gate-card';
import { LivePriceAccess } from './live-price-access';
import { SystemSettings } from './system-settings';
import { AdminDetail } from '../../shared/ui/admin-detail';
import { PageHeader } from '../../shared/ui/page-header';
import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { StatusPill } from '../../shared/ui/status-pill';
import { Segmented } from '../../shared/ui/segmented';

interface Fact {
  label: string;
  value: string;
}

interface CostRow {
  scope: string;
  fee: string;
  spread: string;
  flat: string;
  least: string;
}

/**
 * The sections of Settings, in order. System is for admins. Your own risk
 * limits moved to each portfolio's Going live page (F3): `?tab=risk` goes
 * there (settings.guards.ts).
 */
export type SettingsSection = 'display' | 'system';

const SECTION_WORDS: Record<SettingsSection, string> = {
  display: msg('Theme, numbers and dates, and keyboard shortcuts.'),
  system: msg('How the server is set up. Only admins see this.'),
};

const THEME_WORDS: Record<ThemeMode, string> = {
  system: msg('The theme follows your system'),
  light: msg('The theme is light'),
  dark: msg('The theme is dark'),
};

/**
 * Settings, one section at a time (M14): Display, and System for admins.
 * Sign-in, security and API tokens live on Profile, alert settings on
 * Notifications, your own risk limits on Going live. The section is in the
 * address (`/settings?tab=system`), so other pages can link straight to it.
 */
@Component({
  selector: 'app-settings-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    AdminDetail,
    LivePriceAccess,
    GuardedSection,
    SystemSettings,
    PublishingGateCard,
    DisplayPrefs,
    PageHeader,
    PageTabs,
    ModeStamp,
    StatusPill,
    Segmented,
    LoadingState,
    ErrorState,
    EmptyState,
    TranslatePipe,
  ],
  templateUrl: './settings.page.html',
  styleUrl: './settings.page.scss',
})
export class SettingsPage {
  protected readonly session = inject(SessionService);
  private readonly system = inject(SystemService);
  private readonly ingestApi = inject(IngestService);
  private readonly labApi = inject(LabService);
  protected readonly theme = inject(ThemeService);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  /**
   * The one section this address shows: /ops/settings is System settings
   * on its own (F24). Undefined on /settings, which offers every section.
   */
  protected readonly only = this.route.snapshot.data['section'] as SettingsSection | undefined;

  // Sections ------------------------------------------------------------------
  protected readonly sections = computed<PageTab[]>(() =>
    this.only === 'system' ? [{ id: 'system', label: msg('System') }] : this.allSections(),
  );
  private readonly allSections = computed<PageTab[]>(() => [
    { id: 'display', label: msg('Display') },
    ...(this.showSystem() ? [{ id: 'system', label: msg('System') }] : []),
  ]);
  private readonly tabParam = toSignal(
    this.route.queryParamMap.pipe(map((params) => params.get('tab'))),
    { initialValue: null },
  );
  /** The section on screen: the address's `tab`, when it names one this person may see. */
  protected readonly section = linkedSignal<SettingsSection>(() => {
    if (this.only) return this.only;
    const tab = this.tabParam();
    return this.sections().some((s) => s.id === tab) ? (tab as SettingsSection) : 'display';
  });
  /** One standfirst sentence, built from what the section shows when it can be. */
  protected readonly description = computed(() => {
    const section = this.section();
    if (section === 'display') {
      return t('{theme}. Numbers, dates and shortcuts are below.', {
        theme: t(THEME_WORDS[this.theme.mode()]),
      });
    }
    if (section === 'system' && this.broker.hasValue() && this.sources.hasValue()) {
      const b = this.broker.value();
      const list = this.sources.value();
      const ready = list.filter((s) => s.configured).length;
      const values = { ready, total: list.length };
      if (b.kind === 'alpaca') {
        return b.paper
          ? t('Alpaca broker on a paper account. {ready} of {total} data sources set up.', values)
          : t('Alpaca broker on a live account. {ready} of {total} data sources set up.', values);
      }
      if (b.kind === 'ibkr') {
        return b.paper
          ? t(
              'Interactive Brokers on a paper account. {ready} of {total} data sources set up.',
              values,
            )
          : t(
              'Interactive Brokers on a live account. {ready} of {total} data sources set up.',
              values,
            );
      }
      return t(
        'Simulated broker, paper money only. {ready} of {total} data sources set up.',
        values,
      );
    }
    return t(SECTION_WORDS[section]);
  });

  protected pick(id: string | null): void {
    const section = (id ?? 'display') as SettingsSection;
    this.section.set(section);
    void this.router.navigate([], {
      relativeTo: this.route,
      queryParams: { tab: section === 'display' ? null : section },
      queryParamsHandling: 'merge',
      replaceUrl: true,
    });
  }

  /** The assistant has no model server: System says how to turn it on (F42). */
  protected readonly assistantOff = inject(FeatureFlagsService).assistantOff;

  protected readonly themes: readonly { value: ThemeMode; label: string }[] = [
    { value: 'system', label: msg('System') },
    { value: 'light', label: msg('Light') },
    { value: 'dark', label: msg('Dark') },
  ];

  // System (admins only) ---------------------------------------------------
  /**
   * The server's setup: broker, data sources and cost models. The risk
   * limits are the editable System settings above them.
   * Only admins see it, and only their browser asks for it.
   */
  protected readonly showSystem = computed(() => this.session.can('operations.run'));
  private readonly systemParams = () => (this.showSystem() ? {} : undefined);

  protected readonly broker = resource({
    params: this.systemParams,
    loader: () => this.system.broker(),
  });
  /** Only asked for when the broker is Alpaca (the route is 409 otherwise). */
  protected readonly alpaca = resource({
    params: () =>
      this.showSystem() && this.broker.hasValue() && this.broker.value().kind === 'alpaca'
        ? { kind: 'alpaca' }
        : undefined,
    loader: () => this.system.alpacaStatus(),
  });
  protected readonly sources = resource({
    params: this.systemParams,
    loader: () => this.ingestApi.sources(),
  });
  protected readonly licenceText = LICENCE_TEXT;
  /** A source here is for personal use only: say who that covers (owner decision S4). */
  protected readonly personalSource = computed(
    () => this.sources.hasValue() && this.sources.value().some((x) => x.licence === 'personal'),
  );
  protected readonly costModels = resource({
    params: this.systemParams,
    loader: () => this.labApi.costModels(),
  });

  protected sourceName(id: string): string {
    return SOURCE_NAMES[id] ?? capitalize(id);
  }

  protected readonly brokerFacts = computed<Fact[]>(() => {
    if (!this.broker.hasValue()) return [];
    const b = this.broker.value();
    return [
      { label: msg('Kind'), value: BROKER_KINDS[b.kind] ?? t('Simulated') },
      { label: msg('Account'), value: b.paper ? t('Paper') : t('Live') },
      // These are Alpaca's keys. An IBKR gateway signs in by itself.
      ...(b.kind === 'ibkr'
        ? []
        : [
            {
              label: msg('Credentials'),
              value: b.credentials_configured ? t('Configured') : t('Not configured'),
            },
          ]),
      { label: msg('Live trading'), value: b.allow_live ? t('Allowed') : t('Not allowed') },
    ];
  });

  protected readonly alpacaFacts = computed<Fact[]>(() => {
    if (!this.alpaca.hasValue()) return [];
    const { account, clock } = this.alpaca.value();
    const facts: Fact[] = [];
    if (account) {
      facts.push(
        { label: msg('Account status'), value: account.status },
        // 'Equity' alone is the asset class in Greek, so the account's equity says so.
        {
          label: msg('Account equity'),
          value: formatMoney(account.equity, { currency: account.currency }),
        },
        { label: msg('Cash'), value: formatMoney(account.cash, { currency: account.currency }) },
        {
          label: msg('Buying power'),
          value: formatMoney(account.buying_power, { currency: account.currency }),
        },
        {
          label: msg('Trading'),
          value: account.trading_blocked
            ? t('Blocked')
            : account.can_trade
              ? t('Allowed')
              : t('Not allowed'),
        },
      );
    }
    if (clock) {
      facts.push({
        label: msg('Market'),
        value: clock.is_open
          ? t('Open, closes {at}', { at: formatDateTime(clock.next_close) })
          : t('Closed, opens {at}', { at: formatDateTime(clock.next_open) }),
      });
    }
    return facts;
  });

  protected costRows(preset: CostModelPreset): CostRow[] {
    const s = preset.settings;
    const rows: CostRow[] = [costRow(t('Default'), s.default, s)];
    for (const [cls, costs] of Object.entries(s.asset_classes ?? {})) {
      rows.push(
        costRow(ASSET_CLASS_WORDS[cls] ? t(ASSET_CLASS_WORDS[cls]) : capitalize(cls), costs, s),
      );
    }
    // The same costs everywhere read once, not once per asset class.
    const same = rows.every(
      (r) =>
        r.fee === rows[0].fee &&
        r.spread === rows[0].spread &&
        r.flat === rows[0].flat &&
        r.least === rows[0].least,
    );
    return same && rows.length > 1 ? [{ ...rows[0], scope: t('Every asset class') }] : rows;
  }

  /** "ibkr_tiered" reads "IBKR tiered", "realistic" reads "Realistic". */
  protected presetName(name: string): string {
    const words = name.split('_').map((w) => (w === 'ibkr' ? 'IBKR' : w));
    return capitalize(words.join(' '));
  }

  protected impact(preset: CostModelPreset): string {
    const s = preset.settings;
    return t('{impact} bps, capped at {cap} bps', {
      impact: formatNumber(s.impact_bps ?? 0),
      cap: formatNumber(s.max_impact_bps ?? 500),
    });
  }

  // Actions -----------------------------------------------------------------
  protected setTheme(mode: ThemeMode): void {
    this.theme.setMode(mode);
  }

  protected reloadConfig(): void {
    this.broker.reload();
    this.alpaca.reload();
    this.sources.reload();
    this.costModels.reload();
  }
}

/** Asset classes as the cost table names them. */
const ASSET_CLASS_WORDS: Record<string, string> = {
  equity: msg('Equity'),
  crypto: msg('Crypto'),
  commodity: msg('Commodity'),
  bond: msg('Bond'),
};

/** The system broker's company name. The simulated broker has none. */
const BROKER_KINDS: Readonly<Record<string, string>> = {
  alpaca: 'Alpaca',
  ibkr: 'Interactive Brokers',
};

/** Display names for the data sources the server knows. */
const SOURCE_NAMES: Record<string, string> = {
  eodhd: 'EODHD',
  yahoo: 'Yahoo Finance',
  defillama: 'DefiLlama',
};

/** What a source's licence allows, as the server's settings record it (REQ-DATA-SRC-11). */
const LICENCE_TEXT: Record<'personal' | 'commercial', string> = {
  personal: msg('Personal plan'),
  commercial: msg('Commercial plan'),
};

/** The least fee of one order: a broker schedule brings its own minimum. */
function leastFee(c: AssetClassCosts | undefined, s: CostModelSettings): number {
  const own = c?.fee_min ?? 0;
  if (c?.commission === 'ibkr_fixed') return own + (s.commissions?.ibkr_fixed?.minimum ?? 0);
  if (c?.commission === 'ibkr_tiered') return own + (s.commissions?.ibkr_tiered?.minimum ?? 0);
  return own;
}

function costRow(
  scope: string,
  c: AssetClassCosts | undefined,
  settings: CostModelSettings,
): CostRow {
  return {
    scope,
    // Units sit in the column headers: the cells hold figures only.
    fee: formatNumber(c?.fee_bps ?? 0),
    spread: formatNumber(c?.half_spread_bps ?? 0),
    flat: formatNumber(c?.fee_flat ?? 0, { digits: 2, fixed: true }),
    least: formatNumber(leastFee(c, settings), { digits: 2, fixed: true }),
  };
}

function capitalize(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}
