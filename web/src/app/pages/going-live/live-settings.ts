import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  resource,
  signal,
  viewChild,
} from '@angular/core';
import { LiveService } from '../../api/live.service';
import type { AccountProfileBody, AccountProfileView, LiveAllocationView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDateTime, formatMoney, splitMoney } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import {
  ACCOUNT_TYPE_OPTIONS,
  type AccountType,
  CLIENT_CLASS_OPTIONS,
  type ClientClass,
  DAY_TRADING_RULE_HINTS,
  DAY_TRADING_RULE_OPTIONS,
  type DayTradingRule,
  JURISDICTION_OPTIONS,
  type Jurisdiction,
  MARGIN_RISKS,
  accountRuleWords,
  dayTradingText,
  profileNotes,
  safeguardWords,
} from '../../shared/live-rules';
import { type LiveStage, atBroker, stageWords } from '../../shared/live-stages';
import { FlapFigure } from '../../shared/ui/flap-figure';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PermissionNote } from '../../shared/ui/permission-note';
import { Segmented } from '../../shared/ui/segmented';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { currencyChoices } from '../insights/currencies';
import { StatusPill } from '../../shared/ui/status-pill';
import { LiveCapabilitiesCard } from './live-capabilities-card';
import { LiveStopsCard } from './live-stops-card';
import { LiveMarginPanel } from './live-margin-panel';
import { LiveOptionStrategy } from './live-option-strategy';
import { LiveOptionsCard } from './live-options-card';
import { LivePreviewPanel } from './live-preview-panel';
import { LiveStageCard } from './live-stage-card';

const REASON_MAX = 500;

/** The allocation form as typed. */
export interface AllocationDraft {
  amount: string;
  currency: string;
  reason: string;
}

export interface AllocationErrors {
  amount?: string;
  currency?: string;
  reason?: string;
}

/** Field errors of the allocation form; empty when it can be sent. */
export function allocationErrors(d: AllocationDraft): AllocationErrors {
  const errors: AllocationErrors = {};
  const amount = Number(d.amount);
  if (d.amount.trim() === '') errors.amount = t('Enter an amount.');
  else if (!Number.isFinite(amount) || amount < 0) errors.amount = t('Enter 0 or more.');
  if (!/^[A-Za-z]{3}$/.test(d.currency.trim())) errors.currency = t('Pick a currency.');
  if (!d.reason.trim()) errors.reason = t('Say why. It goes in the audit log.');
  else if (d.reason.length > REASON_MAX) {
    errors.reason = t('At most {n} characters.', { n: REASON_MAX });
  }
  return errors;
}

/** What changed in the real-money settings, for the checklist above them. */
export type SettingsChange =
  | { kind: 'stage'; stage: LiveStage }
  | { kind: 'allocation' }
  | { kind: 'profile' }
  | { kind: 'stops' };

/** A save switches the account to margin (so the risks must be acknowledged). */
export function switchesToMargin(
  current: AccountProfileView | null,
  draft: { account_type: AccountType },
): boolean {
  return draft.account_type === 'margin' && current?.account_type !== 'margin';
}

/** The choices of the profile form. The day trading rule is a margin account's. */
export interface ProfileDraft {
  jurisdiction: Jurisdiction;
  account_type: AccountType;
  client_class: ClientClass;
  day_trading_rule?: DayTradingRule | null;
  day_trading_confirmed_on?: string | null;
}

/** The profile a save sends: the choices, the rest kept as stored. */
export function profileBody(
  current: AccountProfileView | null,
  draft: ProfileDraft,
  baseCurrency: string,
  acknowledged = false,
): AccountProfileBody {
  // Only a margin account has a day trading rule, and only the broker's word sets one.
  const rule = draft.account_type === 'margin' ? (draft.day_trading_rule ?? null) : null;
  return {
    day_trading_rule: rule,
    day_trading_confirmed_on: rule ? (draft.day_trading_confirmed_on ?? null) : null,
    acknowledge_margin_risks: draft.account_type === 'margin' && acknowledged,
    jurisdiction: draft.jurisdiction,
    account_type: draft.account_type,
    client_class: draft.client_class,
    base_currency: current?.base_currency ?? baseCurrency,
    fx_policy: current?.fx_policy ?? 'refuse',
    wash_sale_mode: current?.wash_sale_mode ?? 'warn',
    // Shorts need a margin account: a switch to cash turns them off.
    allow_short: draft.account_type === 'margin' ? (current?.allow_short ?? false) : false,
  };
}

