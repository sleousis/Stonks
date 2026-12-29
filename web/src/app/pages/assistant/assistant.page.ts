import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  computed,
  effect,
  inject,
  signal,
  untracked,
  viewChild,
} from '@angular/core';

import {
  AssistantConversationsService,
  type ChatPatch,
} from '../../api/assistant-conversations.service';
import { AssistantPrefsService } from '../../api/assistant-prefs.service';
import { AssistantChatService } from '../../api/assistant-chat.service';
import { AssistantService } from '../../api/assistant.service';
import { SessionService } from '../../core/auth/session.service';
import { errorMessage } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { takeSharedItems } from '../../core/pwa/shared-files';
import { ConnectivityService } from '../../core/pwa/connectivity.service';
import { saveFile } from '../../shared/ui/export-button';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { AttachMenu, AttachmentTray } from './attachments/attach-menu';
import { AttachmentStore } from './attachments/attachment-store';
import {
  ANNOUNCER,
  ATTACHMENTS_PORT,
  SESSION_PORT,
  SHEET_STACK,
  SKILL_PORT,
  MODEL_PORT,
  STATUS_PORT,
} from './contracts';
import { SkillEditor } from './skills/skill-editor';
import { SkillMenu } from './skills/skill-menu';
import { SkillMenuState } from './skills/skill-port';
import { SkillStore } from './skills/skill-store';
import { ChatList } from './shell/chat-list';
import { ChatListStore } from './shell/chat-list-store';
import { Announcer } from './chat/announcer';
import { ChatCommandBus, type CommandRequest } from './chat/commands';
import { ViewPrefs } from './chat/view-prefs';
import { ChatView } from './chat/chat-view';
import { ContextMeter } from './shell/context-meter';
import { COPY, copy } from './shell/copy';
import { EmptyChat } from './shell/empty-chat';
import { EnvelopeSheet, haltScope } from './shell/envelope-sheet';
import { type ChipRemoval, type ChipSheet, HeaderChips } from './shell/header-chips';
import { KeyboardViewport } from './shell/keyboard-viewport';
import { PresenceReporter } from './shell/presence';
import {
  SHARE_ID,
  SHARE_PARAMS,
  hasShareParams,
  mergeShared,
  sharedText,
} from './shell/share-target';
import { DraftStore } from './chat/draft-store';
import type { ChatSummary, Prefs, SearchHit, Starter } from './shell/models';
import { NotSetUp } from './shell/not-set-up';
import { PanelSheet } from './shell/panel-sheet';
import { SessionGuard, SessionSheet } from './shell/session-guard';
import { SettingsSheet } from './shell/settings-sheet';
import { ShareSheet } from './shell/share-sheet';
import { SheetStack } from './shell/sheet-stack';
import { ShortcutSheet } from './shell/shortcut-sheet';
import { lastAnswerText } from './shell/last-answer';
import { nextRegion } from './shell/regions';
import { type PageShortcut, isMac, matchPageShortcut } from './shell/shortcuts';
import { ModelSlotStore } from './shell/model-slot-store';
import { CHAT_PLACE } from './shell/chat-place';
import { StatusStore } from './shell/status-store';
import { type ToolsChange, ToolsSheet } from './shell/tools-sheet';
import { TraceSheet } from './shell/trace-sheet';
import type { TurnView } from '../../api/models';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** Warm the model at most once a minute (CHAT-PERF-6). */
export const WARM_EVERY_MS = 60_000;
/** An edge swipe opens the list in the installed app (CHAT-PHONE-8). */
export const EDGE_PX = 24;
export const SWIPE_PX = 60;

type PageSheet = ChipSheet | 'settings' | 'shortcuts' | 'share' | null;

/**
 * The assistant page (spec 9.8 to 9.10): the chat list and the chat, the
 * header chips and their sheets, banners, skills, attachments and the
 * page keys. The transcript and composer are CONSOLE-CORE's chat view; this
 * page provides the ports it reads (contracts.ts). Desktop shows the list
 * beside the chat; a phone shows one at a time, the list as its own screen.
 */
