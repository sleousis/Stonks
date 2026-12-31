import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { OrderDraftsService } from '../../../api/order-drafts.service';
import { ANNOUNCER, SHEET_STACK, STATUS_PORT } from '../contracts';
import { ChatSession } from './chat-session';
import { CHAT_PLACE } from '../shell/chat-place';
import { Composer } from './composer';
import { composerKeyAction } from './composer-keys';
import { COPY } from './copy';
import { highlightMatch } from './search-highlight';
import { focusAfterStop, focusOnSuggestedOrder } from './focus';
import { FollowScroll } from './follow-scroll';
import { ReadingAnchor } from './reading-anchor';
import { HistoryDivider } from './history-divider';
import { QueuePanel } from './queue-panel';
import { StaleLine } from './stale-line';
import { AwayRecap } from './away-recap';
import { FRESH_DELTA_MS } from './chat-session';
import { LiveClock } from './live-clock';
import { PlanCard } from './plan-card';
import { TabSignal } from './tab-signal';
import { SwitchStrip } from './switch-strip';
import { ConfirmCard } from './tools/confirm-card';
import { type QuestionAnswer, QuestionCard } from './tools/question-card';
import { Transcript } from './transcript';
import { ApiError } from '../../../core/http/api-error';
import { markSeen, unreadAnswer } from './seen-answers';
import { answerSelection } from './ask-about';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';
import { jsonCodec, readStored, writeStored } from '../../../core/storage/stored';

const SCROLL_KEY = 'stonks.assistant.scroll';
const SCROLLS = jsonCodec<Record<string, number>>((v) =>
  v && typeof v === 'object' ? (v as Record<string, number>) : undefined,
);

/** Remembered scroll positions per chat for this tab (CHAT-CONV-21). */
export function rememberScroll(key: string, top: number): void {
  const all = readStored(SCROLL_KEY, SCROLLS, {}, 'session');
  // Storage blocked: positions are not kept.
  writeStored(SCROLL_KEY, { ...all, [key]: Math.round(top) }, SCROLLS, 'session');
}

/** While the reader scrolls, how often the reading place is noted (CHAT-PHONE-15). */
const ANCHOR_EVERY_MS = 150;

export function recallScroll(key: string): number | null {
  const v = readStored(SCROLL_KEY, SCROLLS, {}, 'session')[key];
  return typeof v === 'number' ? v : null;
}

/**
 * One chat (contracts.ts, spec 9.2): transcript, cards waiting for you, the
 * status line, the queue and the composer. Closing it never stops a turn;
 * only Stop does. SHELL owns the page around it.
 */
