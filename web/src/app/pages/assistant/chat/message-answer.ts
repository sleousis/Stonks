import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  ViewEncapsulation,
  afterRenderEffect,
  computed,
  inject,
  input,
  output,
  viewChild,
  viewChildren,
} from '@angular/core';

import type { Figure, SuggestedOrder } from '../../../api/assistant-events';
import { MarkdownView } from '../../../shared/markdown/markdown-view';
import { type ChatMessage, type ToolRow, type VersionInfo, answerText } from './chat-state';
import { answerLang } from './answer-lang';
import { type EndingAction, EndingLine } from './ending-line';
import { AnswerInfo } from './grounding/answer-info';
import { answerSource } from './grounding/answer-source';
import {
  FIGURE_STYLES,
  groundingNote,
  markFigures,
  marksOf,
  openingLines,
  quietLines,
} from './grounding/figure-marks';
import { LongPress } from './long-press';
import {
  type FeedbackChoice,
  type MessageAction,
  MessageActions,
  type OtherModel,
} from './message-actions';
import { MessageTime, shortTime } from './message-time';
import { NoticeLine } from './notice-line';
import { OutcomeLine } from './outcome-line';
import { COPY } from './copy';
import { LiveClock, compactCount, formatDuration } from './live-clock';
import { StatusLine } from './status-line';
import { ThinkingBlock } from './thinking-block';
import { VersionNav } from './version-nav';
import { ChangesList } from './tools/changes-list';
import { ToolGroup } from './tools/tool-group';
import { SuggestedOrderCard } from './widgets/suggested-order-card';
import { WidgetHost } from './widgets/widget-host';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { personZone } from '../../../core/format/format';
import { activeLanguage } from '../../../core/i18n/language';

/** The tool rows, widgets and orders of one tools part, in call order. */
export function partTools(ids: readonly string[], tools: Record<string, ToolRow>): ToolRow[] {
  return ids.map((id) => tools[id]).filter((t): t is ToolRow => !!t);
}

/**
 * One answer (spec 9.3): reasoning, text and tool rows interleaved as they
 * streamed, widgets and suggested orders under the tool that made them, the
 * ending line, notices, grounding marks and the outcome. aria-busy while it
 * streams; the caret shows only on the open text block (CHAT-STREAM-12).
 */