@Component({
  selector: 'app-assistant-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    ChatList,
    ChatView,
    Announcer,
    EmptyChat,
    NotSetUp,
    HeaderChips,
    ContextMeter,
    EnvelopeSheet,
    ToolsSheet,
    SettingsSheet,
    ShareSheet,
    ShortcutSheet,
    TraceSheet,
    PanelSheet,
    SessionSheet,
    SkillMenu,
    SkillEditor,
    AttachMenu,
    AttachmentTray,
    ModeStamp,
    LoadingState,
    ErrorState,
  ],
  providers: [
    StatusStore,
    AttachmentStore,
    ChatListStore,
    SessionGuard,
    SheetStack,
    KeyboardViewport,
    SkillStore,
    SkillMenuState,
    ModelSlotStore,
    { provide: MODEL_PORT, useExisting: ModelSlotStore },
    { provide: STATUS_PORT, useExisting: StatusStore },
    { provide: ATTACHMENTS_PORT, useExisting: AttachmentStore },
    { provide: SESSION_PORT, useExisting: SessionGuard },
    { provide: SHEET_STACK, useExisting: SheetStack },
    { provide: SKILL_PORT, useExisting: SkillMenuState },
  ],
  host: { '[attr.data-view]': 'phoneView()', '[class.beside]': 'place.beside' },
  templateUrl: './assistant.page.html',
  styleUrl: './assistant.page.scss',
})
export class AssistantPage {
  protected readonly status = inject(StatusStore);
  protected readonly models = inject(ModelSlotStore);
  protected readonly list = inject(ChatListStore);
  protected readonly skillMenu = inject(SkillMenuState);
  private readonly attachments = inject(AttachmentStore);
  private readonly keyboard = inject(KeyboardViewport);
  private readonly drafts = inject(DraftStore);
  private readonly sheets = inject(SheetStack);
  private readonly api = inject(AssistantService);
  private readonly conversations = inject(AssistantConversationsService);
  private readonly prefsApi = inject(AssistantPrefsService);
  private readonly chatApi = inject(AssistantChatService);
  /** Says when this tab is in sight, for answer-ready notices (CHAT-PHONE-10). */
  private readonly presence = new PresenceReporter((id, visible) =>
    this.chatApi.setPresence(id, visible),
  );
  private readonly session = inject(SessionService);
  private readonly portfolios = inject(PortfolioContextService);
  private readonly toasts = inject(ToastService);
  private readonly announcer = inject(ANNOUNCER);
  protected readonly connectivity = inject(ConnectivityService);
  private readonly doc = inject(DOCUMENT);
  private readonly host = inject(ElementRef<HTMLElement>);

  private readonly chatList = viewChild(ChatList);
  private readonly chatView = viewChild(ChatView);

  /** On its own page the open chat is in the address; beside a page it is not (CHAT-CONV-13). */
  protected readonly place = inject(CHAT_PLACE);
  /** The open chat, or null for a new one. */
  readonly id = this.place.chatId;
  /** A message to open at (a search hit, an Approvals link). */
  readonly focusMessageId = computed(() => {
    const m = Number(this.place.query()['m']);
    return Number.isFinite(m) && m > 0 ? m : null;
  });
  /** The search words of a message search hit, marked in the opened message (CHAT-LIST-6). */
  readonly focusQuery = computed(() => {
    const q = this.place.query()['q'];
    return typeof q === 'string' && q.trim() && this.focusMessageId() !== null
      ? q.trim().slice(0, 200)
      : null;
  });

  readonly phoneView = signal<'list' | 'chat'>('chat');
  readonly sheet = signal<PageSheet>(null);
  readonly editor = signal<{ open: boolean; skillId: string | null }>({
    open: false,
    skillId: null,
  });
  readonly starters = signal<readonly Starter[]>([]);
  readonly firstVisit = signal(false);
  readonly opened = signal<ChatSummary | null>(null);
  readonly openError = signal<unknown>(null);
  readonly summarizing = signal(false);
  readonly traceOpen = signal(false);
  readonly turns = signal<readonly TurnView[] | null>(null);
  readonly traceError = signal<unknown>(null);
  /** A skill picked before the first message; applied when the chat is stored. */
  readonly pendingSkill = signal<{ id: string; name: string } | null>(null);
  /** The title is an input for /rename (spec 5.7). */
  readonly renaming = signal(false);
  readonly mac = isMac();
  private readonly bus = inject(ChatCommandBus);
  private readonly viewPrefs = inject(ViewPrefs);
  private lastWarm = 0;