@Component({
  // eslint-disable-next-line @angular-eslint/component-selector
  selector: 'stk-chat-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    RouterLink,
    ConfirmCard,
    Composer,
    HistoryDivider,
    QueuePanel,
    QuestionCard,
    PlanCard,
    StaleLine,
    SwitchStrip,
    Transcript,
  ],
  providers: [ChatSession, LiveClock],
  host: { '(document:keydown)': 'onKey($event)' },
  template: `
    <div
      #scroller
      class="scroller"
      data-region="transcript"
      [class.caret-rest]="caretRest()"
      (scroll)="onScroll()"
    >
      <div class="column">
        @if (session.source(); as src) {
          <p class="branched">
            {{ 'Copied from another chat.' | t }}
            <a
              [routerLink]="['/assistant', src.conversationId]"
              [queryParams]="src.messageId ? { m: src.messageId } : {}"
              >{{ 'Open the original' | t }}</a
            >
          </p>
        }
        @if (session.loading() && !session.messages().length) {
          <p class="loading" aria-hidden="true">{{ 'Loading the chat' | t }}</p>
        } @else if (session.loadError(); as e) {
          <div class="load-error" role="alert">
            <p>{{ e }}</p>
            <button type="button" class="btn" (click)="reload()">{{ 'Retry' | t }}</button>
          </div>
        } @else if (!session.messages().length) {
          <div class="empty"><ng-content select="[stkEmptyState]" /></div>
        }
        @if (dropped()) {
          <app-history-divider [summary]="summary()" />
        }
        <app-stale-line
          [lastDataAt]="lastDataAt()"
          [now]="now()"
          [timeZone]="timeZone()"
          (refresh)="refreshFigures()"
        />
        <app-transcript
          #transcript
          [timeZone]="timeZone()"
          [(editingId)]="editingId"
          (discardOrder)="discard($event)"
          (undo)="undoChange($event)"
          (recheckOrder)="recheck($event)"
          (focusComposer)="composer()?.focus()"
        />
        @if (session.pendingInterrupt(); as it) {
          @if (it.reason === 'confirm') {
            <app-confirm-card
              [interrupt]="it"
              [now]="now()"
              [busy]="deciding()"
              (decide)="decide(it.id, $event)"
            />
          } @else {
            <app-question-card
              [interrupt]="it"
              [now]="now()"
              [busy]="deciding()"
              (answer)="answer(it.id, $event)"
            />
          }
        }
      </div>
    </div>
    @if (askAbout(); as a) {
      <!-- Text selected in an answer can be quoted into the composer (CHAT-CONV-18). -->
      <button
        type="button"
        class="ask-about"
        [style.top.px]="a.top"
        [style.left.px]="a.left"
        (pointerdown)="$event.preventDefault()"
        (mousedown)="$event.preventDefault()"
        (click)="askAboutSelection()"
      >
        {{ 'Ask about this' | t }}
      </button>
    }
    <div class="dock">
      <div class="column">
        @if (follow.showJump()) {
          <button type="button" class="jump" (click)="follow.jump()">
            {{ 'Jump to latest' | t }}
          </button>
        }
        <app-switch-strip
          [now]="now()"
          [chatModel]="session.modelId()"
          [thinking]="session.state().conversation.thinking ?? false"
          (thinkingOff)="session.setThinking(false)"
        />
        <app-plan-card />
        @if (recap(); as r) {
          @if (!session.away()) {
            <!-- the return lines in the transcript say it already (CHAT-FAIL-25) -->
            <p class="recap">{{ r }}</p>
          }
        }
        <app-queue-panel
          #queue
          [queue]="session.queue()"
          [(editingId)]="queueEditId"
          (focusComposer)="composer()?.focus()"
        />
        <app-composer
          data-region="composer"
          [draftKey]="draftKey()"
          [conversationId]="conversationId()"
          [editing]="editingId() !== null || queueEditId() !== null"
          [online]="online()"
          (editLast)="transcriptRef()?.editLast()"
          (editLastQueued)="queueRef()?.editLast()"
          (cancelEdit)="cancelEdits()"
          (sent)="onSent()"
          (rewindEdit)="editingId.set($event.messageId)"
        >
          <ng-container stkComposerTray><ng-content select="[stkComposerTray]" /></ng-container>
          <ng-container stkComposerTools><ng-content select="[stkComposerTools]" /></ng-container>
        </app-composer>
      </div>
    </div>
  `,
  styles: `
    .ask-about {
      position: fixed;
      z-index: var(--z-menu);
      min-height: var(--touch-min);
      padding: 0 var(--space-3);
      border: 1px solid var(--rule-control);
      border-radius: var(--r-pill);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      font-size: var(--text-sm);
      box-shadow: var(--shadow-overlay);
      cursor: pointer;
    }
    .ask-about:hover {
      background: var(--sunk);
    }
    :host {
      display: flex;
      flex-direction: column;
      height: 100%;
      min-height: 0;
      min-width: 0;
    }
    .scroller {
      flex: 1;
      min-height: 0;
      overflow-x: hidden;
      overflow-y: auto;
      overscroll-behavior: contain;
      scrollbar-gutter: stable;
      /* The Jump to latest pill floats over the scroller's foot: an element
         scrolled into view for focus stops above it (CHAT-A11Y-10, WCAG 2.4.11). */
      scroll-padding-bottom: calc(var(--space-10) + var(--space-3));
    }
    .column {
      width: 100%;
      max-width: 48rem;
      margin: 0 auto;
      padding: 0 var(--space-4);
      min-width: 0;
    }
    .dock {
      position: relative;
      padding: var(--space-2) 0 max(var(--space-2), env(safe-area-inset-bottom));
      background: var(--bg);
    }
    .jump {
      position: absolute;
      top: calc(-1 * var(--space-10));
      left: 50%;
      min-height: var(--touch-min);
      padding: 0 var(--space-4);
      border: 1px solid var(--rule-control);
      border-radius: var(--r-pill);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      font-size: var(--text-sm);
      box-shadow: var(--shadow-overlay);
      transform: translateX(-50%);
      cursor: pointer;
    }
    .jump:focus-visible,
    .btn:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .recap {
      margin: 0 0 var(--space-2);
      color: var(--muted);
      font-size: var(--text-xs);
      font-variant-numeric: tabular-nums;
    }
    .loading,
    .check {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .branched {
      margin: var(--space-3) 0 0;
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .branched a {
      display: inline-block;
      padding-block: var(--space-2);
    }
    .loading {
      padding: var(--space-8) 0;
      color: var(--muted);
      font-size: var(--text-xs);
      text-align: center;
    }
    .load-error {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-3);
      margin: var(--space-6) 0;
      padding: var(--space-3) var(--space-4);
      border: 1px solid color-mix(in srgb, var(--down) 45%, transparent);
      border-radius: var(--r-sheet);
      background: var(--down-soft);
    }
    .load-error p {
      margin: 0;
    }
    .btn {
      min-height: 32px;
      padding: 0 var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      cursor: pointer;
    }
    @media (pointer: coarse) {
      .jump,
      .btn {
        min-height: var(--touch-min);
      }
    }
    @media (max-width: 480px) {
      .column {
        padding: 0 var(--space-3);
      }
    }
    /* Beside another page the panel already keeps the margins (CHAT-PHONE-16). */
    :host-context(.beside) .column {
      padding: 0;
    }
  `,
})
export class ChatView {
  readonly conversationId = input<string | null>(null);
  readonly draftKey = input<string>('new');
  readonly focusMessageId = input<number | null>(null);
  /** The search words that opened this chat at a message: the match is marked (CHAT-LIST-6). */
  readonly focusQuery = input<string | null>(null);
  /** The next new chat is temporary (CHAT-PRIV-9). */
  readonly temporary = input(false);
  readonly conversationCreated = output<string>();
  /** A new chat was stored while another one is open: it only joins the list. */
  readonly conversationStored = output<string>();
  readonly titleChanged = output<string>();
  /** Chat settings the server confirmed (Thinking), for the header chip and the Tools sheet (CHAT-CONV-10). */
  readonly settingsChanged = output<{ thinking?: boolean; model?: string | null }>();

