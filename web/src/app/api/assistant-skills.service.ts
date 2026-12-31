import { Injectable } from '@angular/core';

import { ApiError } from '../core/http/api-error';
import type { Skill, SkillDryRun, SkillSummary, SkillWrite } from '../pages/assistant/shell/models';
import { unwrap } from './api-call';
import {
  createAssistantSkill,
  deleteAssistantSkill,
  dryRunAssistantSkill,
  exportAssistantSkill,
  getAssistantSkill,
  importAssistantSkill,
  listAssistantSkills,
  updateAssistantSkill,
} from './generated/sdk/assistant.gen';
import type { SkillView } from './generated/types.gen';

const AS_TEXT = { responseType: 'text' } as object;

export function toSkill(v: SkillView): Skill {
  return {
    id: v.id,
    name: v.name,
    description: v.description,
    builtin: v.source === 'builtin' || v.readOnly,
    argumentHint: v.argumentHint ?? null,
    body: v.body ?? '',
    tools: v.allowedTools ?? null,
    version: v.version,
    updatedAt: v.updatedAt ?? null,
    lostTools: [],
  };
}

/** A save from an older version: nothing was overwritten (CHAT-SKILL-13). */
export class SkillConflict extends Error {
  constructor(readonly current: Skill) {
    super('skill_conflict');
    this.name = 'SkillConflict';
  }
}

function conflictOf(err: unknown): never {
  if (err instanceof ApiError && err.status === 409) {
    const current = err.problem['current'];
    if (current && typeof current === 'object')
      throw new SkillConflict(toSkill(current as SkillView));
  }
  throw err;
}

/**
 * Skills (Agent Skills shape, spec D9): the built-ins, read only, and your
 * own, versioned. Only the server decides which a role may see (CHAT-SAFE-8).
 */
@Injectable({ providedIn: 'root' })
export class AssistantSkillsService {
  async list(): Promise<readonly SkillSummary[]> {
    const list = await unwrap(listAssistantSkills());
    return list
      .filter((s) => !s.deleted)
      .map((s) => {
        const k = toSkill(s);
        return {
          id: k.id,
          name: k.name,
          description: k.description,
          builtin: k.builtin,
          argumentHint: k.argumentHint,
        };
      });
  }

  async get(id: string): Promise<Skill> {
    return toSkill(await unwrap(getAssistantSkill({ path: { skill_id: id } })));
  }

  async create(write: SkillWrite): Promise<Skill> {
    return toSkill(
      await unwrap(
        createAssistantSkill({
          body: {
            name: write.name,
            description: write.description,
            body: write.body,
            allowedTools: write.tools ? [...write.tools] : null,
          },
        }),
      ),
    );
  }

  /** Save a new version from `baseVersion`; a newer one on the server throws SkillConflict. */
  async update(id: string, write: SkillWrite, baseVersion: number): Promise<Skill> {
    try {
      return toSkill(
        await unwrap(
          updateAssistantSkill({
            path: { skill_id: id },
            body: {
              name: write.name,
              description: write.description,
              body: write.body,
              allowedTools: write.tools ? [...write.tools] : null,
              baseVersion,
            },
          }),
        ),
      );
    } catch (err) {
      conflictOf(err);
    }
  }

  async delete(id: string): Promise<void> {
    await unwrap(deleteAssistantSkill({ path: { skill_id: id } }));
  }

  /** Import a SKILL.md; a 422 carries the reason in its message (C-SKILL-14). */
  async import(text: string): Promise<Skill> {
    return toSkill(await unwrap(importAssistantSkill({ body: { text } })));
  }

  /** The tools a skill would offer in a turn now; nothing is saved (CHAT-SKILL-14). */
  async dryRun(
    tools: readonly string[] | null,
    conversationId: string | null,
  ): Promise<SkillDryRun> {
    const v = await unwrap(
      dryRunAssistantSkill({
        body: { allowedTools: tools ? [...tools] : null, conversationId },
      }),
    );
    return {
      offered: v.offered.map((x) => ({ tool: x.tool, label: x.label })),
      notOffered: (v.notOffered ?? []).map((x) => ({
        tool: x.tool,
        label: x.label,
        reason: x.reason,
        category: x.category ?? null,
      })),
      anyTool: v.anyTool,
      researchOnly: v.researchOnly,
    };
  }

  async export(id: string): Promise<string> {
    const data = await unwrap(exportAssistantSkill({ path: { skill_id: id }, ...AS_TEXT }));
    return typeof data === 'string' ? data : String(data ?? '');
  }
}
