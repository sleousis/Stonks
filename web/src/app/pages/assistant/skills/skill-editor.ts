import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';

import { AssistantSkillsService, SkillConflict } from '../../../api/assistant-skills.service';
import { AssistantService } from '../../../api/assistant.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { errorMessage } from '../../../core/http/api-error';
import { ToastService } from '../../../core/notify/toast.service';
import { downloadText } from '../../../shared/ui/copy-button';
import { COPY, copy } from '../shell/copy';
import type { Skill, SkillDryRun, SkillToolOut, SkillWrite, ToolCatalog } from '../shell/models';
import { PanelSheet } from '../shell/panel-sheet';
import { SkillStore } from './skill-store';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';
import { jsonCodec, readStored, removeStored, writeStored } from '../../../core/storage/stored';

export const SKILL_BODY_MAX = 20_000;
export const SKILL_NAME = /^[a-z0-9-]{1,64}$/;
export const DRAFT_PREFIX = 'stonks.assistant.skill-draft.';

export interface SkillErrors {
  name: string | null;
  description: string | null;
  body: string | null;
}

/** Field checks, shown on blur and again on Save (C-SKILL-4, C-SKILL-5, C-SKILL-7). */
export function validateSkill(w: SkillWrite): SkillErrors {
  return {
    name: SKILL_NAME.test(w.name.trim()) ? null : COPY['C-SKILL-4'],
    description: w.description.trim() ? null : COPY['C-SKILL-5'],
    body:
      w.body.length > SKILL_BODY_MAX
        ? t('Too long: {size}.', { size: copy.skillSize(w.body.length) })
        : null,
  };
}

const EMPTY: SkillWrite = { name: '', description: '', body: '', tools: null };

/** An unsaved skill kept while the sheet has changes. Only one with a name counts. */
const SKILL_DRAFT = jsonCodec<SkillWrite>((v) =>
  typeof (v as SkillWrite | null)?.name === 'string' ? (v as SkillWrite) : undefined,
);

function same(a: SkillWrite, b: SkillWrite): boolean {
  return (
    a.name === b.name &&
    a.description === b.description &&
    a.body === b.body &&
    JSON.stringify(a.tools) === JSON.stringify(b.tools)
  );
}

/**
 * The skill editor (CHAT-SKILL-1, CHAT-SKILL-5, CHAT-SKILL-10, CHAT-SKILL-13):
 * name, description, instructions with a live size, and tools (any tool the
 * chat may use, or a checklist). Fields check on blur. Save makes a new
 * version; a newer version from another tab comes back as a conflict with
 * Load version and Save as a copy. Check tools shows what the skill would
 * offer in this chat before it is saved (CHAT-SKILL-14). Built-in skills are read only with Copy
 * to my skills. Import and Export SKILL.md. Unsaved changes ask before they
 * go, and a local draft per skill comes back when the editor reopens.
 */