  protected readonly session = inject(ChatSession);
  /** The context share the running or last watched turn reported (CHAT-MEM-5). */
  readonly liveContextPct = computed(() => this.session.contextPct());
  private readonly status = inject(STATUS_PORT);
  private readonly place = inject(CHAT_PLACE);
  private readonly sheets = inject(SHEET_STACK);
  private readonly announcer = inject(ANNOUNCER);
  private readonly drafts = inject(OrderDraftsService, { optional: true });
  private readonly scroller = viewChild<ElementRef<HTMLElement>>('scroller');
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  protected readonly composer = viewChild(Composer);
  protected readonly transcriptRef = viewChild(Transcript);
  protected readonly queueRef = viewChild(QueuePanel);

  protected readonly editingId = signal<number | null>(null);
  protected readonly queueEditId = signal<string | null>(null);
  protected readonly deciding = signal(false);
  protected readonly online = signal(typeof navigator === 'undefined' ? true : navigator.onLine);
  /** Server time, ticking each second (timers, expiries). */
  protected readonly now = signal(0);
  protected readonly timeZone = computed(() => this.status.prefs().timeZone);
  protected readonly follow = new FollowScroll(() => this.scroller()?.nativeElement ?? null);
  private readonly anchor = new ReadingAnchor(() => this.scroller()?.nativeElement ?? null);
  protected readonly dropped = computed(() =>
    this.session
      .state()
      .notices.some(
        (n) =>
          n.kind === 'context_dropped' || n.kind === 'summarized' || n.kind === 'context_truncated',
      ),
  );
  protected readonly summary = computed(() => {
    const n = this.session.state().notices.find((x) => x.kind === 'summarized');
    const t = n?.data?.['summary'];
    return typeof t === 'string' ? t : null;
  });
  protected readonly lastDataAt = computed(() => {
    const ms = this.session.messages();
    for (let i = ms.length - 1; i >= 0; i--) {
      const g = ms[i].grounding;
      if (g?.asOf) return g.asOf.newest;
    }
    return null;
  });
  private readonly clock = inject(LiveClock);
  /** The caret rests, solid and muted, when no delta came for 2 s (F11). */
  protected readonly caretRest = computed(() => {
    if (!this.session.isRunning()) return false;
    this.clock.second();
    return Date.now() - this.session.lastDeltaAt() >= FRESH_DELTA_MS;
  });
  private readonly away = new AwayRecap();
  /** "While you were away: ..." above the composer (C-LIVE-6). */
  protected readonly recap = this.away.line;
  private readonly tabSignal = new TabSignal();
  /** The chat whose finished answers count as seen once in sight (CHAT-CONV-21). */
  private seenFor: string | null = null;
  /** Text selected inside one answer and where to offer "Ask about this" (CHAT-CONV-18). */
  protected readonly askAbout = signal<{ text: string; top: number; left: number } | null>(null);

