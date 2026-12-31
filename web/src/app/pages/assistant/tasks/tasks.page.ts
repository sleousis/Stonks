import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  computed,
  inject,
  resource,
  signal,
  viewChild,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { AssistantTasksService } from '../../../api/assistant-tasks.service';
import type { TaskRunView, TaskView, TaskWrite } from '../../../api/models';
import { PortfoliosService } from '../../../api/portfolios.service';
import { SessionService } from '../../../core/auth/session.service';
import { formatDateTime, personZone, zoneName } from '../../../core/format/format';
import { errorMessage } from '../../../core/http/api-error';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ToastService } from '../../../core/notify/toast.service';
import { BusyButton } from '../../../shared/ui/busy-button';
import { BriefingPrefs } from '../../../shared/ui/briefing-prefs';
import { GuardedSection } from '../../../shared/ui/guarded-section';
import { PageHeader } from '../../../shared/ui/page-header';
import { PermissionNote } from '../../../shared/ui/permission-note';
import { Segmented, type SegmentOption } from '../../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../../shared/ui/states';
import { dayNames, marketOptions, reasonText, runText, whenText } from './task-text';

type Kind = 'daily' | 'session';
type Moment = 'before-open' | 'after-open' | 'before-close' | 'after-close';

/** Questions to start from: a tap fills the form. */
const EXAMPLES: readonly string[] = [
  msg('What changed in my portfolio since yesterday, and why?'),
  msg('Is there news on the companies I hold that I should read?'),
  msg('Which companies I hold report results in the next seven days?'),
];

const WORK_DAYS = [0, 1, 2, 3, 4];

/**
 * Your tasks for the assistant (CHAT-TASK): questions it asks itself on a
 * schedule. The list shows when each runs next and how its last run ended.
 * One form makes a new task or changes one. A task only reads.
 */
