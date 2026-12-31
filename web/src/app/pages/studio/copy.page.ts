import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { StudioService } from '../../api/studio.service';
import { SessionService } from '../../core/auth/session.service';
import { formatDateTime } from '../../core/format/format';
import { ApiError } from '../../core/http/api-error';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { say } from './flow/flow-model';

/**
 * A copy another member sent, opened from its link (REQ-FLOW-SHARE-2). It
 * says who wrote it (another member), how often it was checked before and
 * what does not come along. Looking takes nothing: only "Take the copy"
 * makes a draft, and the link then stops working.
 */
@Component({
  selector: 'app-copy-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    EmptyState,
    ErrorState,
    LoadingState,
    PageHeader,
    PermissionNote,
    RouterLink,
    TranslatePipe,
  ],
  template: `
    @if (gone()) {
      <app-page-header
        [title]="'A strategy for you' | t"
        [description]="'Another member sent you a link to it.' | t"
        backPath="/studio"
        [backLabel]="'Drafts' | t"
      />
      <app-empty-state
        [title]="'This link does not work any more' | t"
        [message]="
          'A link opens once, for 7 days, and never for the person who sent it. Ask for a new one.'
            | t
        "
      >
        <a routerLink="/studio" class="btn btn-primary">{{ 'Back to drafts' | t }}</a>
      </app-empty-state>
    } @else if (read.error(); as err) {
      <app-page-header
        [title]="'A strategy for you' | t"
        [description]="'Another member sent you a link to it.' | t"
        backPath="/studio"
        [backLabel]="'Drafts' | t"
      />
      <app-error-state
        [title]="'Could not open this link' | t"
        [error]="err"
        (retry)="read.reload()"
      />
    } @else if (!read.hasValue()) {
      <app-page-header
        [title]="'A strategy for you' | t"
        [description]="'Another member sent you a link to it.' | t"
        backPath="/studio"
        [backLabel]="'Drafts' | t"
      />
      <app-loading-state [label]="'Opening the link' | t" [rows]="4" />
    } @else {
      @let c = read.value();
      <app-page-header
        [title]="c.name || ('A strategy for you' | t)"
        backPath="/studio"
        [backLabel]="'Drafts' | t"
        [description]="
          'Built by another member. Take a copy to look at it, change it and test it yourself.' | t
        "
      />
      <dl>
        @if (c.hypothesis) {
          <div>
            <dt>{{ 'Why it should work, in their words' | t }}</dt>
            <dd class="quote">{{ c.hypothesis }}</dd>
          </div>
        }
        @if (c.notes.trim()) {
          <div>
            <dt>{{ 'Their notes' | t }}</dt>
            <dd class="quote">{{ c.notes }}</dd>
          </div>
        }
        <div>
          <dt>{{ 'Checked before' | t }}</dt>
          <dd>{{ checks() }}</dd>
        </div>
        @if (c.lockbox_opened) {
          <div>
            <dt>{{ 'Final check' | t }}</dt>
            <dd>
              {{
                'Already done by the person who sent it, so a good final result here proves less.'
                  | t
              }}
            </dd>
          </div>
        }
        @for (l of c.missing_lists; track l.block) {
          <div>
            <dt>{{ 'Does not come along' | t }}</dt>
            <dd>
              {{ say(l.text) }}.
              {{ 'You pick your own stocks before the first test.' | t }}
            </dd>
          </div>
        }
        <div>
          <dt>{{ 'The link works until' | t }}</dt>
          <dd class="num">{{ until() }}</dd>
        </div>
      </dl>
      <p class="sub">
        {{
          'Your copy is private and nothing trades. The person who sent it never sees what you do with it.'
            | t
        }}
      </p>
      @if (canLab()) {
        <button
          type="button"
          class="btn btn-primary"
          id="copy-take"
          [disabled]="busy()"
          [attr.aria-busy]="busy()"
          (click)="take()"
        >
          {{ busy() ? ('Copying…' | t) : ('Take the copy' | t) }}
        </button>
      } @else {
        <app-permission-note permission="lab.run" />
      }
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    dl {
      max-width: 48rem;
      margin: 0;
      border-bottom: 1px solid var(--rule);
      > div {
        display: grid;
        gap: var(--space-1) var(--space-6);
        padding: var(--space-3) 0;
        border-top: 1px solid var(--rule);
        @include bp.from-tablet {
          grid-template-columns: 14rem minmax(0, 1fr);
        }
      }
    }
    dt {
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
    dd {
      max-width: 65ch;
      margin: 0;
      overflow-wrap: anywhere;
    }
    .quote {
      white-space: pre-line;
    }
    .num {
      font-family: var(--font-mono);
      font-size: var(--text-sm);
      font-variant-numeric: tabular-nums;
    }
    .sub {
      max-width: 65ch;
      margin: var(--space-4) 0;
      color: var(--ink-2);
    }
    @include bp.phone {
      #copy-take {
        width: 100%;
      }
    }
  `,
})
export class CopyPage {
  private readonly studio = inject(StudioService);
  private readonly session = inject(SessionService);
  private readonly router = inject(Router);
  private readonly toasts = inject(ToastService);

  readonly token = input.required<string>();

  protected readonly say = say;
  protected readonly busy = signal(false);
  protected readonly canLab = computed(() => this.session.can('lab.run'));
  protected readonly read = resource({
    params: () => ({ token: this.token() }),
    loader: ({ params }) => this.studio.copyPreview(params.token),
  });
  /** Used, too old or your own. A refused or a failed read says so instead. */
  protected readonly gone = computed(() => {
    const err = this.read.error();
    return err instanceof ApiError && (err.status === 404 || err.status === 422);
  });
  protected readonly until = computed(() =>
    this.read.hasValue() ? formatDateTime(this.read.value().expires_at) : '',
  );
  protected readonly checks = computed(() => {
    if (!this.read.hasValue()) return '';
    const { n_checks: n, checks_unknown: unknown } = this.read.value();
    if (unknown) {
      return t('At least {n} times. Earlier checks are unknown. Your copy starts from there.', {
        n,
      });
    }
    if (n === 0) return t('Never.');
    return n === 1
      ? t('1 time. Your copy starts from there.')
      : t('{n} times. Your copy starts from there.', { n });
  });

  protected async take(): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      const copy = await this.studio.takeCopy(this.token());
      this.toasts.success(t('Made {name}.', { name: copy.name }));
      await this.router.navigate(['/studio', copy.draft_id], { replaceUrl: true });
    } catch {
      this.read.reload(); // The interceptor said why. Used up meanwhile: the page says so.
    } finally {
      this.busy.set(false);
    }
  }
}