  constructor() {
    const destroyRef = inject(DestroyRef);
    // Open the chat for each id; keep the old one's scroll position.
    let openedKey: string | null = null;
    effect(() => {
      const on = this.temporary();
      untracked(() => this.session.newChatTemporary(on));
    });
    effect(() => {
      const id = this.conversationId();
      const key = this.draftKey();
      const focus = this.focusMessageId();
      untracked(() => {
        if (openedKey && this.scroller())
          rememberScroll(openedKey, this.scroller()!.nativeElement.scrollTop);
        if (id && openedKey === `new` && this.session.created() === id) {
          openedKey = id;
          return;
        }
        openedKey = id ?? 'new';
        this.seenFor = null;
        this.editingId.set(null);
        this.queueEditId.set(null);
        void this.session.open(id, key, focus).then(() => this.restoreScroll(id, focus));
      });
    });
    effect(() => {
      const id = this.session.created();
      if (id) untracked(() => this.conversationCreated.emit(id));
    });
    effect(() => {
      const id = this.session.stored();
      if (id) untracked(() => this.conversationStored.emit(id));
    });
    effect(() => {
      const t = this.session.title();
      if (t) untracked(() => this.titleChanged.emit(t));
    });
    // Follow new text per frame batch while the reader is at the end.
    effect(() => {
      this.session.state();
      untracked(() => queueMicrotask(() => this.follow.afterGrow(this.session.isRunning())));
    });
    // After a stop, focus the stopped answer's Retry when the stop came from
    // outside the composer (CHAT-A11Y-4); never an older answer's.
    effect(() => {
      const from = this.session.lastStopFrom();
      const running = this.session.isRunning();
      if (running || !from) return;
      untracked(() => {
        const key = this.session.lastStopKey();
        this.session.lastStopFrom.set(null);
        setTimeout(() => {
          if (focusAfterStop(from) !== 'retry') return;
          const root = this.scroller()?.nativeElement;
          const answer = key
            ? root?.querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"]`)
            : null;
          const b = answer?.querySelector<HTMLElement>('[data-ending-action]');
          if (b) b.focus();
          else if (answer) answer.focus();
          else this.composer()?.focus();
        });
      });
    });
    // A suggested order drafted during a turn takes focus when the turn ends,
    // only if nothing was typed; otherwise C-A11Y-4 is announced (CHAT-A11Y-6).
    let ordersAtStart: number | null = null;
    effect(() => {
      const running = this.session.isRunning();
      const n = Object.keys(this.session.state().orders).length;
      untracked(() => {
        if (running) {
          if (ordersAtStart === null) ordersAtStart = n;
          return;
        }
        const before = ordersAtStart;
        ordersAtStart = null;
        if (before === null || n <= before) return;
        const c = this.composer();
        const target = focusOnSuggestedOrder(
          !c || c.text().length === 0,
          c?.typedDuringTurn() ?? false,
        );
        if (target === 'order_card') {
          setTimeout(() => {
            const cards = this.scroller()?.nativeElement.querySelectorAll<HTMLElement>(
              'app-suggested-order-card article',
            );
            const card = cards?.[cards.length - 1];
            if (card) card.focus();
            else this.announcer.announce(COPY['C-A11Y-4']);
          });
        } else this.announcer.announce(COPY['C-A11Y-4']);
      });
    });
    // Thinking as the server has it, for the header chip (CHAT-CONV-10).
    let thinkingSeen: boolean | undefined;
    effect(() => {
      const t = this.session.state().conversation.thinking;
      untracked(() => {
        if (t === undefined || t === thinkingSeen) return;
        thinkingSeen = t;
        this.settingsChanged.emit({ thinking: t });
      });
    });
    // The chat's model as the server has it, for the header chip (CHAT-MODEL-9).
    let modelSeen: string | null | undefined;
    effect(() => {
      const m = this.session.state().conversation.model;
      untracked(() => {
        if (m === undefined || m === modelSeen) return;
        modelSeen = m;
        this.settingsChanged.emit({ model: m });
      });
    });
    const tick = setInterval(() => this.now.set(this.session.now()), 1000);
    this.now.set(this.session.now());
    // The one live ticker reads server time and runs only while a run is set (spec 4.9).
    this.clock.useSource(() => this.session.now());
    effect(() => {
      const live = this.session.isRunning();
      untracked(() => this.clock.setLive(live));
    });
    // The tab title and the away recap follow the turn (spec 4.8).
    effect(() => {
      const s = this.session.state();
      const running = s.run !== null;
      const waiting = this.session.pendingInterrupt() !== null;
      untracked(() => {
        this.tabSignal.update(running, waiting);
        this.away.update(s, running);
        // An answer that finishes in sight is read (CHAT-CONV-21).
        const visible = typeof document === 'undefined' || document.visibilityState !== 'hidden';
        if (!running && s.conversationId && s.conversationId === this.seenFor && visible)
          markSeen(s.conversationId, s.messages);
      });
    });
    // A send dismisses the recap.
    effect(() => {
      this.session.isRunning();
      untracked(() => this.away.dismissOnSend(this.session.messages()));
    });
    const onSelection = () => this.readSelection();
    if (typeof document !== 'undefined') document.addEventListener('selectionchange', onSelection);
    destroyRef.onDestroy(() => {
      if (typeof document !== 'undefined')
        document.removeEventListener('selectionchange', onSelection);
    });
    const on = () => this.online.set(true);
    const off = () => this.online.set(false);
    if (typeof window !== 'undefined') {
      window.addEventListener('online', on);
      window.addEventListener('offline', off);
    }
    // Focus the composer when a chat opens (CHAT-A11Y-4), but not on a touch screen:
    // there it would pop the keyboard over half the chat and hide the bottom nav (spec 9.8).
    afterNextRender(() => {
      if (!globalThis.matchMedia?.('(pointer: coarse)').matches) this.composer()?.focus();
    });
    // Only a reader's own scroll up stops the follow (CHAT-STREAM-2): mark
    // their wheel, touch, key and pointer presses on the transcript.
    const intent = () => this.follow.noteUserIntent();
    const intentEvents = ['wheel', 'touchstart', 'keydown', 'pointerdown'] as const;
    afterNextRender(() => {
      const el = this.scroller()?.nativeElement;
      for (const ev of intentEvents) el?.addEventListener(ev, intent, { passive: true });
    });
    destroyRef.onDestroy(() => {
      const el = this.scroller()?.nativeElement;
      for (const ev of intentEvents) el?.removeEventListener(ev, intent);
    });
    // Rotation, split screen and the keyboard resize the transcript: keep the
    // end while following, else the message the reader was on (CHAT-PHONE-15).
    // Nothing is re-created, so the composer text and open sheets stay too.
    afterNextRender(() => {
      const el = this.scroller()?.nativeElement;
      if (!el || typeof ResizeObserver === 'undefined') return;
      let last: string | null = null;
      const ro = new ResizeObserver((entries) => {
        const r = entries[entries.length - 1]?.contentRect;
        if (!r) return;
        const size = `${Math.round(r.width)}x${Math.round(r.height)}`;
        const first = last === null;
        if (size === last) return;
        last = size;
        if (first) return;
        if (this.follow.following()) this.follow.toEnd(false);
        else this.anchor.restore();
      });
      ro.observe(el);
      destroyRef.onDestroy(() => ro.disconnect());
    });
    destroyRef.onDestroy(() => {
      clearInterval(tick);
      if (this.anchorTimer) clearTimeout(this.anchorTimer);
      this.clock.setLive(false);
      this.tabSignal.dispose();
      this.away.dispose();
      if (openedKey && this.scroller())
        rememberScroll(openedKey, this.scroller()!.nativeElement.scrollTop);
      if (typeof window !== 'undefined') {
        window.removeEventListener('online', on);
        window.removeEventListener('offline', off);
      }
      this.session.dispose();
    });
  }

