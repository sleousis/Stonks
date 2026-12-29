import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  computed,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { AssistantConversationsService } from '../../../api/assistant-conversations.service';
import { errorMessage } from '../../../core/http/api-error';
import { ToastService } from '../../../core/notify/toast.service';
import { ConnectivityService } from '../../../core/pwa/connectivity.service';
import { saveFile } from '../../../shared/ui/export-button';
import { Sheet } from '../../../shared/ui/sheet';
import { ChatListStore } from './chat-list-store';
import { COPY, copy, hhmm } from './copy';
import { filterByTitle, groupChats } from './list-groups';
import type { ChatSummary, SearchHit } from './models';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';
import { personZone, wordsLocale } from '../../../core/format/format';

/** One search hit's snippet in three parts, so the match is a <mark> made by code. */
export function splitHit(hit: SearchHit): [string, string, string] {
  const s = hit.snippet;
  const a = Math.max(0, Math.min(hit.matchStart, s.length));
  const b = Math.max(a, Math.min(hit.matchEnd, s.length));
  return [s.slice(0, a), s.slice(a, b), s.slice(b)];
}

/** "14:02", "Yesterday", "3 Dec": the time shown at the end of a row. */
export function rowTime(iso: string, now: number, timeZone: string): string {
  const at = Date.parse(iso);
  if (!Number.isFinite(at)) return '';
  const day = (ms: number) =>
    new Intl.DateTimeFormat('en-GB', {
      timeZone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(ms);
  if (day(at) === day(now)) return hhmm(at, timeZone);
  return new Intl.DateTimeFormat(wordsLocale(), {
    timeZone,
    day: 'numeric',
    month: 'short',
  }).format(at);
}

/**
 * The conversation list (spec 9.10, flows "Conversation list"): New chat,
 * a title filter, groups by recency, marks for a running answer and a
 * suggested order waiting, each row's More actions disclosed inline, the
 * Archived and Recently deleted sections, and message search when no title
 * matches. Titles render as text only (CHAT-MSG-12).
 */
@Component({
  selector: 'app-chat-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe, Sheet],
  template: `
    <nav class="list" aria-labelledby="chats-title">
      <div class="section-head">
        <h2 id="chats-title">
          {{ 'Chats' | t }}
          @if (store.state() !== 'loading' || store.chats().length) {
            <span
              class="count num"
              [attr.aria-label]="
                store.count() === 1 ? ('1 chat' | t) : ('{n} chats' | t: { n: store.count() })
              "
              >{{ store.count() }}</span
            >
          }
        </h2>
        <button type="button" class="btn" (click)="newChat.emit()">{{ copyNew }}</button>
      </div>

      <div class="search">
        <label class="visually-hidden" for="chat-search">{{ 'Search chats' | t }}</label>
        <input
          #searchBox
          id="chat-search"
          class="input"
          type="search"
          [placeholder]="'Search chats' | t"
          autocomplete="off"
          [value]="query()"
          (input)="onQuery($any($event.target).value)"
          (keydown.enter)="noneShown() && searchText()"
        />
      </div>

      <div class="body" [attr.aria-busy]="store.state() === 'loading'">
        @if (store.state() === 'error') {
          <div class="callout inline-error" data-tone="loss" role="alert">
            <p>{{ copyError }}</p>
            <button type="button" class="btn btn-compact" (click)="store.load()">
              {{ 'Retry' | t }}
            </button>
          </div>
        }

        @if (store.state() === 'loading' && !store.chats().length) {
          <ul class="rows skeleton" [attr.aria-label]="'Loading your chats' | t">
            @for (i of skeleton; track i) {
              <li class="row skel"><span class="bar"></span><span class="bar short"></span></li>
            }
          </ul>
        } @else if (store.state() !== 'error' && !store.chats().length && !query()) {
          <div class="empty">
            <p>{{ copyEmpty }}</p>
            <button type="button" class="btn" (click)="newChat.emit()">{{ copyNew }}</button>
          </div>
        } @else {
          @if (findingTitles()) {
            <p class="muted" role="status">{{ 'Searching chats' | t }}</p>
          } @else if (noneShown()) {
            <div class="no-match">
              <p>{{ noMatchText() }}</p>
              <button type="button" class="btn btn-compact" (click)="searchText()">
                {{ copySearchText }}
              </button>
            </div>
          }
          @if (store.searching()) {
            <p class="muted" role="status">{{ 'Searching messages' | t }}</p>
          } @else if (store.searchError(); as err) {
            <div class="callout" data-tone="loss" role="alert">
              <p>{{ errorText(err) }}</p>
              <button type="button" class="btn btn-compact" (click)="searchText()">
                {{ 'Retry' | t }}
              </button>
            </div>
          } @else if (store.hits(); as hits) {
            <section class="hits" [attr.aria-label]="'Messages that match' | t">
              @if (!hits.length) {
                <p class="muted">{{ 'No messages match "{q}".' | t: { q: query().trim() } }}</p>
              }
              <ul class="rows">
                @for (hit of hits; track hit.conversationId + '/' + hit.messageId) {
                  @let parts = split(hit);
                  <li>
                    <button type="button" class="row hit" (click)="openHit.emit(hit)">
                      <span class="title">{{ hit.title }}</span>
                      <span class="snippet"
                        >{{ parts[0] }}<mark>{{ parts[1] }}</mark
                        >{{ parts[2] }}</span
                      >
                    </button>
                  </li>
                }
              </ul>
            </section>
          }

          @for (group of groups(); track group.label) {
            <section class="group" [attr.aria-labelledby]="'grp-' + $index">
              <h3 class="group-title" [id]="'grp-' + $index">{{ group.label }}</h3>
              <ul class="rows">
                @for (c of group.chats; track c.id) {
                  <li class="item" [class.current]="c.id === currentId()">
                    @if (renaming() === c.id) {
                      <form
                        class="rename"
                        (submit)="$event.preventDefault(); saveRename(c, renameBox.value)"
                      >
                        <label class="visually-hidden" [for]="'rename-' + c.id">{{
                          'Chat name' | t
                        }}</label>
                        <input
                          #renameBox
                          class="input"
                          maxlength="80"
                          [id]="'rename-' + c.id"
                          [value]="c.title"
                          (keydown.escape)="$event.stopPropagation(); renaming.set(null)"
                        />
                        <button type="submit" class="btn btn-compact btn-primary">
                          {{ 'Save' | t }}
                        </button>
                        <button type="button" class="btn btn-compact" (click)="renaming.set(null)">
                          {{ 'Cancel' | t }}
                        </button>
                      </form>
                    } @else {
                      <div class="row">
                        <button
                          type="button"
                          class="open"
                          [attr.aria-current]="c.id === currentId() ? 'page' : null"
                          (click)="openChat.emit(c.id)"
                        >
                          <span class="title">{{ c.title || ('Untitled chat' | t) }}</span>
                          <span class="meta">
                            @if (c.running) {
                              <span class="mark running"
                                ><span class="dot" aria-hidden="true"></span>{{ copyRunning }}</span
                              >
                            }
                            @if (c.pendingOrders > 0) {
                              <span class="mark order">{{ copyOrder }}</span>
                            }
                            @if (c.skillName) {
                              <span class="skill">{{ c.skillName }}</span>
                            }
                            <span class="time num">{{ time(c) }}</span>
                          </span>
                        </button>
                        <button
                          type="button"
                          class="more"
                          [attr.aria-label]="
                            'More for {title}' | t: { title: c.title || ('Untitled chat' | t) }
                          "
                          [attr.aria-expanded]="menuFor() === c.id"
                          [attr.aria-controls]="'acts-' + c.id"
                          (click)="toggleMenu(c.id)"
                        >
                          <svg viewBox="0 0 20 20" aria-hidden="true">
                            <circle cx="5" cy="10" r="1.5" />
                            <circle cx="10" cy="10" r="1.5" />
                            <circle cx="15" cy="10" r="1.5" />
                          </svg>
                        </button>
                      </div>
                      @if (menuFor() === c.id) {
                        <div
                          class="acts"
                          [id]="'acts-' + c.id"
                          role="group"
                          [attr.aria-label]="
                            'Actions for {title}' | t: { title: c.title || ('Untitled chat' | t) }
                          "
                        >
                          <button
                            type="button"
                            class="btn btn-compact"
                            [disabled]="offline()"
                            (click)="startRename(c)"
                          >
                            {{ 'Rename' | t }}
                          </button>
                          <button
                            type="button"
                            class="btn btn-compact"
                            [disabled]="offline()"
                            (click)="pin(c)"
                          >
                            {{ c.pinned ? ('Unpin' | t) : ('Pin' | t) }}
                          </button>
                          <button
                            type="button"
                            class="btn btn-compact"
                            [disabled]="offline()"
                            (click)="archive(c)"
                          >
                            {{ c.archived ? ('Unarchive' | t) : ('Archive' | t) }}
                          </button>
                          <button type="button" class="btn btn-compact" (click)="export(c)">
                            {{ 'Export' | t }}
                          </button>
                          <button
                            type="button"
                            class="btn btn-compact btn-danger"
                            [disabled]="offline()"
                            (click)="remove(c)"
                          >
                            {{ 'Delete' | t }}
                          </button>
                          @if (offline()) {
                            <p class="acts-off">{{ copyOffline }}</p>
                          }
                        </div>
                      }
                    }
                  </li>
                }
              </ul>
            </section>
          }

          @if (store.hasMore()) {
            <button
              type="button"
              class="btn btn-ghost more-btn"
              [disabled]="store.loadingMore()"
              [attr.aria-busy]="store.loadingMore()"
              (click)="store.loadMore()"
            >
              {{ 'Show more chats' | t }}
            </button>
          }
        }

        <div class="extra">
          <a class="btn btn-ghost disclose" routerLink="/assistant/tasks">{{ 'Tasks' | t }}</a>
          <button
            type="button"
            class="btn btn-ghost disclose"
            [attr.aria-expanded]="showArchived()"
            aria-controls="archived-list"
            (click)="toggleArchived()"
          >
            {{ 'Archived' | t }}
          </button>
          @if (showArchived()) {
            <div id="archived-list">
              @if (store.archivedState() === 'loading') {
                <p class="muted" role="status">{{ 'Loading archived chats' | t }}</p>
              } @else if (store.archivedState() === 'error') {
                <p class="muted">
                  {{ 'Cannot load archived chats.' | t }}
                  <button type="button" class="link" (click)="store.loadArchived()">
                    {{ 'Retry' | t }}
                  </button>
                </p>
              } @else if (!store.archivedRows().length) {
                <p class="muted">{{ 'No archived chats.' | t }}</p>
              } @else {
                <ul class="rows">
                  @for (c of store.archivedRows(); track c.id) {
                    <li class="row plain">
                      <span class="title">{{ c.title || ('Untitled chat' | t) }}</span>
                      <button
                        type="button"
                        class="btn btn-compact"
                        (click)="store.setArchived(c.id, false)"
                      >
                        {{ 'Unarchive' | t }}
                      </button>
                    </li>
                  }
                </ul>
              }
            </div>
          }

          <button
            type="button"
            class="btn btn-ghost disclose"
            [attr.aria-expanded]="showDeleted()"
            aria-controls="deleted-list"
            (click)="toggleDeleted()"
          >
            {{ 'Recently deleted' | t }}
          </button>
          @if (showDeleted()) {
            <div id="deleted-list">
              <p class="muted">{{ copyKept }}</p>
              @if (store.deletedState() === 'loading') {
                <p class="muted" role="status">{{ 'Loading deleted chats' | t }}</p>
              } @else if (store.deletedState() === 'error') {
                <p class="muted">
                  {{ 'Cannot load deleted chats.' | t }}
                  <button type="button" class="link" (click)="store.loadDeleted()">
                    {{ 'Retry' | t }}
                  </button>
                </p>
              } @else {
                <ul class="rows">
                  @for (c of store.deleted(); track c.id) {
                    <li class="row plain">
                      <span class="title">{{ c.title || ('Untitled chat' | t) }}</span>
                      <button type="button" class="btn btn-compact" (click)="restore(c)">
                        {{ 'Restore' | t }}
                      </button>
                      <button
                        type="button"
                        class="btn btn-compact btn-danger"
                        (click)="store.purgeNow(c)"
                      >
                        {{ copyPurge }}
                      </button>
                    </li>
                  }
                </ul>
              }
            </div>
          }
        </div>
      </div>
    </nav>

    <app-sheet
      [open]="!!store.askDelete()"
      labelledBy="del-title"
      describedBy="del-msg"
      (dismiss)="store.answerDelete('cancel')"
    >
      <form class="sheet-form" (submit)="$event.preventDefault()">
        <h2 id="del-title">
          {{
            'Delete "{title}"?'
              | t: { title: store.askDelete()?.chat?.title || ('Untitled chat' | t) }
          }}
        </h2>
        <p id="del-msg" class="sheet-message">{{ copyDel1 }}</p>
        <div class="sheet-actions">
          <button type="button" class="btn" (click)="store.answerDelete('cancel')">
            {{ 'Cancel' | t }}
          </button>
          <button type="button" class="btn" (click)="store.answerDelete('keep')">
            {{ copyDelKeep }}
          </button>
          <button type="button" class="btn btn-danger" (click)="store.answerDelete('discard')">
            {{ copyDelDiscard }}
          </button>
        </div>
      </form>
    </app-sheet>
  `,
  styleUrl: './chat-list.scss',
})
export class ChatList {
  protected readonly store = inject(ChatListStore);
  private readonly api = inject(AssistantConversationsService);
  private readonly toasts = inject(ToastService);
  private readonly doc = inject(DOCUMENT);
  /** Offline the list is read-only: changes wait for the connection (CHAT-PHONE-17). */
  private readonly net = inject(ConnectivityService, { optional: true });
  protected readonly offline = computed(() => !(this.net?.online() ?? true));
  protected readonly copyOffline = COPY['C-OFF-READ'];

  readonly currentId = input<string | null>(null);
  readonly timeZone = input(personZone());
  readonly newChat = output<void>();
  readonly openChat = output<string>();
  readonly openHit = output<SearchHit>();

  protected readonly query = signal('');
  protected readonly renaming = signal<string | null>(null);
  protected readonly menuFor = signal<string | null>(null);
  protected readonly showDeleted = signal(false);
  protected readonly showArchived = signal(false);
  private readonly searchBox = viewChild<ElementRef<HTMLInputElement>>('searchBox');

  protected readonly skeleton = [0, 1, 2, 3, 4, 5];
  protected readonly copyNew = COPY['C-LIST-3-BUTTON'];
  protected readonly copyEmpty = COPY['C-LIST-3'];
  protected readonly copyError = COPY['C-LIST-5'];
  protected readonly copySearchText = COPY['C-LIST-4-BUTTON'];
  protected readonly copyKept = COPY['C-LIST-7'];
  protected readonly copyPurge = COPY['C-LIST-14'];
  protected readonly copyRunning = COPY['C-LIST-2-RUNNING'];
  protected readonly copyOrder = COPY['C-LIST-2-ORDER'];
  protected readonly copyDel1 = COPY['C-DEL-1'];
  protected readonly copyDelKeep = COPY['C-DEL-1-KEEP'];
  protected readonly copyDelDiscard = COPY['C-DEL-1-DISCARD'];

  private readonly filtered = computed(() => filterByTitle(this.store.chats(), this.query()));
  /** By recency, and while searching the archived matches last (CHAT-LIST-7). */
  protected readonly groups = computed(() => {
    const groups = groupChats(this.filtered(), Date.now(), this.timeZone());
    const archived = this.query().trim() ? this.filtered().filter((c) => c.archived) : [];
    return archived.length ? [...groups, { label: t('Archived'), chats: archived }] : groups;
  });
  protected readonly noneShown = computed(
    () => this.query().trim().length > 0 && this.filtered().length === 0,
  );
  /** Nothing matched yet, and the server is still looking at every title. */
  protected readonly findingTitles = computed(() => this.noneShown() && this.store.findingTitles());
  protected readonly noMatchText = computed(() => copy.noTitleMatch(this.query().trim()));
  protected readonly split = splitHit;

  /** Focus the search box (Ctrl+K, CHAT-KEY-5). */
  focusSearch(): void {
    this.searchBox()?.nativeElement.focus();
  }

  protected onQuery(value: string): void {
    this.query.set(value);
    this.store.clearSearch();
    this.store.findTitles(value);
  }

  protected searchText(): void {
    void this.store.searchMessages(this.query());
  }

  protected time(c: ChatSummary): string {
    return rowTime(c.updatedAt, Date.now(), this.timeZone());
  }

  protected errorText(err: unknown): string {
    return errorMessage(err);
  }

  protected toggleMenu(id: string): void {
    this.menuFor.update((open) => (open === id ? null : id));
  }

  protected startRename(c: ChatSummary): void {
    this.menuFor.set(null);
    this.renaming.set(c.id);
    queueMicrotask(() => this.doc.getElementById(`rename-${c.id}`)?.focus());
  }

  protected async saveRename(c: ChatSummary, title: string): Promise<void> {
    if (await this.store.rename(c.id, title)) this.renaming.set(null);
  }

  protected pin(c: ChatSummary): void {
    this.menuFor.set(null);
    void this.store.setPinned(c.id, !c.pinned);
  }

  protected archive(c: ChatSummary): void {
    this.menuFor.set(null);
    void this.store.setArchived(c.id, !c.archived);
  }

  protected async export(c: ChatSummary): Promise<void> {
    this.menuFor.set(null);
    try {
      const blob = await this.api.export(c.id, 'md');
      const safe = (c.title || 'chat').replace(/[^A-Za-z0-9_-]+/g, '-').slice(0, 60) || 'chat';
      saveFile(this.doc, { blob, filename: `stonks-chat-${safe}.md` });
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not export the chat'));
    }
  }

  protected async remove(c: ChatSummary): Promise<void> {
    this.menuFor.set(null);
    await this.store.remove(c);
  }

  protected async restore(c: ChatSummary): Promise<void> {
    const back = await this.store.restore(c.id);
    if (back) this.openChat.emit(back.id);
  }

  protected toggleDeleted(): void {
    this.showDeleted.update((v) => !v);
    if (this.showDeleted()) void this.store.loadDeleted();
  }

  protected toggleArchived(): void {
    this.showArchived.update((v) => !v);
    if (this.showArchived()) void this.store.loadArchived();
  }
}