@Component({
  selector: 'app-assistant-tasks-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    BriefingPrefs,
    EmptyState,
    ErrorState,
    GuardedSection,
    LoadingState,
    PageHeader,
    PermissionNote,
    RouterLink,
    Segmented,
    TranslatePipe,
  ],
  templateUrl: './tasks.page.html',
  styleUrl: './tasks.page.scss',
})
export class AssistantTasksPage {
  private readonly api = inject(AssistantTasksService);
  private readonly portfoliosApi = inject(PortfoliosService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
  private readonly router = inject(Router);
  private readonly questionBox = viewChild<ElementRef<HTMLTextAreaElement>>('questionBox');

  readonly tasks = resource({ loader: () => this.api.all() });
  readonly portfolios = resource({ loader: () => this.portfoliosApi.list() });

  protected readonly examples = EXAMPLES;
  protected readonly kinds: readonly SegmentOption<Kind>[] = [
    { value: 'daily', label: msg('At a time of day') },
    { value: 'session', label: msg('Around market hours') },
  ];
  protected readonly moments: readonly { value: Moment; label: string }[] = [
    { value: 'before-open', label: msg('Before it opens') },
    { value: 'after-open', label: msg('After it opens') },
    { value: 'before-close', label: msg('Before it closes') },
    { value: 'after-close', label: msg('After it closes') },
  ];

  /** The task the form changes, or null for a new one. */
  readonly editing = signal<TaskView | null>(null);
  readonly question = signal('');
  readonly condition = signal('');
  readonly kind = signal<Kind>('daily');
  readonly at = signal('08:00');
  readonly zone = signal(personZone());
  readonly days = signal<readonly number[]>(WORK_DAYS);
  readonly market = signal('XNYS');
  readonly minutes = signal('30');
  readonly moment = signal<Moment>('after-close');
  readonly portfolio = signal('');
  readonly errors = signal<Record<string, string>>({});

  /** The id of the task a request runs for, `form` or `pause`. */
  readonly busy = signal<string | null>(null);
  readonly removing = signal<string | null>(null);
  readonly history = signal<{ id: string; runs: TaskRunView[] | null } | null>(null);

  readonly canManage = computed(() => this.session.can('notifications.manage'));
  readonly full = computed(() => {
    const v = this.tasks.hasValue() ? this.tasks.value() : null;
    return !!v && v.items.length >= v.limit;
  });
  readonly markets = computed(() =>
    marketOptions(this.tasks.hasValue() ? this.tasks.value().calendars : []),
  );
  /** Portfolios a task can read: a closed one cannot be picked. */
  readonly openPortfolios = computed(() =>
    (this.portfolios.hasValue() ? this.portfolios.value() : []).filter(
      (p) => p.status !== 'archived',
    ),
  );
  readonly weekdays = computed(() => {
    const long = dayNames('long');
    return dayNames().map((short, i) => ({ short, long: long[i] }));
  });
  readonly zoneText = computed(() =>
    this.zone() === personZone() ? zoneName() : this.zone().replace(/_/g, ' '),
  );

  protected readonly when = whenText;
  protected readonly run = runText;
  protected readonly reason = reasonText;

  protected next(task: TaskView, paused: boolean): string {
    if (!task.enabled) return t('Off');
    if (paused) return t('Paused');
    return task.nextRunAt
      ? t('Next: {date}', { date: formatDateTime(task.nextRunAt) })
      : t('No next date');
  }

  protected portfolioName(id: string | null): string | null {
    if (!id) return null;
    const list = this.portfolios.hasValue() ? this.portfolios.value() : [];
    return list.find((p) => p.id === id)?.name ?? null;
  }

  protected use(example: string): void {
    this.question.set(t(example));
    this.questionBox()?.nativeElement.focus();
  }

  protected toggleDay(day: number): void {
    this.days.update((days) =>
      days.includes(day) ? days.filter((d) => d !== day) : [...days, day].sort((a, b) => a - b),
    );
  }

  edit(task: TaskView): void {
    this.editing.set(task);
    this.errors.set({});
    this.question.set(task.question);
    this.condition.set(task.condition ?? '');
    // its portfolio was closed: the list shows "All my portfolios" instead
    const gone =
      this.portfolios.hasValue() && !this.openPortfolios().some((p) => p.id === task.portfolioId);
    this.portfolio.set(gone ? '' : (task.portfolioId ?? ''));
    const s = task.schedule;
    this.kind.set(s.type);
    if (s.type === 'daily') {
      this.at.set(s.at.slice(0, 5));
      this.zone.set(s.timezone);
      this.days.set(s.weekdays ?? [0, 1, 2, 3, 4, 5, 6]);
    } else {
      const off = s.offsetMinutes ?? 0;
      this.market.set(s.calendar);
      this.minutes.set(String(Math.abs(off)));
      this.moment.set(`${off < 0 ? 'before' : 'after'}-${s.anchor ?? 'close'}`);
    }
    this.questionBox()?.nativeElement.focus();
  }

  /** Back to an empty form. */
  reset(): void {
    this.editing.set(null);
    this.errors.set({});
    this.question.set('');
    this.condition.set('');
    this.portfolio.set('');
    this.kind.set('daily');
    this.at.set('08:00');
    this.zone.set(personZone());
    this.days.set(WORK_DAYS);
  }

  private body(): TaskWrite | null {
    const errors: Record<string, string> = {};
    const question = this.question().trim();
    if (!question) errors['question'] = t('Type the question to ask.');
    let schedule: TaskWrite['schedule'];
    if (this.kind() === 'daily') {
      if (!this.at()) errors['at'] = t('Pick a time.');
      if (!this.days().length) errors['days'] = t('Pick at least one day.');
      schedule = {
        type: 'daily',
        at: this.at(),
        timezone: this.zone(),
        weekdays: this.days().length === 7 ? null : [...this.days()],
      };
    } else {
      const minutes = Number(this.minutes());
      if (this.minutes() === '' || !Number.isInteger(minutes) || minutes < 0 || minutes > 720) {
        errors['minutes'] = t('Type a number of minutes from 0 to 720.');
      }
      const [side, anchor] = this.moment().split('-') as ['before' | 'after', 'open' | 'close'];
      schedule = {
        type: 'session',
        calendar: this.market(),
        anchor,
        offsetMinutes: side === 'before' ? -minutes : minutes,
      };
    }
    this.errors.set(errors);
    if (Object.keys(errors).length) return null;
    return {
      question,
      condition: this.condition().trim() || null,
      schedule,
      portfolioId: this.portfolio() || null,
      enabled: this.enabledNow(),
    };
  }

  /** Whether the task in the form is on. Its switch stays in reach while the
   * form is open, so the list knows it and the opened copy may not. */
  private enabledNow(): boolean {
    const editing = this.editing();
    const items = this.tasks.hasValue() ? this.tasks.value().items : [];
    return (items.find((task) => task.id === editing?.id) ?? editing)?.enabled ?? true;
  }

  async save(): Promise<void> {
    const body = this.body();
    if (!body || this.busy()) return;
    const editing = this.editing();
    this.busy.set('form');
    try {
      const task = editing ? await this.api.change(editing.id, body) : await this.api.create(body);
      this.toasts.success(
        task.nextRunAt
          ? t('Task saved. It runs next on {date}.', { date: formatDateTime(task.nextRunAt) })
          : t('Task saved.'),
      );
      this.reset();
      this.tasks.reload();
    } catch (e) {
      this.errors.set({ form: errorMessage(e) });
    } finally {
      this.busy.set(null);
    }
  }

  /** One request for one task, with its row held meanwhile. */
  private async act(key: string, work: () => Promise<unknown>): Promise<boolean> {
    if (this.busy()) return false;
    this.busy.set(key);
    try {
      await work();
      return true;
    } catch (e) {
      this.toasts.error(errorMessage(e));
      return false;
    } finally {
      this.busy.set(null);
    }
  }

  async toggle(task: TaskView): Promise<void> {
    const { title, question, condition, schedule, portfolioId, enabled } = task;
    await this.act(task.id, () =>
      this.api.change(task.id, {
        title,
        question,
        condition,
        schedule,
        portfolioId,
        enabled: !enabled,
      }),
    );
    this.tasks.reload();
  }

  async runNow(task: TaskView): Promise<void> {
    await this.act(task.id, async () => {
      const { conversationId } = await this.api.runNow(task.id);
      await this.router.navigate(['/assistant', conversationId]);
    });
  }

  async remove(task: TaskView): Promise<void> {
    if (!(await this.act(task.id, () => this.api.remove(task.id)))) return;
    this.removing.set(null);
    if (this.editing()?.id === task.id) this.reset();
    this.toasts.success(t('Task deleted.'));
    this.tasks.reload();
  }

  async pauseAll(paused: boolean): Promise<void> {
    await this.act('pause', async () => this.tasks.set(await this.api.pause(paused)));
  }

  async toggleHistory(task: TaskView): Promise<void> {
    if (this.history()?.id === task.id) {
      this.history.set(null);
      return;
    }
    this.history.set({ id: task.id, runs: null });
    try {
      const { items } = await this.api.runs(task.id);
      if (this.history()?.id === task.id) this.history.set({ id: task.id, runs: items });
    } catch (e) {
      this.history.set(null);
      this.toasts.error(errorMessage(e));
    }
  }
}