  readonly keyboardOpen = computed(() => this.keyboard.open());
  readonly draftKey = computed(() => this.id() ?? 'new');
  readonly chat = computed<ChatSummary | null>(() => {
    const id = this.id();
    if (!id) return null;
    return this.list.find(id) ?? (this.opened()?.id === id ? this.opened() : null);
  });
  /**
   * The share of the model's context this chat uses (CHAT-MEM-5): live from
   * the turn on screen, else what the last answer stored, so it survives a
   * reload.
   */
  readonly contextPct = computed<number | null>(
    () => this.chatView()?.liveContextPct() ?? this.chat()?.contextPct ?? null,
  );
  /** What the header shows for a new chat: the skill picked so far. */
  readonly headerChat = computed<ChatSummary | null>(() => {
    const c = this.chat();
    if (c || !this.pendingSkill()) return c;
    const s = this.pendingSkill()!;
    return { ...BLANK, skillId: s.id, skillName: s.name };
  });
  /** The next new chat is temporary (CHAT-PRIV-9); New chat turns it off. */
  readonly temporaryNew = signal(false);
  /** This chat, or the one about to be made, is temporary: the header says so. */
  readonly temporary = computed(() => (this.id() ? !!this.chat()?.temporary : this.temporaryNew()));
  readonly title = computed(
    () =>
      (this.chat()?.temporary ? t('Temporary chat') : this.chat()?.title) ||
      (this.id() ? t('Untitled chat') : this.temporaryNew() ? t('Temporary chat') : t('New chat')),
  );
  readonly timeZone = computed(() => this.status.prefs().timeZone);
  readonly singleKeys = computed(() => this.status.prefs().singleKeyShortcuts);
  readonly canStop = computed(() => this.session.canTrade());
  readonly goneHere = computed(() => !!this.id() && this.list.goneElsewhere() === this.id());

  /** The status check after the connection returned is under way. */
  private readonly rechecking = signal(false);
  /** A share from another app is being read from the worker's cache. */
  private readonly readingShare = signal(false);

  readonly phase = computed<'checking' | 'error' | 'off' | 'ready'>(() => {
    if (this.readingShare()) return 'checking';
    const s = this.status.status();
    // Offline the status check fails too: the cached chats still open read-only,
    // under the offline banner (CHAT-PHONE-17).
    if (!s && this.status.unreachable() && (!this.connectivity.online() || this.rechecking())) {
      return 'ready';
    }
    if (!s) return this.status.unreachable() ? 'error' : 'checking';
    return s.configured ? 'ready' : 'off';
  });

  readonly starterBlock = computed(() =>
    this.status.sendBlock()?.reason === 'model_offline' ? this.status.offlineText() : null,
  );
  readonly haltLine = computed(() => {
    const scope = haltScope(this.status.status());
    if (!scope) return null;
    return this.connectivity.online() ? copy.envHalt(scope) : copy.offlineHalt(scope);
  });
  readonly remoteHost = computed(() => this.status.status()?.remoteModel ?? null);
  /** The loaded context is under the floor (CHAT-MEM-1): the warning and its fix. */
  readonly contextFloor = computed(() => this.status.status()?.contextFloor ?? null);
  readonly visionModel = computed(() => this.status.status()?.visionModelsInstalled[0] ?? null);

  protected readonly offlineText = COPY['C-OFF-1'];
  protected readonly goneText = COPY['C-LIST-8'];
  protected readonly floorText = COPY['C-MEM-4'];
  protected readonly floorUserText = COPY['C-MEM-4-USER'];
  protected readonly memoryToggleText = COPY['C-MEM-9'];
  protected readonly tempLine = COPY['C-TEMP-LINE'];
  protected readonly remoteText = copy.remoteModel;

