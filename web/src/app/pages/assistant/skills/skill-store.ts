import { Injectable, inject, signal } from '@angular/core';

import { AssistantSkillsService } from '../../../api/assistant-skills.service';
import type { SkillSummary } from '../shell/models';

export interface SkillGroups {
  builtin: readonly SkillSummary[];
  mine: readonly SkillSummary[];
}

/** Case and accent folded, so "Revisión" matches "revision". */
function fold(s: string): string {
  return s
    .normalize('NFD')
    .replace(/\p{Diacritic}/gu, '')
    .toLowerCase();
}

/**
 * Built-in first, then My skills, each filtered by what was typed after "/"
 * (CHAT-SKILL-8). The server lists only the skills the role may run, so a
 * viewer never sees one that needs order tools (CHAT-SAFE-8).
 */
export function groupSkills(list: readonly SkillSummary[], query: string): SkillGroups {
  const q = fold(query.trim());
  const hit = (s: SkillSummary) =>
    !q || fold(s.name).includes(q) || fold(s.description).includes(q);
  const sorted = [...list].filter(hit).sort((a, b) => a.name.localeCompare(b.name));
  return { builtin: sorted.filter((s) => s.builtin), mine: sorted.filter((s) => !s.builtin) };
}

/** The skill list for the menu, loaded once per page and refreshed after an edit. */
@Injectable()
export class SkillStore {
  private readonly api = inject(AssistantSkillsService);
  readonly skills = signal<readonly SkillSummary[]>([]);
  readonly state = signal<'idle' | 'loading' | 'ready' | 'error'>('idle');
  private loading: Promise<void> | null = null;

  load(force = false): Promise<void> {
    if (!force && this.state() === 'ready') return Promise.resolve();
    this.loading ??= this.fetch().finally(() => (this.loading = null));
    return this.loading;
  }

  private async fetch(): Promise<void> {
    this.state.set('loading');
    try {
      this.skills.set(await this.api.list());
      this.state.set('ready');
    } catch {
      this.state.set('error');
    }
  }

  /** After a save, delete or import, without waiting for the server again. */
  put(s: SkillSummary): void {
    this.skills.update((list) => [...list.filter((x) => x.id !== s.id), s]);
  }

  drop(id: string): void {
    this.skills.update((list) => list.filter((x) => x.id !== id));
  }
}