@Component({
  selector: 'app-skill-editor',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PanelSheet],
  template: `
    <app-panel-sheet [open]="open()" [title]="heading()" (dismiss)="close()">
      @if (state() === 'loading') {
        <p class="muted" role="status">{{ 'Loading the skill' | t }}</p>
      } @else if (state() === 'error') {
        <div class="callout" data-tone="loss" role="alert">
          <p>{{ loadError() }}</p>
          <button type="button" class="btn btn-compact" (click)="load()">
            {{ 'Retry' | t }}
          </button>
        </div>
      } @else {
        @if (readOnly()) {
          <div class="callout">
            <p>{{ builtinNote }}</p>
            <button type="button" class="btn btn-compact" (click)="copyToMine()">
              {{ copyLabel }}
            </button>
          </div>
        }
        @if (conflict(); as c) {
          <div class="callout" data-tone="warn" role="alert">
            <p>{{ conflictText(c.version) }}</p>
            <div class="row-acts">
              <button type="button" class="btn btn-compact" (click)="loadConflict()">
                {{ 'Load version' | t }}
              </button>
              <button type="button" class="btn btn-compact" (click)="saveAsCopy()">
                {{ 'Save as a copy' | t }}
              </button>
            </div>
          </div>
        }
        @if (restored()) {
          <p class="note" role="status">
            {{ 'Your unsaved changes are back.' | t }}
            <button type="button" class="link" (click)="discardDraft()">
              {{ 'Discard them' | t }}
            </button>
          </p>
        }
        <form class="form" novalidate (submit)="$event.preventDefault(); save()">
          <div class="field">
            <label for="skill-name">{{ 'Name' | t }}</label>
            <input
              id="skill-name"
              class="input"
              autocomplete="off"
              maxlength="64"
              [readOnly]="readOnly()"
              [value]="form().name"
              [attr.aria-invalid]="!!shown().name"
              [attr.aria-describedby]="shown().name ? 'skill-name-err' : 'skill-name-hint'"
              (input)="set('name', $any($event.target).value)"
              (blur)="touch('name')"
            />
            @if (shown().name; as e) {
              <span id="skill-name-err" class="field-error">{{ e }}</span>
            } @else {
              <span id="skill-name-hint" class="hint">{{
                'Lowercase letters, digits and hyphens. You type it after /.' | t
              }}</span>
            }
          </div>
          <div class="field">
            <label for="skill-desc">{{ 'Description' | t }}</label>
            <input
              id="skill-desc"
              class="input"
              autocomplete="off"
              [readOnly]="readOnly()"
              [value]="form().description"
              [attr.aria-invalid]="!!shown().description"
              [attr.aria-describedby]="shown().description ? 'skill-desc-err' : null"
              (input)="set('description', $any($event.target).value)"
              (blur)="touch('description')"
            />
            @if (shown().description; as e) {
              <span id="skill-desc-err" class="field-error">{{ e }}</span>
            }
          </div>
          <div class="field">
            <label for="skill-body">{{ 'Instructions' | t }}</label>
            <textarea
              id="skill-body"
              class="input"
              rows="10"
              [readOnly]="readOnly()"
              [value]="form().body"
              [attr.aria-invalid]="!!errors().body"
              aria-describedby="skill-size"
              (input)="set('body', $any($event.target).value)"
            ></textarea>
            <span id="skill-size" class="hint num" [class.over]="!!errors().body">{{
              size()
            }}</span>
          </div>
          <fieldset class="tools">
            <legend>{{ 'Tools' | t }}</legend>
            <label class="check">
              <input
                type="radio"
                name="skill-tools"
                [checked]="form().tools === null"
                [disabled]="readOnly()"
                (change)="setTools(null)"
              />
              <span>{{ anyLabel }}</span>
            </label>
            <label class="check">
              <input
                type="radio"
                name="skill-tools"
                [checked]="form().tools !== null"
                [disabled]="readOnly()"
                (change)="setTools([])"
              />
              <span>{{ onlyLabel }}</span>
            </label>
            @if (form().tools !== null) {
              @if (catalog(); as cat) {
                @for (c of cat.categories; track c.id) {
                  <div class="cat">
                    <span class="cat-name">{{ c.label }}</span>
                    @for (t of c.tools; track t.name) {
                      <label class="check tool">
                        <input
                          type="checkbox"
                          [checked]="hasTool(t.name)"
                          [disabled]="readOnly()"
                          (change)="toggleTool(t.name)"
                        />
                        <span>{{ t.label }}</span>
                        <span class="badge">{{
                          t.badge === 'changes' ? ('Changes' | t) : ('Reads' | t)
                        }}</span>
                      </label>
                    }
                  </div>
                }
              } @else {
                <p class="muted" role="status">{{ 'Loading tools' | t }}</p>
              }
              @for (t of lostTools(); track t) {
                <p class="field-error">{{ t }}: {{ lostNote }}</p>
              }
            }
            <div class="dry">
              <button
                type="button"
                class="btn btn-compact"
                [disabled]="checking()"
                [attr.aria-busy]="checking()"
                aria-controls="skill-dry"
                (click)="dryRun()"
              >
                {{ 'Check tools' | t }}
              </button>
              <div id="skill-dry" aria-live="polite">
                @if (dry(); as d) {
                  <p class="note">{{ dryHeadline(d) }}</p>
                  @if (d.offered.length && !d.anyTool) {
                    <ul class="dry-list">
                      @for (x of d.offered; track x.tool) {
                        <li>{{ x.label }}</li>
                      }
                    </ul>
                  }
                  @if (d.notOffered.length) {
                    <p class="note">{{ 'Left out in this chat:' | t }}</p>
                    <ul class="dry-list out">
                      @for (x of d.notOffered; track x.tool) {
                        <li>{{ x.label }}: {{ whyOut(x) }}</li>
                      }
                    </ul>
                  }
                } @else if (dryError()) {
                  <p class="field-error">{{ dryError() }}</p>
                }
              </div>
            </div>
          </fieldset>
          @if (!readOnly()) {
            <div class="sheet-actions">
              @if (skillId()) {
                <button type="button" class="btn btn-danger" (click)="remove()">
                  {{ 'Delete' | t }}
                </button>
                <button type="button" class="btn" (click)="exportMd()">{{ 'Export' | t }}</button>
              } @else {
                <label class="btn file-btn">
                  {{ 'Import SKILL.md' | t }}
                  <input
                    type="file"
                    accept=".md,text/markdown,text/plain"
                    class="visually-hidden"
                    (change)="importFile($event)"
                  />
                </label>
              }
              <button
                type="submit"
                class="btn btn-primary"
                [disabled]="busy()"
                [attr.aria-busy]="busy()"
              >
                {{ 'Save' | t }}
              </button>
            </div>
          } @else {
            <div class="sheet-actions">
              <button type="button" class="btn" (click)="exportMd()">{{ 'Export' | t }}</button>
            </div>
          }
        </form>
      }
    </app-panel-sheet>
  `,
  styles: `
    .form {
      display: grid;
      gap: var(--space-4);
    }
    .field {
      display: grid;
      gap: var(--space-1);
    }
    textarea {
      resize: vertical;
      font-family: var(--font-mono);
      font-size: var(--mono-scale);
    }
    .hint,
    .muted,
    .note {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .hint.over {
      color: var(--down);
    }
    .tools {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding: 0;
      border: 0;
    }
    legend {
      margin-bottom: var(--space-1);
      font-weight: var(--weight-medium);
    }
    .cat {
      display: grid;
      padding: var(--space-2) 0 var(--space-2) var(--space-4);
      border-bottom: 1px solid var(--rule);
    }
    .cat-name {
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
    }
    .badge {
      padding: 0 6px;
      border-radius: var(--r-tag);
      background: var(--sunk);
      color: var(--ink-2);
      font-size: var(--text-2xs);
    }
    .dry {
      display: grid;
      gap: var(--space-2);
      justify-items: start;
      padding-top: var(--space-2);
    }
    .dry-list {
      margin: 0;
      padding-left: var(--space-4);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .row-acts {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .callout {
      margin-bottom: var(--space-3);
    }
    .file-btn {
      cursor: pointer;
    }
    .link {
      padding: 0;
      border: 0;
      background: none;
      color: var(--accent);
      font: inherit;
      text-decoration: underline;
      cursor: pointer;
    }
    @media (pointer: coarse) {
      .check {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class SkillEditor {
  private readonly api = inject(AssistantSkillsService);
  private readonly assistant = inject(AssistantService);
  private readonly store = inject(SkillStore);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly doc = inject(DOCUMENT);

  readonly open = input(false);
  /** null: a new skill. */
  readonly skillId = input<string | null>(null);
  readonly conversationId = input<string | null>(null);
  readonly saved = output<Skill>();
  readonly deleted = output<string>();
  readonly dismiss = output<void>();

  protected readonly builtinNote = COPY['C-SKILL-11'];
  protected readonly copyLabel = COPY['C-SKILL-11-BUTTON'];
  protected readonly anyLabel = COPY['C-SKILL-3-ANY'];
  protected readonly onlyLabel = COPY['C-SKILL-3-ONLY'];
  protected readonly lostNote = COPY['C-SKILL-10'];

  readonly state = signal<'loading' | 'ready' | 'error'>('ready');
  protected readonly loadError = signal('');
  readonly skill = signal<Skill | null>(null);
  readonly form = signal<SkillWrite>(EMPTY);
  private readonly base = signal<SkillWrite>(EMPTY);
  private readonly touched = signal<{ name: boolean; description: boolean }>({
    name: false,
    description: false,
  });
  readonly conflict = signal<Skill | null>(null);
  readonly restored = signal(false);
  readonly busy = signal(false);
  protected readonly catalog = signal<ToolCatalog | null>(null);
  /** The last dry run, cleared when the tools change (CHAT-SKILL-14). */
  readonly dry = signal<SkillDryRun | null>(null);
  protected readonly dryError = signal('');
  readonly checking = signal(false);
  protected readonly dryHeadline = copy.skillDryRun;
  protected readonly whyOut = (x: SkillToolOut): string => copy.skillToolOut(x.reason, x.category);

  readonly readOnly = computed(() => !!this.skill()?.builtin);
  readonly dirty = computed(() => !this.readOnly() && !same(this.form(), this.base()));
  readonly errors = computed(() => validateSkill(this.form()));
  protected readonly shown = computed(() => {
    const e = this.errors();
    const t = this.touched();
    return { name: t.name ? e.name : null, description: t.description ? e.description : null };
  });
  protected readonly size = computed(() => copy.skillSize(this.form().body.length));
  protected readonly heading = computed(() => {
    const s = this.skill();
    return s ? s.name : t('New skill');
  });
  protected readonly lostTools = computed(() => this.skill()?.lostTools ?? []);
  protected readonly conflictText = copy.skillConflict;

  constructor() {
    effect(() => {
      if (!this.open()) return;
      this.skillId();
      untracked(() => void this.load());
    });
    // Keep a local draft while there are unsaved changes (R1 C4).
    effect(() => {
      const f = this.form();
      if (!this.open() || this.state() !== 'ready') return;
      const key = this.draftKey();
      untracked(() => {
        // Storage full or blocked: the draft only lives in the sheet.
        writeStored(key, this.dirty() ? f : null, SKILL_DRAFT);
      });
    });
  }

  private draftKey(): string {
    return DRAFT_PREFIX + (this.skillId() ?? 'new');
  }

  async load(): Promise<void> {
    this.conflict.set(null);
    this.dry.set(null);
    this.restored.set(false);
    this.touched.set({ name: false, description: false });
    const id = this.skillId();
    if (!id) {
      this.skill.set(null);
      this.base.set(EMPTY);
      this.form.set(EMPTY);
      this.state.set('ready');
    } else {
      this.state.set('loading');
      try {
        const s = await this.api.get(id);
        this.skill.set(s);
        const w = { name: s.name, description: s.description, body: s.body, tools: s.tools };
        this.base.set(w);
        this.form.set(w);
        this.state.set('ready');
      } catch (err) {
        this.loadError.set(errorMessage(err));
        this.state.set('error');
        return;
      }
    }
    this.restoreDraft();
    void this.loadCatalog();
  }

  private restoreDraft(): void {
    if (this.readOnly()) return;
    // A broken draft is ignored.
    const d = readStored(this.draftKey(), SKILL_DRAFT, null);
    if (d && !same(d, this.base())) {
      this.form.set({
        name: d.name,
        description: d.description ?? '',
        body: d.body ?? '',
        tools: d.tools ?? null,
      });
      this.restored.set(true);
    }
  }

  protected discardDraft(): void {
    this.form.set(this.base());
    this.restored.set(false);
  }

  private async loadCatalog(): Promise<void> {
    if (this.catalog()) return;
    try {
      this.catalog.set(await this.assistant.tools(this.conversationId()));
    } catch {
      // The checklist says Loading tools; Any tool still works.
    }
  }

  protected set(field: 'name' | 'description' | 'body', value: string): void {
    this.form.update((f) => ({ ...f, [field]: value }));
  }

  protected touch(field: 'name' | 'description'): void {
    this.touched.update((t) => ({ ...t, [field]: true }));
  }

  protected setTools(tools: readonly string[] | null): void {
    this.form.update((f) => ({ ...f, tools }));
    this.dry.set(null);
  }

  /** What the skill would offer in a turn now, before it is saved. Nothing runs. */
  async dryRun(): Promise<void> {
    if (this.checking()) return;
    this.checking.set(true);
    this.dryError.set('');
    try {
      this.dry.set(await this.api.dryRun(this.form().tools, this.conversationId()));
    } catch (err) {
      this.dry.set(null);
      this.dryError.set(errorMessage(err));
    } finally {
      this.checking.set(false);
    }
  }

  protected hasTool(name: string): boolean {
    return this.form().tools?.includes(name) ?? false;
  }

  protected toggleTool(name: string): void {
    const now = this.form().tools ?? [];
    this.setTools(now.includes(name) ? now.filter((t) => t !== name) : [...now, name]);
  }

  async save(): Promise<void> {
    this.touched.set({ name: true, description: true });
    const e = this.errors();
    if (e.name || e.description || e.body || this.busy()) {
      const first = e.name ? 'skill-name' : e.description ? 'skill-desc' : 'skill-body';
      this.doc.getElementById(first)?.focus();
      return;
    }
    this.busy.set(true);
    try {
      const id = this.skillId();
      const s = id
        ? await this.api.update(id, this.form(), this.skill()?.version ?? 0)
        : await this.api.create(this.form());
      this.done(s);
    } catch (err) {
      if (err instanceof SkillConflict) this.conflict.set(err.current);
      else this.toasts.error(errorMessage(err), t('Could not save the skill'));
    } finally {
      this.busy.set(false);
    }
  }

  private done(s: Skill): void {
    const w = { name: s.name, description: s.description, body: s.body, tools: s.tools };
    this.skill.set(s);
    this.base.set(w);
    this.form.set(w);
    this.conflict.set(null);
    this.restored.set(false);
    removeStored(this.draftKey());
    this.store.put({
      id: s.id,
      name: s.name,
      description: s.description,
      builtin: s.builtin,
      argumentHint: s.argumentHint,
    });
    this.toasts.success(copy.skillSaved(s.name, s.version));
    this.saved.emit(s);
  }

  /** C-SKILL-8: take the other tab's version; your text is lost only after this click. */
  protected loadConflict(): void {
    const c = this.conflict();
    if (!c) return;
    const w = { name: c.name, description: c.description, body: c.body, tools: c.tools };
    this.skill.set(c);
    this.base.set(w);
    this.form.set(w);
    this.conflict.set(null);
  }

  /** C-SKILL-8: keep both: your text becomes a new skill. */
  async saveAsCopy(): Promise<void> {
    const f = this.form();
    const name = `${f.name}-copy`.slice(0, 64);
    this.busy.set(true);
    try {
      const s = await this.api.create({ ...f, name });
      this.done(s);
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not save the copy'));
    } finally {
      this.busy.set(false);
    }
  }

  async copyToMine(): Promise<void> {
    const f = this.form();
    this.busy.set(true);
    try {
      const s = await this.api.create({ ...f, name: `my-${f.name}`.slice(0, 64) });
      this.done(s);
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not copy the skill'));
    } finally {
      this.busy.set(false);
    }
  }

  async remove(): Promise<void> {
    const s = this.skill();
    if (!s) return;
    const ok = await this.confirm.confirm({
      title: t('Delete {name}?', { name: s.name }),
      message: copy.skillDelete(s.name),
      confirmLabel: t('Delete skill'),
      tone: 'danger',
    });
    if (!ok) return;
    try {
      await this.api.delete(s.id);
      this.store.drop(s.id);
      this.base.set(this.form());
      this.deleted.emit(s.id);
      this.dismiss.emit();
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not delete the skill'));
    }
  }

  async exportMd(): Promise<void> {
    const s = this.skill();
    if (!s) return;
    try {
      downloadText(`${s.name}.SKILL.md`, await this.api.export(s.id));
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not export the skill'));
    }
  }

  async importFile(e: Event): Promise<void> {
    const input = e.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;
    try {
      const s = await this.api.import(await file.text());
      this.done(s);
    } catch (err) {
      this.toasts.error(copy.skillImport(errorMessage(err).replace(/\.$/, '')));
    }
  }

  /** Close, asking first when there are unsaved changes (C-SKILL-13). */
  async close(): Promise<boolean> {
    if (this.dirty()) {
      const ok = await this.confirm.confirm({
        title: copy.skillDiscard(this.form().name || t('this skill')),
        message: t('Your changes to this skill will be lost.'),
        confirmLabel: t('Discard changes'),
        cancelLabel: t('Keep editing'),
        tone: 'danger',
      });
      if (!ok) return false;
      removeStored(this.draftKey());
      this.form.set(this.base());
    }
    this.dismiss.emit();
    return true;
  }
}