  constructor() {
    this.takeShare();
    this.status.start();
    void this.models.start();
    void this.list.load();
    void this.loadStarters();
    void this.loadPrefs();
    this.warm();

    // Back online after opening offline: ask at once, keeping the chats on
    // screen while the answer comes (CHAT-PHONE-17).
    effect(() => {
      if (!this.connectivity.online()) return;
      untracked(() => {
        if (this.status.status() || !this.status.unreachable()) return;
        this.rechecking.set(true);
        void this.status.checkNow().finally(() => this.rechecking.set(false));
      });
    });

    // The open chat: from the list when it is there, else fetched once.
    effect(() => {
      const id = this.id();
      this.attachments.conversationId = id;
      untracked(() => {
        this.openError.set(null);
        if (id && !this.list.find(id)) void this.fetchOpen(id);
        if (id) this.phoneView.set('chat');
      });
    });

    // Slash commands and keys the page carries out (sheets, the list, copy).
    const offBus = this.bus.listen((r) => this.onCommand(r));
    inject(DestroyRef).onDestroy(offBus);

    const onKey = (e: KeyboardEvent) => this.onKey(e);
    const onTouchStart = (e: TouchEvent) => this.onTouchStart(e);
    const onTouchEnd = (e: TouchEvent) => this.onTouchEnd(e);
    const onFocus = (e: FocusEvent) => {
      if ((e.target as HTMLElement | null)?.tagName === 'TEXTAREA') this.warm();
    };
    // Capture phase: the page's Ctrl+K and "/" win over the console palette.
    this.doc.addEventListener('keydown', onKey, true);
    this.doc.addEventListener('touchstart', onTouchStart, { passive: true });
    this.doc.addEventListener('touchend', onTouchEnd, { passive: true });
    const el = this.host.nativeElement as HTMLElement;
    el.addEventListener('focusin', onFocus);
    queueMicrotask(() => this.keyboard.attach(el));
    this.presence.attach();
    inject(DestroyRef).onDestroy(() => {
      this.presence.detach();
      this.place.dropItem();
      this.doc.removeEventListener('keydown', onKey, true);
      this.doc.removeEventListener('touchstart', onTouchStart);
      this.doc.removeEventListener('touchend', onTouchEnd);
      el.removeEventListener('focusin', onFocus);
      this.keyboard.detach();
    });
  }

  /**
   * Text, a link or files shared from another app (CHAT-PHONE-12) go into the
   * new chat's draft under any unsent text. Nothing is sent: the person reads it
   * and presses Send. The share params leave the URL so a reload adds nothing.
   */
  private takeShare(): void {
    const params = this.place.query();
    if (!hasShareParams(params)) return;
    const id = params[SHARE_ID];
    if (typeof id === 'string') void this.takeKeptShare(id);
    else this.draftShared(sharedText(params));
    void this.place.open(null, { replace: true });
  }

  private draftShared(shared: string | null): void {
    if (!shared) return;
    const d = this.drafts.load('new');
    this.drafts.saveNow('new', { ...d, text: mergeShared(d.text, shared) });
  }

  /** The share the service worker kept: its text in the draft, its files as attachments. */
  private async takeKeptShare(id: string): Promise<void> {
    // The message box reads its draft when it appears, so it waits for the share.
    this.readingShare.set(true);
    try {
      const share = await takeSharedItems(id);
      if (!share) {
        this.toasts.error(
          t('Could not take what you shared. Go back to the other app and share it again.'),
        );
        return;
      }
      this.draftShared(
        sharedText({
          [SHARE_PARAMS.title]: share.title,
          [SHARE_PARAMS.text]: share.text,
          [SHARE_PARAMS.url]: share.url,
        }),
      );
      this.attachments.addFiles('new', share.files);
      if (share.left) {
        this.toasts.info(t('Some shared files were left out. Share fewer or smaller files.'));
      }
    } finally {
      this.readingShare.set(false);
    }
  }

  protected fetchOpenAgain(): void {
    const id = this.id();
    this.openError.set(null);
    if (id) void this.fetchOpen(id);
  }

  /**
   * A starter tap fills the message box and sends (CHAT-CONV-9). The chat
   * view sends with its `send(text)` when it has one (lane request to
   * CONSOLE-CORE); until then the text goes into the box with focus.
   */
  protected sendStarter(text: string): void {
    const view = this.chatView() as unknown as { send?: (t: string) => void } | undefined;
    if (view?.send) {
      view.send(text);
      return;
    }
    const box = (this.host.nativeElement as HTMLElement).querySelector<HTMLTextAreaElement>(
      '.chat textarea',
    );
    if (!box) return;
    box.value = text;
    box.dispatchEvent(new Event('input', { bubbles: true }));
    box.focus();
  }

  private async fetchOpen(id: string): Promise<void> {
    try {
      this.opened.set(await this.conversations.get(id));
    } catch (err) {
      this.openError.set(err);
    }
  }

  private async loadStarters(): Promise<void> {
    try {
      this.starters.set((await this.api.starters()).slice(0, 4));
    } catch {
      // No starters: the empty chat still has its title and notice.
    }
  }

  private async loadPrefs(): Promise<void> {
    try {
      this.applyPrefs(await this.prefsApi.get());
    } catch {
      // Defaults stand: single keys on, no first-visit card.
    }
  }

