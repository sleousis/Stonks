import { Injectable } from '@angular/core';

import { fold } from '../../../core/i18n/fold';
import { msg, t } from '../../../core/i18n/translate';
import type { SkillSummary } from '../shell/models';

/**
 * The slash commands (spec 5.7), one entry each. The palette lists them under
 * Commands, with the chat's skills under Skills. A command runs where its
 * owner lives: the page (sheets, the chat list) or the composer (the session).
 */
export type CommandId =
  | 'new'
  | 'rewind'
  | 'compact'
  | 'context'
  | 'model'
  | 'think'
  | 'mode'
  | 'plan'
  | 'tools'
  | 'skills'
  | 'btw'
  | 'remember'
  | 'copy'
  | 'export'
  | 'rename'
  | 'history'
  | 'usage'
  | 'help';

export interface ChatCommand {
  id: CommandId;
  name: string;
  aliases: readonly string[];
  /** C-CMD-* description, translated when read. */
  description: string;
  /** Muted hint for what may follow the name ("research", "2"). */
  argHint?: string;
  /** Who carries it out. */
  scope: 'page' | 'composer';
}

export const COMMANDS: readonly ChatCommand[] = [
  {
    id: 'new',
    name: 'new',
    aliases: ['clear'],
    description: msg('Start a new chat'),
    scope: 'page',
  },
  {
    id: 'rewind',
    name: 'rewind',
    aliases: ['undo'],
    description: msg('Go back to an earlier message'),
    scope: 'composer',
  },
  {
    id: 'compact',
    name: 'compact',
    aliases: [],
    description: msg('Summarize this chat to free up space'),
    scope: 'page',
  },
  {
    id: 'context',
    name: 'context',
    aliases: [],
    description: msg("See what fills the model's memory"),
    scope: 'page',
  },
  { id: 'model', name: 'model', aliases: [], description: msg('Change the model'), scope: 'page' },
  {
    id: 'think',
    name: 'think',
    aliases: [],
    description: msg('Turn thinking on or off'),
    scope: 'composer',
  },
  {
    id: 'mode',
    name: 'mode',
    aliases: [],
    description: msg('Change what the assistant may do'),
    argHint: 'ask | auto | research',
    scope: 'composer',
  },
  {
    id: 'plan',
    name: 'plan',
    aliases: [],
    description: msg('Plan without changing anything'),
    argHint: msg('task'),
    scope: 'composer',
  },
  {
    id: 'tools',
    name: 'tools',
    aliases: [],
    description: msg('Choose which tool groups it can use'),
    scope: 'page',
  },
  { id: 'skills', name: 'skills', aliases: [], description: msg('Manage skills'), scope: 'page' },
  {
    id: 'btw',
    name: 'btw',
    aliases: [],
    description: msg('Ask a side question that is not saved'),
    argHint: msg('question'),
    scope: 'composer',
  },
  {
    id: 'remember',
    name: 'remember',
    aliases: [],
    description: msg('Save a note every chat reads'),
    argHint: msg('note'),
    scope: 'page',
  },
  {
    id: 'copy',
    name: 'copy',
    aliases: [],
    description: msg('Copy an answer'),
    argHint: 'N',
    scope: 'page',
  },
  {
    id: 'export',
    name: 'export',
    aliases: [],
    description: msg('Save this chat as a file'),
    scope: 'page',
  },
  {
    id: 'rename',
    name: 'rename',
    aliases: [],
    description: msg('Rename this chat'),
    scope: 'page',
  },
  {
    id: 'history',
    name: 'history',
    aliases: [],
    description: msg('Search what you asked before'),
    scope: 'composer',
  },
  {
    id: 'usage',
    name: 'usage',
    aliases: [],
    description: msg("See today's assistant use"),
    scope: 'page',
  },
  {
    id: 'help',
    name: 'help',
    aliases: ['shortcuts'],
    description: msg('Keys and commands'),
    scope: 'page',
  },
];

/** Case, accents, "-", "_" and ":" never matter when matching (spec 5.7). */
export function normalize(s: string): string {
  return fold(s).replace(/[-_:]/g, '');
}

