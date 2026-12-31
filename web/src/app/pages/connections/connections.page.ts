import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { ConnectionsService } from '../../api/connections.service';
import type { ConnectionView, ProviderView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { AgoPipe } from '../../shared/format.pipes';
import { BrokerSyncNote } from '../../shared/ui/broker-sync-note';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { Sheet } from '../../shared/ui/sheet';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { BrokerExportsPanel } from './broker-exports-panel';
import { BROWSER_REDIRECT } from './browser-redirect';
import {
  CONNECTION_STATUS_LABEL,
  CSV_PROVIDER,
  KEY_HINTS,
  fieldLabel,
  fieldNoun,
  joinNames,
  offersPaper,
  providerFlow,
  providerGives,
  providerName,
  providerReach,
  withTestLabels,
} from './connection-labels';
import { exchangeCompany } from './exchange-view';
import { OwnGatewayPanel } from './own-gateway-panel';
import { SYNC_STATE_LABEL, syncOf } from './sync-age';

/** A connection with how many accounts it found (null when that read failed). */
interface ConnectionRow {
  connection: ConnectionView;
  accounts: number | null;
}

/** Where the provider's hosted sign-in sends the browser back. */
export const CALLBACK_PATH = '/connections/callback';

/**
 * The trader's broker connections (sync of positions, cash and activity)
 * and the providers an admin turned on. Connecting takes API keys typed
 * here, a gateway picked from a list (IBKR), or a hosted sign-in on the
 * provider's site. Two sentences say exactly when a connection that can
 * trade gets orders (F53). It sits under Going live (F3); files from
 * brokers with no connection come in through the one import at the end.
 */
@Component({
  selector: 'app-connections-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    PageHeader,
    PermissionNote,
    EmptyState,
    ErrorState,
    LoadingState,
    StatusPill,
    RouterLink,
    AgoPipe,
    BrokerExportsPanel,
    BrokerSyncNote,
    OwnGatewayPanel,
    Sheet,
    TranslatePipe,
  ],
  templateUrl: './connections.page.html',
  styleUrl: './connections.page.scss',
})
export class ConnectionsPage {
  private readonly api = inject(ConnectionsService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly router = inject(Router);
  private readonly redirect = inject(BROWSER_REDIRECT);
  protected readonly session = inject(SessionService);

  protected readonly providers = resource({
    loader: async () => withTestLabels(await this.api.providers()),
  });
  protected readonly connections = resource({
    loader: async (): Promise<ConnectionRow[]> =>
      (await this.api.list()).map((connection) => ({
        connection,
        accounts: connection.accounts_count ?? null,
      })),
  });
  /** Only providers that are turned on get a card. */
  protected readonly enabled = computed(() =>
    this.providers.hasValue() ? this.providers.value().filter((p) => p.enabled) : [],
  );
  /** Nothing can be connected until an admin turns a provider on. */
  protected readonly noneEnabled = computed(
    () => this.providers.hasValue() && this.enabled().length === 0,
  );
  /**
   * The server lists turned-off providers to admins only, so an admin gets
   * one line naming them and where to turn them on.
   */
  protected readonly turnedOff = computed(() => {
    if (!this.providers.hasValue()) return '';
    const off = this.providers
      .value()
      .filter((p) => !p.enabled)
      .map((p) => p.display_name);
    if (off.length === 0) return '';
    return off.length === 1
      ? t('{names} is turned off. Turn it on in', { names: joinNames(off) })
      : t('{names} are turned off. Turn them on in', { names: joinNames(off) });
  });

  protected readonly canManage = computed(() => this.session.can('connection.manage'));
  /** A broker reached through a gateway (IBKR) is turned on. */
  protected readonly gatewayBroker = computed(() => this.enabled().some((p) => p.needs_gateway));
  protected readonly stateLabel = SYNC_STATE_LABEL;
  protected readonly syncOf = syncOf;
  protected readonly statusLabel = CONNECTION_STATUS_LABEL;
  protected readonly gives = providerGives;
  protected readonly flow = providerFlow;
  protected readonly reach = providerReach;
  protected readonly company = exchangeCompany;
  protected readonly fieldLabel = fieldLabel;
  protected readonly offersPaper = offersPaper;

  // ---- connect with keys --------------------------------------------------
  /** The provider whose key form is open. */
  protected readonly keysFor = signal<string | null>(null);
  /** Typed key values; cleared when the form closes. Never logged or echoed. */
  protected readonly keyValues = signal<Record<string, string>>({});
  protected readonly keyLabel = signal('');
  /** What coins at a crypto exchange trade in; '' = the first one offered. */
  protected readonly coinCurrency = signal('');
  protected readonly paper = signal(true);
  protected readonly keysSubmitted = signal(false);
  protected readonly busy = signal<string | null>(null);

  /** The provider whose key sheet is open. */
  protected readonly keysProvider = computed(
    () => this.enabled().find((p) => p.name === this.keysFor()) ?? null,
  );

  /** One sentence from the lists: what is connected and what could be. */
  protected readonly standfirst = computed(() => {
    if (!this.connections.hasValue() || !this.providers.hasValue()) {
      return t('Link your brokerage so Stonks can read your positions, cash and activity.');
    }
    const rows = this.connections.value();
    const n = rows.length;
    const ready = this.enabled().length;
    const can =
      ready === 1 ? t('1 broker you can connect') : t('{n} brokers you can connect', { n: ready });
    const Can = `${can[0].toUpperCase()}${can.slice(1)}`;
    if (n === 0) return t('Nothing connected yet. {can}.', { can: Can });
    const needs = rows.filter((r) => r.connection.status === 'error');
    const linked = n === 1 ? t('1 connection') : t('{n} connections', { n });
    const attention = needs.length ? t(', {n} needing a look', { n: needs.length }) : '';
    return `${linked}${attention}. ${Can}.`;
  });

  protected closeKeys(): void {
    this.resetKeys();
    this.keysFor.set(null);
  }

  protected isCsv(c: ConnectionView): boolean {
    return c.provider === CSV_PROVIDER;
  }

  protected connectLabel(p: ProviderView): string {
    return p.needs_gateway ? t('Connect') : t('Connect with keys');
  }

  protected keyHint(p: ProviderView): string | null {
    return KEY_HINTS[p.name] ?? null;
  }

  protected missingText(p: ProviderView, field: string): string {
    return p.needs_gateway && field === 'gateway'
      ? t('Pick a gateway.')
      : t('Enter the {field}.', { field: fieldNoun(field) });
  }

  protected providerName(name: string): string {
    return providerName(this.providers.hasValue() ? this.providers.value() : undefined, name);
  }

  protected toggleKeys(p: ProviderView): void {
    this.resetKeys();
    if (this.keysFor() === p.name) {
      this.keysFor.set(null);
      return;
    }
    this.keysFor.set(p.name);
  }

  protected setKey(field: string, value: string): void {
    this.keyValues.update((v) => ({ ...v, [field]: value }));
  }

  protected missing(p: ProviderView, field: string): boolean {
    return this.keysSubmitted() && !(this.keyValues()[field] ?? '').trim();
  }

  async connectWithKeys(p: ProviderView): Promise<void> {
    this.keysSubmitted.set(true);
    const values = this.keyValues();
    if (p.credential_fields.some((f) => !(values[f] ?? '').trim()) || this.busy()) return;
    const ok = await this.confirm.confirm({
      title: t('Connect {broker}?', { broker: p.display_name }),
      message: p.needs_gateway
        ? t('Stonks checks the gateway, then reads your accounts.')
        : t(
            'Stonks checks the keys, then reads your accounts. It keeps the keys encrypted and never shows them again.',
          ),
      confirmLabel: t('Connect'),
    });
    if (!ok) return;
    const fields: Record<string, string> = {};
    for (const f of p.credential_fields) fields[f] = values[f].trim();
    if (offersPaper(p)) fields['paper'] = this.paper() ? 'true' : 'false';
    this.busy.set(p.name);
    try {
      const connection = await this.api.connectWithKeys({
        provider: p.name,
        fields,
        label: this.keyLabel().trim() || null,
        ...(p.exchange
          ? { coin_currency: this.coinCurrency() || p.exchange.coin_currencies[0] }
          : {}),
      });
      this.toasts.success(t('Connected {broker}.', { broker: p.display_name }));
      this.resetKeys();
      this.keysFor.set(null);
      await this.router.navigate(['/connections', connection.id]);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }

  async startPortal(p: ProviderView): Promise<void> {
    if (this.busy()) return;
    const ok = await this.confirm.confirm({
      title: t('Sign in at {broker}?', { broker: p.display_name }),
      message: t(
        'You leave Stonks to sign in on the {broker} site, then come back here to finish.',
        { broker: p.display_name },
      ),
      confirmLabel: t('Continue to {broker}', { broker: p.display_name }),
    });
    if (!ok) return;
    this.busy.set(p.name);
    try {
      const link = await this.api.startPortal({
        provider: p.name,
        redirect_uri: `${this.redirect.origin()}${CALLBACK_PATH}`,
      });
      this.redirect.go(link.url);
    } catch {
      // The error interceptor already showed the API's message.
      this.busy.set(null);
    }
  }

  private resetKeys(): void {
    this.keyValues.set({});
    this.keyLabel.set('');
    this.coinCurrency.set('');
    this.paper.set(true);
    this.keysSubmitted.set(false);
  }
}