  protected applyPrefs(p: Prefs): void {
    this.status.prefs.update((now) => ({ ...now, singleKeyShortcuts: p.singleKeyShortcuts }));
    this.firstVisit.set(!p.firstVisitDone);
  }

  /** Warm the model on open and on composer focus, at most once a minute (CHAT-PERF-6). */
  warm(now = Date.now()): void {
    if (now - this.lastWarm < WARM_EVERY_MS) return;
    this.lastWarm = now;
    // With a managed slot, warming goes through it, for the open chat's model (CHAT-MODEL-27).
    if (this.models.managed()) {
      this.models.warm(this.headerChat()?.model ?? null);
      return;
    }
    void this.api.warm().catch(() => undefined);
  }

  protected async dismissFirstVisit(): Promise<void> {
    this.firstVisit.set(false);
    try {
      await this.prefsApi.update({ firstVisitDone: true });
    } catch {
      // Shown again next visit; nothing is lost.
    }
  }

  newChat(): void {
    this.pendingSkill.set(null);
    this.temporaryNew.set(false);
    this.phoneView.set('chat');
    this.place.dropItem();
    void this.place.open(null).then(() => this.focusComposer());
  }

  protected openChat(id: string): void {
    this.phoneView.set('chat');
    void this.place.open(id);
  }

  protected openHit(hit: SearchHit): void {
    this.phoneView.set('chat');
    void this.place.open(hit.conversationId, {
      messageId: hit.messageId,
      query: hit.query || undefined,
    });
  }

  protected async onCreated(id: string): Promise<void> {
    const skill = this.pendingSkill();
    this.pendingSkill.set(null);
    await this.place.open(id, { replace: true });
    try {
      const c = await this.conversations.get(id);
      // a temporary chat never joins the list (CHAT-PRIV-9)
      if (c.temporary) this.opened.set(c);
      else this.list.upsert(c);
      this.temporaryNew.set(false);
      if (skill) await this.patchChat(id, { skillId: skill.id });
    } catch {
      void this.list.load();
    }
  }

  /** A message that waited in a new chat went out while another chat is open: you stay there. */
  protected async onStored(id: string): Promise<void> {
    // A skill picked for that new chat goes with it, not to the next new one.
    const skill = this.id() ? this.pendingSkill() : null;
    if (skill) this.pendingSkill.set(null);
    try {
      const c = await this.conversations.get(id);
      if (!c.temporary) this.list.upsert(c);
      if (skill) await this.list.patch(id, { skillId: skill.id });
    } catch {
      void this.list.load();
    }
  }

  protected onTitle(title: string): void {
    const id = this.id();
    if (id) this.list.touch(id, { title });
  }

  /** Thinking as the server confirmed it, so the header chip and the Tools sheet agree (CHAT-CONV-10). */
  protected onSettings(change: { thinking?: boolean; model?: string | null }): void {
    const id = this.id();
    if (!id) return;
    this.list.touch(id, change);
    this.opened.update((c) => (c && c.id === id ? { ...c, ...change } : c));
  }

  protected openSheet(which: ChipSheet): void {
    if (which === 'skill') {
      // From the phone's "This chat" sheet: one sheet at a time.
      this.sheet.set(null);
      this.skillMenu.openMenu(this.id(), '');
      return;
    }
    if (which === 'portfolio') void this.portfolios.load();
    this.sheet.set(which);
  }

  /** A header chip's remove button, one tap (CHAT-CONV-23). */
  protected removeChip(which: ChipRemoval): void {
    if (which === 'skill') void this.removeSkill();
    else if (which === 'portfolio') void this.setPortfolio(null);
    else this.bus.run({ id: 'think', arg: 'off' });
  }

  protected closeSheet(): void {
    this.sheet.set(null);
  }

  protected async changeTools(change: ToolsChange): Promise<void> {
    const id = this.id();
    if (!id) {
      this.toasts.info(t('Send a first message, then change the tools for this chat.'));
      return;
    }
    await this.patchChat(id, change);
  }

  /**
   * Save a change to a chat. A chat that is not a list row (a temporary one,
   * or one past the loaded page) is read again, so the header shows it.
   */
  private async patchChat(id: string, change: ChatPatch): Promise<boolean> {
    const ok = await this.list.patch(id, change);
    if (ok && !this.list.find(id)) await this.fetchOpen(id);
    return ok;
  }