@Component({
  selector: 'app-message-answer',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    AnswerInfo,
    ChangesList,
    EndingLine,
    MarkdownView,
    MessageActions,
    MessageTime,
    NoticeLine,
    OutcomeLine,
    SuggestedOrderCard,
    StatusLine,
    ThinkingBlock,
    ToolGroup,
    VersionNav,
    WidgetHost,
    LongPress,
  ],
  template: `
    @let m = message();
    <h3 class="visually-hidden">{{ 'Assistant said, {time}' | t: { time: when() } }}</h3>
    @for (line of openers(); track $index) {
      <!-- Stale data and a past day open the answer (CHAT-GRND-5, CHAT-GRND-9). -->
      <p class="opener">{{ line }}</p>
    }
    <div class="answer" [attr.aria-busy]="m.streaming" (appLongPress)="openActions()">
      @for (p of m.parts; track $index) {
        @if (p.kind === 'text') {
          <!-- dir="auto": a right-to-left answer reads right to left; code stays ltr (CHAT-A11Y-11). -->
          <app-markdown
            class="text"
            dir="auto"
            [markdown]="p.text"
            [streaming]="p.streaming"
            [attr.lang]="p.streaming ? null : langOf(p.text)"
          />
        } @else if (p.kind === 'thinking') {
          <app-thinking-block [part]="p" [streaming]="m.streaming" />
        } @else {
          @let rows = rowsOf(p.ids);
          <app-tool-group
            [rows]="rows"
            [running]="m.streaming"
            [watched]="watched()"
            [fetchFull]="fetchFull()"
            (undo)="undo.emit($event)"
          />
          @for (t of rows; track t.id) {
            @for (w of t.widgets; track w.kind) {
              <app-widget-host [widget]="w" [timeZone]="timeZone()" />
            }
            @for (oid of t.orderIds; track oid) {
              @if (orders()[oid]; as o) {
                <app-suggested-order-card
                  [order]="o"
                  [now]="coarseNow()"
                  [timeZone]="timeZone()"
                  (discard)="discardOrder.emit($event)"
                  (recheck)="recheckOrder.emit($event)"
                  (source)="showStep.emit($event)"
                />
              }
            }
          }
        }
      }
    </div>
    @if (live()) {
      <!-- The live line sits at the tail of the running answer (spec 4.2). -->
      <app-status-line />
    }
    @for (n of m.notices; track $index) {
      <app-notice-line [notice]="n" />
    }
    <app-ending-line
      [ending]="m.ending"
      [error]="m.error"
      [outcome]="m.outcome"
      [maxSteps]="m.summary?.toolSteps ?? maxSteps()"
      [isAdmin]="isAdmin()"
      [autoRetry]="watched()"
      (act)="endingAct.emit($event)"
    />
    @if (!m.streaming) {
      @if (summaryLine(); as line) {
        <p class="summary">{{ line }}</p>
      }
      @if (figuresNote() || showInfo() || quiet().length) {
        <!-- One line: the figures note, then the "About this answer" button. -->
        <div class="meta">
          @if (figuresNote(); as g) {
            <p class="grnd">{{ g }}</p>
          }
          @for (line of quiet(); track $index) {
            <!-- A fresh broker sync and a test after the model's cutoff (CHAT-GRND-19, 20). -->
            <p class="grnd">{{ line }}</p>
          }
          @if (showInfo()) {
            <app-answer-info [grounding]="m.grounding" [facts]="m.info" [timeZone]="timeZone()" />
          }
        </div>
      }
      @if (sourceLine(); as line) {
        <!-- Where the data came from, its day and "not advice" (REQ-UX-XAREA-6). -->
        <p class="source-line">{{ line }}</p>
      }
      @if (m.outcome; as o) {
        <app-changes-list
          [changes]="o.changes"
          (show)="showStep.emit($event)"
          (undo)="undo.emit($event)"
        />
        <app-outcome-line [outcome]="o" />
      }
      @if (m.id !== null && (hasText() || versions())) {
        <div class="foot">
          @if (hasText()) {
            <app-message-actions
              [markdown]="markdown()"
              [rating]="m.feedback"
              [canRegenerate]="!running()"
              [otherModels]="otherModels()"
              [readKey]="m.key"
              [lang]="voiceLang(markdown())"
              [link]="link()"
              [journalId]="canJournal() ? m.id : null"
              (act)="act.emit($event)"
              (regenerateWith)="regenerateWith.emit($event)"
              (feedback)="feedback.emit($event)"
            />
          }
          <span class="end">
            @if (versions(); as v) {
              <app-version-nav
                [info]="v"
                [disabled]="running()"
                (switchTo)="switchVersion.emit($event)"
                (blocked)="versionBlocked.emit()"
              />
            }
            @if (m.info?.modelLabel; as label) {
              <!-- The model that answered (CHAT-MODEL-10). -->
              <span class="model">{{
                m.info.thinking ? ('{model}, thinking' | t: { model: label }) : label
              }}</span>
            }
            <app-message-time [at]="m.createdAt" [timeZone]="timeZone()" />
          </span>
        </div>
      }
    }
  `,
  styles: [
    `
      app-message-answer {
        display: block;
        margin: var(--space-3) 0 var(--space-4);
        min-width: 0;
        max-width: 100%;
      }
      app-message-answer .answer {
        min-width: 0;
        line-height: 1.6;
        overflow-wrap: anywhere;
      }
      app-message-answer .text {
        display: block;
      }
      app-message-answer .summary {
        margin: var(--space-2) 0 0;
        color: var(--muted);
        font-family: var(--font-mono);
        font-size: var(--text-xs);
        font-variant-numeric: tabular-nums;
      }
      /* The caret blinks only while text arrives; otherwise it rests solid and muted (F11). */
      .caret-rest app-message-answer div.open > :last-child::after,
      .caret-rest app-message-answer div.open:empty::after {
        animation: none;
        background: var(--muted);
      }
      app-message-answer .meta {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: var(--space-2);
        margin: var(--space-2) 0 0;
      }
      app-message-answer .opener {
        margin: 0 0 var(--space-2);
        color: var(--warn-ink, var(--ink-2));
        font-size: var(--text-sm);
      }
      app-message-answer .grnd {
        margin: 0;
        color: var(--muted);
        font-size: var(--text-xs);
      }
      app-message-answer .source-line {
        margin: var(--space-2) 0 0;
        color: var(--ink-2);
        font-size: var(--text-xs);
        overflow-wrap: anywhere;
      }
      app-message-answer .foot {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        gap: var(--space-1);
      }
      app-message-answer .foot .model {
        color: var(--muted);
        font-size: var(--text-xs);
      }
      app-message-answer .foot .end {
        display: inline-flex;
        align-items: center;
        gap: var(--space-1);
        margin-left: auto;
      }
    `,
    FIGURE_STYLES,
  ],
  encapsulation: ViewEncapsulation.None,
})
export class MessageAnswer {
  readonly message = input.required<ChatMessage>();
  readonly tools = input.required<Record<string, ToolRow>>();
  readonly orders = input.required<Record<string, SuggestedOrder>>();
  /** A turn is running in this chat (disables Answer again). */
  readonly running = input(false);
  /** This is the running answer: the live line sits at its tail (spec 4.2). */
  readonly live = input(false);
  /** The turn this page watched live: its groups stay open, its summary shows (F6, C-LIVE-2). */
  readonly watched = input(false);
  readonly timeZone = input(personZone());
  readonly isAdmin = input(false);
  readonly maxSteps = input(8);
  readonly fetchFull = input<((id: string) => Promise<string | null>) | null>(null);
  /** Earlier answers to the same question (CHAT-MSG-5): "< 1/2 >" in the foot. */
  readonly versions = input<VersionInfo | null>(null);
  /** Installed models other than the chat's own, for Answer again with (CHAT-MSG-9). */
  readonly otherModels = input<readonly OtherModel[]>([]);
  /** A link that opens the chat at this answer (CHAT-MSG-15). */
  readonly link = input<string | null>(null);
  /** Save to journal shows under the answer (CHAT-MSG-10). */
  readonly canJournal = input(false);