function words(s: string): string[] {
  return fold(s)
    .split(/[-_:\s]+/)
    .filter(Boolean);
}

/**
 * How well a query matches a name: 3 exact, 2 from the start, 1 from a word
 * start ("dir" in "add-dir"), 0 not at all.
 */
export function matchScore(query: string, name: string): number {
  const q = normalize(query);
  if (!q) return 2;
  const n = normalize(name);
  if (n === q) return 3;
  if (n.startsWith(q)) return 2;
  return words(name).some((w) => w.startsWith(q)) ? 1 : 0;
}

export interface PaletteRow {
  key: string;
  group: 'commands' | 'skills';
  name: string;
  aliases: readonly string[];
  description: string;
  argHint?: string | null;
  command?: ChatCommand;
  skill?: SkillSummary;
}

/** The rows for a query, best first within each group. */
export function paletteRows(query: string, skills: readonly SkillSummary[]): PaletteRow[] {
  const score = (name: string, aliases: readonly string[]) =>
    Math.max(matchScore(query, name), ...aliases.map((a) => matchScore(query, a)));
  const cmds = COMMANDS.map((c) => ({ c, s: score(c.name, c.aliases) }))
    .filter((x) => x.s > 0)
    .sort((a, b) => b.s - a.s)
    .map(({ c }): PaletteRow => ({
      key: `c:${c.id}`,
      group: 'commands',
      name: c.name,
      aliases: c.aliases,
      description: t(c.description),
      argHint: c.argHint ? t(c.argHint) : null,
      command: c,
    }));
  const sk = skills
    .map((s) => ({ s, n: score(s.name, []) }))
    .filter((x) => x.n > 0)
    .sort((a, b) => b.n - a.n)
    .map(({ s }): PaletteRow => ({
      key: `s:${s.id}`,
      group: 'skills',
      name: s.name,
      aliases: [],
      description: s.description,
      argHint: s.argumentHint,
      skill: s,
    }));
  return [...cmds, ...sk];
}

/** A command typed whole: "/mode research" gives the command and "research". */
export function parseCommand(text: string): { name: string; arg: string } | null {
  const m = /^\/([\w:-]+)(?:\s+([\s\S]*))?$/.exec(text.trim());
  if (!m) return null;
  return { name: m[1], arg: (m[2] ?? '').trim() };
}

export function findCommand(name: string): ChatCommand | null {
  const n = normalize(name);
  return (
    COMMANDS.find((c) => normalize(c.name) === n || c.aliases.some((a) => normalize(a) === n)) ??
    null
  );
}

/** The "/word" token the caret sits in: at the start of the text or after a space. */
export function slashToken(text: string, caret: number): { start: number; query: string } | null {
  const before = text.slice(0, caret);
  const m = /(^|\s)\/([\w:-]*)$/.exec(before);
  if (!m) return null;
  return { start: before.length - m[2].length - 1, query: m[2] };
}

/** The "@word" token the caret sits in, at the start or after a space. */
export function mentionToken(text: string, caret: number): { start: number; query: string } | null {
  const before = text.slice(0, caret);
  const m = /(^|\s)@([^\s@]{0,40})$/.exec(before);
  if (!m) return null;
  return { start: before.length - m[2].length - 1, query: m[2] };
}

export interface CommandRequest {
  id: CommandId | 'skill' | 'verbose' | 'plan_card' | 'shortcuts';
  arg: string;
  skill?: SkillSummary;
}

type Listener = (r: CommandRequest) => boolean;

/**
 * Hands a picked command to its owner. The page and the composer each listen
 * for their scope; the first listener that takes it wins. Plain callbacks, so
 * a command runs in the same task as the key that picked it.
 */
@Injectable({ providedIn: 'root' })
export class ChatCommandBus {
  private readonly listeners: Listener[] = [];

  listen(fn: Listener): () => void {
    this.listeners.push(fn);
    return () => {
      const i = this.listeners.indexOf(fn);
      if (i >= 0) this.listeners.splice(i, 1);
    };
  }

  run(r: CommandRequest): boolean {
    for (const fn of [...this.listeners]) if (fn(r)) return true;
    return false;
  }
}