  protected async setPortfolio(portfolioId: string | null): Promise<void> {
    const id = this.id();
    this.closeSheet();
    if (id) await this.patchChat(id, { portfolioId });
  }

  protected async pickSkill(s: { id: string; name: string }): Promise<void> {
    this.skillMenu.close();
    const id = this.id();
    if (!id) {
      this.pendingSkill.set(s);
      return;
    }
    if (!(await this.patchChat(id, { skillId: s.id })))
      this.toasts.error(t('Could not use that skill. Try again.'));
  }

  protected async removeSkill(): Promise<void> {
    this.skillMenu.close();
    const id = this.id();
    if (!id) {
      this.pendingSkill.set(null);
      return;
    }
    await this.patchChat(id, { skillId: null });
  }

  protected editSkill(skillId: string | null): void {
    this.skillMenu.close();
    this.editor.set({ open: true, skillId });
  }

  /**
   * /remember: save a note because you asked (CHAT-MEM-12). With no words it
   * opens the settings, where your memory is listed. A temporary chat saves
   * nothing (CHAT-PRIV-9).
   */
  protected async remember(text: string): Promise<void> {
    const note = text.trim();
    if (!note) {
      this.sheet.set('settings');
      return;
    }
    if (this.temporary()) {
      this.toasts.info(COPY['C-TEMP-MEMORY']);
      return;
    }
    try {
      await this.prefsApi.remember(note, this.id());
      this.toasts.success(COPY['C-MEM-5']);
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not save to memory'));
    }
  }

  /** Use or leave out your saved memory in this chat (CHAT-MEM-12). */
  protected async toggleMemory(): Promise<void> {
    const c = this.chat();
    if (c) await this.patchChat(c.id, { memoryOff: !c.memoryOff });
  }

  protected async summarize(): Promise<void> {
    const id = this.id();
    if (!id || this.summarizing()) return;
    this.summarizing.set(true);
    try {
      await this.conversations.summarize(id);
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not summarize the chat'));
    } finally {
      this.summarizing.set(false);
    }
  }

  protected async acceptRemote(host: string): Promise<void> {
    try {
      await this.api.acceptRemoteModel(host);
      await this.status.checkNow();
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not accept the model'));
    }
  }

  protected async undoGone(): Promise<void> {
    const id = this.id();
    if (id) await this.list.restore(id);
  }

  protected async exportChat(): Promise<void> {
    const c = this.chat();
    if (!c) return;
    try {
      const blob = await this.conversations.export(c.id, 'md');
      saveFile(this.doc, { blob, filename: `stonks-chat-${c.id}.md` });
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not export the chat'));
    }
  }

  /** How the assistant got there (CHAT-OBS-2): metadata of each turn. */
  protected async openTrace(): Promise<void> {
    const id = this.id();
    if (!id) return;
    this.closeSheet();
    this.traceOpen.set(true);
    this.turns.set(null);
    this.traceError.set(null);
    try {
      this.turns.set(await this.api.turns(id));
    } catch (err) {
      this.traceError.set(err);
    }
  }

  protected showList(): void {
    this.phoneView.set('list');
  }

  protected portfolioOptions() {
    return this.portfolios.options();
  }

  // Page keys (spec 9.7): capture phase, so they win over the palette.
  onKey(e: KeyboardEvent): void {
    const action = matchPageShortcut(e, { singleKeys: this.singleKeys(), mac: this.mac });
    if (!action) return;
    // Beside another page the keys are that page's until the focus is in the chat.
    if (this.place.beside && !this.host.nativeElement.contains(e.target as Node | null)) return;
    // Keys inside an open sheet belong to the sheet, except the sheet of keys itself.
    if (this.sheets.openCount() > 0 && action !== 'shortcut-sheet') return;
    e.preventDefault();
    e.stopPropagation();
    this.run(action);
  }

  run(action: PageShortcut): void {
    switch (action) {
      case 'new-chat':
        this.newChat();
        break;
      case 'focus-composer':
        this.focusComposer();
        break;
      case 'search':
        this.phoneView.set('list');
        queueMicrotask(() => this.chatList()?.focusSearch());
        break;
      case 'shortcut-sheet':
        this.sheet.set(this.sheet() === 'shortcuts' ? null : 'shortcuts');
        break;
      case 'copy-last':
        void this.copyLast();
        break;
      case 'next-region':
      case 'prev-region':
        this.moveRegion(action === 'next-region' ? 1 : -1);
        break;
      case 'thinking':
        this.bus.run({ id: 'think', arg: '' });
        break;
      case 'mode':
        this.bus.run({ id: 'mode', arg: '' });
        break;
      case 'verbose':
        this.viewPrefs.toggleVerbose();
        break;
      case 'plan':
        this.viewPrefs.togglePlan();
        break;
      case 'model':
        this.models.requestOpen();
        break;
    }
  }

