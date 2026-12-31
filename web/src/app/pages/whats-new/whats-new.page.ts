import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  resource,
  signal,
  untracked,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { WhatsNewNoteView } from '../../api/models';
import { WhatsNewService } from '../../api/whats-new.service';
import { SessionService } from '../../core/auth/session.service';
import { FeatureFlagsService } from '../../core/features/feature-flags.service';
import { wordsLocale } from '../../core/format/format';
import { activeLanguage } from '../../core/i18n/language';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { WhatsNewDot } from '../../core/whats-new/whats-new-dot';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { navViewer } from '../../shell/nav-items';
import { StopTradingVisibility } from '../../shell/stop-visibility';
import { byDay, firstDays, linkedPage } from './whats-new-view';

const KIND_WORDS: Readonly<Record<WhatsNewNoteView['kind'], string>> = {
  new: msg('New'),
  better: msg('Better'),
  fixed: msg('Fixed'),
};

/** Notes shown before "Show older updates". */
export const FIRST_NOTES = 40;

/**
 * What's new (REQ-UX-NEWS-1): what changed in Stonks, told to the person who
 * uses it, by day and newest first. The notes ship with the build that
 * serves this page. Opening the page clears the dot in the menu on every
 * device; the notes that were new keep a small mark until the page is left.
 */
@Component({
  selector: 'app-whats-new-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [EmptyState, ErrorState, LoadingState, PageHeader, RouterLink, TranslatePipe],
  template: `
    <app-page-header
      [title]="heading | t"
      [description]="'What changed in Stonks and what it means for you, newest first.' | t"
    />
    @if (news.hasValue()) {
      @for (day of shown(); track day.date) {
        <section class="page-section day" [attr.aria-labelledby]="'day-' + day.date">
          <div class="section-head">
            <h2 [id]="'day-' + day.date">
              <time [attr.datetime]="day.date">{{ dayName(day.date) }}</time>
            </h2>
            @if (day.version; as version) {
              <span class="version">{{ 'Version {version}' | t: { version } }}</span>
            }
          </div>
          <ul class="notes">
            @for (note of day.notes; track note.id) {
              <li class="note">
                <p class="marks">
                  <span class="kind" [attr.data-kind]="note.kind">{{ kinds[note.kind] | t }}</span>
                  @if (note.audience === 'admins') {
                    <span class="admins">{{ 'For admins' | t }}</span>
                  }
                </p>
                <div class="text">
                  <h3>
                    {{ said(note.title) }}
                    @if (!note.seen) {
                      <span class="unseen-dot" aria-hidden="true"></span>
                      <span class="visually-hidden">{{ '(not seen before)' | t }}</span>
                    }
                  </h3>
                  <p class="body">{{ said(note.body) }}</p>
                  @if (pageOf(note); as page) {
                    <a class="text-link" [routerLink]="note.link">{{
                      'Open {page}' | t: { page: page.label | t }
                    }}</a>
                  }
                </div>
              </li>
            }
          </ul>
        </section>
      } @empty {
        <app-empty-state
          [title]="'Nothing new yet' | t"
          [message]="'When something in Stonks changes for you, you read about it here.' | t"
        />
      }
      @if (hidden()) {
        <button type="button" class="btn older" (click)="showAll.set(true)">
          {{ 'Show older updates' | t }}
        </button>
      }
    } @else if (news.error(); as err) {
      <app-error-state [error]="err" (retry)="news.reload()" />
    } @else {
      <app-loading-state [label]="'Loading what is new' | t" [rows]="5" />
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
    }
    .day + .day {
      margin-top: var(--section-gap);
    }
    .version {
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-label);
    }
    .notes {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .note {
      display: grid;
      gap: var(--space-2) var(--space-6);
      padding: var(--space-5) 0;
      border-bottom: 1px solid var(--rule);
      @include bp.from-tablet {
        grid-template-columns: 8rem minmax(0, 1fr);
      }
    }
    .note:last-child {
      border-bottom: 0;
    }
    .marks {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      align-content: start;
      gap: var(--space-1) var(--space-2);
      margin: 0;
    }
    /* The word says the kind; New is filled so it leads at a glance. */
    .kind {
      display: inline-flex;
      align-items: center;
      height: 22px;
      padding: 0 9px;
      border: 1px solid var(--rule-control);
      border-radius: var(--r-pill);
      color: var(--ink-2);
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
      white-space: nowrap;
    }
    .kind[data-kind='new'] {
      border-color: var(--ink);
      background: var(--ink);
      color: var(--bg);
    }
    .admins {
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
    }
    .text {
      display: grid;
      justify-items: start;
      gap: var(--space-1);
      min-width: 0;
    }
    h3 {
      margin: 0;
      font-size: var(--text-lead);
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    h3 .unseen-dot {
      margin-left: var(--space-1);
    }
    .body {
      max-width: var(--measure);
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-body);
      line-height: var(--leading-body);
      overflow-wrap: anywhere;
    }
    .text-link {
      margin-top: var(--space-1);
    }
    .older {
      margin-top: var(--space-6);
    }
  `,
})
export class WhatsNewPage {
  private readonly api = inject(WhatsNewService);
  private readonly dot = inject(WhatsNewDot);
  private readonly session = inject(SessionService);
  private readonly viewer = navViewer(
    this.session,
    inject(FeatureFlagsService),
    inject(StopTradingVisibility),
  );

  protected readonly heading = msg("What's new");
  protected readonly kinds = KIND_WORDS;
  /** A note in the console language, in English when it has no such text. */
  protected said(text: WhatsNewNoteView['title']): string {
    return (text as Record<string, string>)[activeLanguage()] ?? text.en;
  }
  protected readonly news = resource({ loader: () => this.api.list() });
  protected readonly showAll = signal(false);

  private readonly days = computed(() =>
    byDay(this.news.hasValue() ? this.news.value().notes : []),
  );
  protected readonly shown = computed(() =>
    this.showAll() ? this.days() : firstDays(this.days(), FIRST_NOTES),
  );
  protected readonly hidden = computed(() => this.shown().length < this.days().length);

  constructor() {
    effect(() => {
      if (!this.news.hasValue()) return;
      // Someone who said no to new terms only reads: saving this would ask them again.
      if (this.session.consentDeclined()) return;
      const fresh = this.news.value().notes.filter((n) => !n.seen);
      untracked(() => void this.dot.markSeen(fresh.map((n) => n.id)));
    });
  }

  /** "8 December 2026": a calendar day, the same in every time zone. */
  protected dayName(date: string): string {
    return new Intl.DateTimeFormat(wordsLocale(), {
      day: 'numeric',
      month: 'long',
      year: 'numeric',
      timeZone: 'UTC',
    }).format(new Date(`${date}T00:00:00Z`));
  }

  protected pageOf(note: WhatsNewNoteView) {
    return linkedPage(note.link, this.viewer);
  }
}