  private restoreScroll(id: string | null, focus: number | null): void {
    queueMicrotask(() => {
      const el = this.scroller()?.nativeElement;
      if (!el) return;
      // An answer that finished while you were away opens at its start (CHAT-CONV-21).
      const messages = this.session.state().messages;
      const unread = id && focus === null ? unreadAnswer(id, messages) : null;
      if (id) {
        markSeen(id, messages);
        this.seenFor = id;
      }
      if (unread) {
        const msg = el.querySelector<HTMLElement>(`[data-key="${CSS.escape(unread.key)}"]`);
        if (msg && typeof msg.scrollIntoView === 'function') {
          msg.scrollIntoView({ block: 'start' });
          return;
        }
      }
      if (focus !== null) {
        const msg = el.querySelector<HTMLElement>(`[data-message-id="${focus}"]`);
        if (msg) {
          const q = this.focusQuery();
          if (q) highlightMatch(msg, q);
          msg.scrollIntoView({ block: 'start' });
          msg.focus();
          return;
        }
      }
      const saved = id ? recallScroll(id) : null;
      if (saved !== null) el.scrollTop = saved;
      else this.follow.toEnd(false);
    });
  }

  /** Offer "Ask about this" above text selected in one answer (CHAT-CONV-18). */
  private readSelection(): void {
    const root = this.scroller()?.nativeElement;
    const sel = typeof window === 'undefined' ? null : window.getSelection();
    const text = root ? answerSelection(sel, root) : null;
    if (!text || !sel) {
      if (this.askAbout()) this.askAbout.set(null);
      return;
    }
    const range = sel.getRangeAt(0);
    const box =
      typeof range.getBoundingClientRect === 'function'
        ? range.getBoundingClientRect()
        : (sel.anchorNode?.parentElement?.getBoundingClientRect() ?? null);
    const width = typeof window === 'undefined' ? 1024 : window.innerWidth;
    const top = box ? (box.top > 60 ? box.top - 52 : box.bottom + 8) : 8;
    const left = box ? Math.min(Math.max(8, box.left + box.width / 2 - 80), width - 168) : 8;
    this.askAbout.set({ text, top, left });
  }