  /** Page commands from the slash palette (spec 5.7). Composer commands are not ours. */
  onCommand(r: CommandRequest): boolean {
    switch (r.id) {
      case 'new':
        this.newChat();
        return true;
      case 'compact':
        void this.summarize();
        return true;
      case 'remember':
        void this.remember(r.arg);
        return true;
      case 'context':
        this.sheet.set('more');
        return true;
      case 'model':
        this.models.requestOpen();
        return true;
      case 'tools':
        this.openSheet('tools');
        return true;
      case 'skills':
        this.skillMenu.openMenu(this.id(), '');
        return true;
      case 'skill':
        if (r.skill) void this.pickSkill(r.skill);
        return true;
      case 'copy': {
        const n = Number.parseInt(r.arg, 10);
        void this.copyLast(Number.isFinite(n) && n > 0 ? n : 1);
        return true;
      }
      case 'export':
        void this.exportChat();
        return true;
      case 'rename':
        if (this.id()) {
          this.renaming.set(true);
          queueMicrotask(() =>
            (this.host.nativeElement as HTMLElement)
              .querySelector<HTMLInputElement>('#chat-rename')
              ?.select(),
          );
        }
        return true;
      case 'usage':
        this.sheet.set('envelope');
        return true;
      case 'help':
      case 'shortcuts':
        this.sheet.set('shortcuts');
        return true;
      case 'verbose':
        this.viewPrefs.toggleVerbose();
        return true;
      case 'plan_card':
        this.viewPrefs.togglePlan();
        return true;
      default:
        return false;
    }
  }

  protected async saveRename(value: string): Promise<void> {
    if (!this.renaming()) return;
    this.renaming.set(false);
    const id = this.id();
    const title = value.trim();
    if (id && title && title !== this.chat()?.title) await this.list.rename(id, title);
    this.focusComposer();
  }

  focusComposer(): void {
    const el = this.host.nativeElement as HTMLElement;
    el.querySelector<HTMLTextAreaElement>('.chat textarea')?.focus();
  }

  /** Copy the last answer, or the Nth from the end, as plain text and say so (CHAT-KEY-7). */
  private async copyLast(nth = 1): Promise<void> {
    const text = lastAnswerText(this.host.nativeElement as HTMLElement, nth);
    if (text === null) {
      this.announcer.announce(t('There is no answer to copy yet.'));
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      this.announcer.announce(COPY['C-A11Y-19']);
    } catch {
      this.toasts.error(t('Could not copy. Select the text and copy it instead.'));
    }
  }

  /** F6 and Shift+F6 move between the list, the header, the chat and the message box. */
  private moveRegion(step: 1 | -1): void {
    nextRegion(this.host.nativeElement as HTMLElement, this.doc.activeElement, step)?.focus();
  }

  private touchX: number | null = null;
  private onTouchStart(e: TouchEvent): void {
    const standalone =
      this.doc.defaultView?.matchMedia?.('(display-mode: standalone)').matches ?? false;
    const t = e.touches[0];
    this.touchX = standalone && t && t.clientX <= EDGE_PX ? t.clientX : null;
  }

  private onTouchEnd(e: TouchEvent): void {
    const t = e.changedTouches[0];
    if (
      this.touchX !== null &&
      t &&
      t.clientX - this.touchX > SWIPE_PX &&
      this.phoneView() === 'chat'
    ) {
      this.phoneView.set('list');
    }
    this.touchX = null;
  }
}

const BLANK: ChatSummary = {
  id: '',
  title: '',
  createdAt: '',
  updatedAt: '',
  pinned: false,
  archived: false,
  skillId: null,
  skillName: null,
  portfolioId: null,
  portfolioName: null,
  portfolioLive: false,
  running: false,
  pendingOrders: 0,
  sharedCase: false,
  thinking: false,
  askBeforeChange: false,
  toolCategories: null,
  contextPct: null,
  deletedAt: null,
};