/** "US, cash account, retail client". */
export function profileText(p: {
  jurisdiction: string;
  account_type?: string;
  client_class?: string;
}): string {
  const type = p.account_type ?? 'cash';
  const kind = p.client_class ?? 'retail';
  const word = (label: string | undefined, raw: string) => (label ? t(label) : raw);
  const j = word(
    JURISDICTION_OPTIONS.find((o) => o.value === p.jurisdiction)?.label,
    p.jurisdiction,
  );
  const a = word(ACCOUNT_TYPE_OPTIONS.find((o) => o.value === type)?.label, type);
  const c = word(CLIENT_CLASS_OPTIONS.find((o) => o.value === kind)?.label, kind);
  return t('{place}, {type} account, {client} client', {
    place: j,
    type: a.toLowerCase(),
    client: c.toLowerCase(),
  });
}

/**
 * Real-money settings of one portfolio at a real broker, as sections of its
 * Going live page (F3; it was `/profile/live/:id`): its stage on the way to
 * real money with what moving up needs (19.9), the allocation the owner
 * lets Stonks trade, set by hand only, the account profile that picks the
 * account rules, buying power, which safeguards and account rules act on it
 * (read only), options, and the dry-run order preview. Every change needs a
 * fresh code and is audited, except moving down a stage. Brass shows only
 * at a Real money stage. The host shows it only for a portfolio at a broker.
 */
@Component({
  selector: 'app-live-settings',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    FlapFigure,
    PermissionNote,
    Segmented,
    StatusPill,
    ErrorState,
    LoadingState,
    LiveStageCard,
    LiveMarginPanel,
    LiveCapabilitiesCard,
    LiveStopsCard,
    LivePreviewPanel,
    LiveOptionStrategy,
    LiveOptionsCard,
    TranslatePipe,
  ],
  templateUrl: './live-settings.html',
  styleUrl: './live-settings.scss',
})
export class LiveSettings {
  private readonly live = inject(LiveService);
  private readonly confirm = inject(ConfirmService);
  private readonly stepUp = inject(StepUpService);
  private readonly toasts = inject(ToastService);
  protected readonly session = inject(SessionService);
  protected readonly ctx = inject(PortfolioContextService);
  private readonly stageCard = viewChild(LiveStageCard);

  /** The portfolio, one of the caller's, at a broker. */
  readonly id = input.required<string>();
  /**
   * A setting the checklist reads changed here: the stage (also on its first
   * load), the allocation or the account profile.
   */
  readonly changed = output<SettingsChange>();

  protected readonly portfolio = computed(
    () => this.ctx.options().find((p) => p.id === this.id()) ?? null,
  );
  /** Its own currency; only a new one resets the currency typed below. */
  private readonly baseCurrency = computed(() => this.portfolio()?.base_currency ?? 'USD');
  /** Linked to a real broker, at any stage (paper at Broker paper). */
  protected readonly isLive = computed(() => {
    const p = this.portfolio();
    return p ? atBroker(p) : false;
  });
  /**
   * The portfolio's stage, from the stage card once it has loaded. Starts
   * empty for each portfolio: the page reuses this component when the
   * portfolio changes, and the last portfolio's real-money stage must not
   * carry over.
   */
  protected readonly stage = linkedSignal<string, LiveStage | null>({
    source: this.id,
    computation: () => null,
  });
  /** Real money moves at this stage: only then brass on the figure and the buttons. */
  protected readonly realMoney = computed(() => {
    const s = this.stage();
    return s ? stageWords(s).live : false;
  });
  protected readonly canManage = computed(() => this.session.can('live.manage'));
  protected readonly reasonMax = REASON_MAX;

  protected readonly allocation = resource({
    params: () => (this.isLive() ? { id: this.id() } : undefined),
    loader: ({ params }) => this.live.allocation(params.id),
  });
  protected readonly profile = resource({
    params: () => (this.isLive() ? { id: this.id() } : undefined),
    loader: ({ params }) => this.live.profile(params.id),
  });
  protected readonly rules = resource({
    params: () => (this.isLive() ? { id: this.id() } : undefined),
    loader: ({ params }) => this.live.rules(params.id),
  });

  // ---- allocation -------------------------------------------------------