  protected askAboutSelection(): void {
    const a = this.askAbout();
    if (!a) return;
    this.session.quote(a.text);
    this.askAbout.set(null);
    window.getSelection()?.removeAllRanges();
  }

  protected onScroll(): void {
    // The Ask about this button follows its selection.
    if (this.askAbout()) this.readSelection();
    this.follow.onScroll(this.session.isRunning());
    this.noteAnchor();
  }

  private anchorTimer: ReturnType<typeof setTimeout> | null = null;
  /**
   * The first message on screen, noted at once and then at most every
   * ANCHOR_EVERY_MS while the reader scrolls: finding it asks the browser for
   * every message of a long chat (CHAT-PERF-10).
   */
  private noteAnchor(): void {
    if (this.anchorTimer) return;
    this.anchor.note();
    this.anchorTimer = setTimeout(() => {
      this.anchorTimer = null;
      this.anchor.note();
    }, ANCHOR_EVERY_MS);
  }

  protected onSent(): void {
    this.follow.jump();
  }

  protected reload(): void {
    void this.session.open(this.conversationId(), this.draftKey(), this.focusMessageId());
  }

  protected refreshFigures(): void {
    const last = [...this.session.messages()]
      .reverse()
      .find((m) => m.role === 'assistant' && m.id !== null);
    if (last) void this.session.refreshFigures(last);
  }