  readonly endingAct = output<Exclude<EndingAction, null>>();
  readonly act = output<MessageAction>();
  /** Answer again with another model, for this one version (CHAT-MSG-9). */
  readonly regenerateWith = output<string>();
  readonly feedback = output<FeedbackChoice>();
  readonly discardOrder = output<string>();
  /** Re-check price on an expired or moved draft (CHAT-GENUI-10). */
  readonly recheckOrder = output<string>();
  readonly undo = output<string>();
  readonly showStep = output<string>();
  /** "Compute it" on a figure not from Stonks data (CHAT-GRND-15). */
  readonly compute = output<Figure>();
  /** "See why" on a data-quality mark (CHAT-GRND-17): an in-app link. */
  readonly openLink = output<string>();
  readonly switchVersion = output<number>();
  readonly versionBlocked = output<void>();

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly actions = viewChild(MessageActions);
  private readonly groups = viewChildren(ToolGroup);

  /** A long press on the answer opens its actions sheet (CHAT-PHONE-8). */
  protected openActions(): void {
    this.actions()?.openSheet();
  }
  /** Expiries and figure age move every 10 s, never on the live tick (F18). */
  protected readonly coarseNow = inject(LiveClock).coarse;
  /** "Answered in 1 m 3 s · 4 steps · 2.1k tokens · 38 tok/s" (C-LIVE-2). */
  protected readonly summaryLine = computed(() => {
    const m = this.message();
    const s = m.summary;
    if (!this.watched() || !s || m.error || m.ending !== 'answered') return null;
    return COPY['C-LIVE-2'](
      formatDuration(s.elapsedMs),
      s.steps,
      s.completionTokens ? compactCount(s.completionTokens) : null,
      s.tokensPerSecond,
    );
  });
  protected readonly when = computed(() => shortTime(this.message().createdAt, this.timeZone()));
  protected readonly markdown = computed(() => answerText(this.message()));
  protected readonly hasText = computed(() => this.markdown().trim().length > 0);
  /** A failed turn with no text has nothing to explain: no "About this answer" button. */
  protected readonly showInfo = computed(() => {
    const m = this.message();
    if (m.error && !this.hasText()) return false;
    return !!(m.grounding || m.info);
  });
  protected readonly openers = computed(() => {
    const m = this.message();
    if (m.streaming || !this.hasText()) return [];
    return openingLines(m.grounding, this.timeZone(), this.coarseNow());
  });
  protected readonly quiet = computed(() => {
    const m = this.message();
    if (m.streaming || !this.hasText()) return [];
    return quietLines(m.grounding, this.timeZone(), this.coarseNow());
  });
  protected readonly sourceLine = computed(() =>
    answerSource(this.message(), this.tools(), this.timeZone()),
  );
  protected readonly figuresNote = computed(() => {
    const m = this.message();
    if (!this.hasText() || m.error || m.ending === 'stopped') return null;
    return groundingNote(m.grounding, m.textEndedAt, this.coarseNow());
  });

  constructor() {
    // Mark figures once the text is final and grounding arrived (CHAT-GRND-1).
    afterRenderEffect(() => {
      const m = this.message();
      if (m.streaming || !m.grounding) return;
      const tz = this.timeZone();
      // The check reads the final answer: only its last text part is marked,
      // so a figure in an earlier step's text never takes its mark.
      const texts = Array.from(
        this.host.nativeElement.querySelectorAll<HTMLElement>('app-markdown.text'),
      );
      const last = texts.at(-1);
      if (last)
        markFigures(
          last,
          marksOf(m.grounding),
          tz,
          (f) => {
            if (f.source?.toolCallId) this.showStep.emit(f.source.toolCallId);
          },
          { onCompute: (f) => this.compute.emit(f), onLink: (link) => this.openLink.emit(link) },
        );
    });
  }

  /** Unfold the card of a tool call when it is one of this answer. */
  reveal(toolCallId: string): void {
    for (const group of this.groups()) group.reveal(toolCallId);
  }

  protected rowsOf(ids: readonly string[]): ToolRow[] {
    return partTools(ids, this.tools());
  }

  /** Detected languages of this answer's finished texts, so a check runs once per text. */
  private readonly langs = new Map<string, string | null>();

  /** The voice for Read aloud: the answer's own language, else the console's (CHAT-MSG-11). */
  protected voiceLang(text: string): string {
    return this.langOf(text) ?? activeLanguage();
  }

  /** The text's language when it differs from the console's (CHAT-A11Y-20). */
  protected langOf(text: string): string | null {
    const ui = activeLanguage();
    const key = `${ui}\u0000${text}`;
    if (!this.langs.has(key)) this.langs.set(key, answerLang(text, ui));
    return this.langs.get(key) ?? null;
  }
}