  protected readonly amount = linkedSignal(() => {
    const a = this.allocation.hasValue() ? this.allocation.value() : null;
    return a?.amount != null ? String(a.amount) : '';
  });
  protected readonly currency = linkedSignal(() => {
    const a = this.allocation.hasValue() ? this.allocation.value() : null;
    return a?.currency ?? this.baseCurrency();
  });
  /** The currencies to pick from, with the stored one kept when it is not listed. */
  protected readonly currencies = computed(() => currencyChoices(this.currency()));
  protected readonly reason = signal('');
  protected readonly tried = signal(false);
  protected readonly savingAllocation = signal(false);

  protected readonly errors = computed(() =>
    allocationErrors({ amount: this.amount(), currency: this.currency(), reason: this.reason() }),
  );
  protected readonly shownErrors = computed<AllocationErrors>(() =>
    this.tried() ? this.errors() : {},
  );

  protected allocationText(a: LiveAllocationView): string {
    return a.amount == null ? t('Not set') : formatMoney(a.amount, { currency: a.currency });
  }

  /** The set amount as board cells: whole part and smaller cents. */
  protected allocationParts(a: LiveAllocationView): [string, string] {
    return splitMoney(this.allocationText(a));
  }

  protected readonly dateTime = formatDateTime;

  async saveAllocation(): Promise<void> {
    this.tried.set(true);
    const p = this.portfolio();
    if (!p || Object.keys(this.errors()).length || this.savingAllocation()) return;
    const amount = Number(this.amount());
    const currency = this.currency().trim().toUpperCase();
    const before = this.allocation.hasValue() ? this.allocation.value() : null;
    const ok = await this.confirm.confirm({
      title: t('Set the allocation of {name}?', { name: p.name }),
      message: t(
        'At the Real money stages Stonks may hold up to this amount in this account. It stays until you change it: there are no automatic steps.',
      ),
      confirmLabel: t('Set allocation'),
      tone: this.realMoney() ? 'danger' : 'default',
      ticket: {
        kind: t('Allocation'),
        live: this.realMoney(),
        lines: [
          { label: t('Portfolio'), value: p.name },
          { label: t('Now'), value: before ? this.allocationText(before) : t('Not set') },
          { label: t('New'), value: formatMoney(amount, { currency }) },
          { label: t('Reason'), value: this.reason().trim(), text: true },
        ],
      },
    });
    if (!ok) return;
    if (!(await this.stepUp.ensure(t('Set the allocation')))) return;
    this.savingAllocation.set(true);
    try {
      // A stale second factor comes back as 403 step_up_required: the session
      // interceptor prompts for a code and retries once.
      const saved = await this.live.setAllocation(p.id, {
        amount,
        currency,
        reason: this.reason().trim(),
      });
      this.allocation.set(saved);
      this.changed.emit({ kind: 'allocation' });
      this.reason.set('');
      this.tried.set(false);
      this.rules.reload();
      this.toasts.success(
        t('Set the allocation of {name} to {amount}.', {
          name: p.name,
          amount: this.allocationText(saved),
        }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.savingAllocation.set(false);
    }
  }

  // ---- account profile --------------------------------------------------

  protected readonly jurisdictions = JURISDICTION_OPTIONS;
  protected readonly accountTypes = ACCOUNT_TYPE_OPTIONS;
  protected readonly clientClasses = CLIENT_CLASS_OPTIONS;

  private readonly stored = computed(() => (this.profile.hasValue() ? this.profile.value() : null));
  protected readonly jurisdiction = linkedSignal<Jurisdiction>(
    () => this.stored()?.jurisdiction ?? 'us',
  );
  protected readonly accountType = linkedSignal<AccountType>(
    () => this.stored()?.account_type ?? 'cash',
  );
  protected readonly clientClass = linkedSignal<ClientClass>(
    () => this.stored()?.client_class ?? 'retail',
  );
  protected readonly dayTradingRules = DAY_TRADING_RULE_OPTIONS;
  /** The rule the broker says it applies ('' while not confirmed). */
  protected readonly dayTradingRule = linkedSignal<DayTradingRule | ''>(
    () => this.stored()?.day_trading_rule ?? '',
  );
  protected readonly dayTradingHint = computed(() => DAY_TRADING_RULE_HINTS[this.dayTradingRule()]);
  /** The server's day (UTC), the latest one it takes. */
  protected readonly today = new Date().toISOString().slice(0, 10);
  protected readonly dayTradingConfirmedOn = linkedSignal<string>(
    () => this.stored()?.day_trading_confirmed_on ?? this.today,
  );
  /** What is wrong with the confirmation day, in plain words. */
  protected readonly confirmedOnError = computed(() => {
    if (this.accountType() !== 'margin' || !this.dayTradingRule()) return null;
    const day = this.dayTradingConfirmedOn();
    if (!day) return msg('Give the day your broker told you.');
    return day > this.today ? msg('That day is in the future.') : null;
  });
  protected readonly savingProfile = signal(false);
  protected readonly marginRisks = MARGIN_RISKS;
  /** The risks of margin, ticked by the owner before a switch to margin. */
  protected readonly acknowledged = signal(false);
  protected readonly toMargin = computed(() => switchesToMargin(this.stored(), this.draft()));
  protected readonly canSaveProfile = computed(
    () =>
      this.profileChanged() &&
      (!this.toMargin() || this.acknowledged()) &&
      this.confirmedOnError() === null,
  );

  private readonly draft = computed(() => {
    const rule = this.accountType() === 'margin' ? this.dayTradingRule() || null : null;
    return {
      jurisdiction: this.jurisdiction(),
      account_type: this.accountType(),
      client_class: this.clientClass(),
      day_trading_rule: rule,
      day_trading_confirmed_on: rule ? this.dayTradingConfirmedOn() : null,
    };
  });
  protected readonly notes = computed(() => profileNotes(this.draft()));
  protected readonly profileChanged = computed(() => {
    const s = this.stored();
    const d = this.draft();
    return (
      !s ||
      s.jurisdiction !== d.jurisdiction ||
      s.account_type !== d.account_type ||
      s.client_class !== d.client_class ||
      (s.day_trading_rule ?? null) !== d.day_trading_rule ||
      (s.day_trading_confirmed_on ?? null) !== d.day_trading_confirmed_on
    );
  });

  protected readonly profileText = profileText;

  async saveProfile(): Promise<void> {
    const p = this.portfolio();
    if (!p || this.savingProfile() || !this.canSaveProfile()) return;
    const current = this.stored();
    const body = profileBody(current, this.draft(), p.base_currency, this.acknowledged());
    const ok = await this.confirm.confirm({
      title: t('Save the account profile of {name}?', { name: p.name }),
      message: this.toMargin()
        ? t(
            'The account rules of the next trading run follow this profile. Stonks checks with the broker that this is a margin account first.',
          )
        : t('The account rules of the next trading run follow this profile.'),
      confirmLabel: t('Save profile'),
      tone: this.realMoney() ? 'danger' : 'default',
      ticket: {
        kind: t('Account profile'),
        live: this.realMoney(),
        lines: [
          { label: t('Portfolio'), value: p.name },
          { label: t('Now'), value: current ? this.profileText(current) : t('Not set') },
          { label: t('New'), value: this.profileText(body) },
          ...(body.account_type === 'margin'
            ? [{ label: t('Day trading rule'), value: dayTradingText(body) }]
            : []),
        ],
      },
    });
    if (!ok) return;
    if (!(await this.stepUp.ensure(t('Change the account profile')))) return;
    this.savingProfile.set(true);
    try {
      const saved = await this.live.setProfile(p.id, body);
      this.profile.set(saved);
      this.changed.emit({ kind: 'profile' });
      this.acknowledged.set(false);
      this.rules.reload();
      this.toasts.success(t('Saved the account profile of {name}.', { name: p.name }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.savingProfile.set(false);
    }
  }

  // ---- rules (read only) -------------------------------------------------

  protected readonly safeguard = safeguardWords;
  protected readonly accountRule = accountRuleWords;

  protected readonly applying = computed(() =>
    this.rules.hasValue() ? this.rules.value().account_rules.filter((r) => r.applies) : [],
  );
  protected readonly notApplying = computed(() =>
    this.rules.hasValue() ? this.rules.value().account_rules.filter((r) => !r.applies) : [],
  );

  /** Stops turned on, or the risk accepted: the gate check reads it. */
  protected onStops(): void {
    this.stageCard()?.reloadChecks();
    this.rules.reload();
    this.changed.emit({ kind: 'stops' });
  }

  protected onStage(stage: LiveStage): void {
    this.stage.set(stage);
    this.changed.emit({ kind: 'stage', stage });
  }

  constructor() {
    void this.ctx.load();
  }
}