  protected cancelEdits(): void {
    if (this.queueEditId() !== null) this.queueEditId.set(null);
    else this.transcriptRef()?.cancelEdit();
  }

  protected async decide(id: string, d: 'confirm' | 'cancel'): Promise<void> {
    const runId = this.interruptRun();
    if (!runId) return;
    this.deciding.set(true);
    try {
      await this.session.resume(runId, id, d);
    } finally {
      this.deciding.set(false);
    }
  }

  protected async answer(id: string, a: QuestionAnswer): Promise<void> {
    const runId = this.interruptRun();
    if (!runId) return;
    this.deciding.set(true);
    try {
      if (a.decision === 'accept') await this.session.resume(runId, id, 'accept', a.answer);
      else await this.session.resume(runId, id, a.decision === 'decline' ? 'decline' : 'cancel');
    } finally {
      this.deciding.set(false);
    }
  }

  /** The run a waiting card belongs to: the newest answer's run. */
  private interruptRun(): string | null {
    const ms = this.session.messages();
    for (let i = ms.length - 1; i >= 0; i--)
      if (ms[i].role === 'assistant' && ms[i].runId) return ms[i].runId;
    return null;
  }

  /**
   * Re-check price (CHAT-GENUI-10): the server drafts it again at a fresh
   * quote, and the new card arrives on the chat's event stream under the old
   * one. A refusal (the price left the band, a cap) is said, not hidden.
   */
  protected async recheck(draftId: string): Promise<void> {
    if (!this.drafts) return;
    try {
      await this.drafts.recheck(draftId);
      this.announcer.announce(t('Checked again at a fresh price. Review the new card.'));
    } catch (err) {
      const detail = err instanceof ApiError && err.status === 409 ? err.message : '';
      this.announcer.announce(
        detail
          ? t('Cannot check it again: {reason}', { reason: detail })
          : t('Cannot check it again right now. Try again.'),
      );
    }
  }

  /** Undo on a change the assistant made (CHAT-TOOL-9): the result is spoken. */
  protected async undoChange(toolCallId: string): Promise<void> {
    const problem = await this.session.undoChange(toolCallId);
    this.announcer.announce(problem ?? COPY['C-TOOL-26']);
  }

  protected async discard(draftId: string): Promise<void> {
    if (!this.drafts) return;
    try {
      await this.drafts.reject(draftId, 'Discarded in the assistant chat');
      this.announcer.announce(t('Suggested order discarded'));
    } catch {
      this.announcer.announce(t('Cannot discard right now. Try again in Approvals.'));
    }
  }

  /**
   * Escape outside the composer follows the same order (CHAT-QUEUE-16). It is
   * heard on the document, so it still works after an edit or a queue row
   * closed and focus fell to the page body. A dialog, menu or other control
   * outside the chat keeps its own Escape.
   */
  protected onKey(e: KeyboardEvent): void {
    if (e.key === 'Escape') this.away.dismiss();
    if (e.key !== 'Escape' || e.defaultPrevented) return;
    const t = e.target instanceof Element ? e.target : null;
    const inChat = !!t && this.host.nativeElement.contains(t);
    const onBody = !t || t === document.body || t === document.documentElement;
    // Beside another page an Escape on the page itself is not for the chat.
    if (!inChat && (!onBody || this.place.beside)) return;
    if (t?.closest('[role="dialog"], [role="alertdialog"], dialog, [role="menu"]')) return;
    const action = composerKeyAction({
      key: 'Escape',
      shiftKey: e.shiftKey,
      ctrlKey: e.ctrlKey,
      metaKey: e.metaKey,
      altKey: e.altKey,
      composing: e.isComposing,
      touchKeyboard: false,
      inComposer: false,
      composerEmpty: true,
      sheetOpen: this.sheets.openCount() > 0,
      editing: this.editingId() !== null || this.queueEditId() !== null,
      queueCount: this.session.queue().items.length,
      running: this.session.isRunning(),
    });
    if (action === 'none') return;
    e.preventDefault();
    if (action === 'stop') {
      void this.session.stop('elsewhere');
      return;
    }
    void this.composer()?.run(action);
  }
}
