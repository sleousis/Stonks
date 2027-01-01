/**
 * The shapes the page shell reads, in the camelCase the new assistant views
 * use (spec 5.3 and 6.11). The domain services in `src/app/api/assistant-*`
 * map the server's JSON into these, so a renamed field changes one mapper,
 * never a component.
 */

export type EnvelopeMode = 'research_only' | 'can_suggest' | 'frozen';

export interface StatusHalt {
  scope: string;
  reason: string | null;
  since: string | null;
}

export interface AssistantStatus {
  configured: boolean;
  model: string | null;
  reachable: boolean;
  capabilities: { tools: boolean; vision: boolean; thinking: boolean };
  visionModelsInstalled: readonly string[];
  envelope: {
    mode: EnvelopeMode;
    frozenUntil: string | null;
    reason: string | null;
    liveSuggestions: boolean;
    researchWrites: readonly string[];
  };
  halts: readonly StatusHalt[];
  limits: AttachmentLimits;
  remoteModel: string | null;
  role: 'viewer' | 'trader' | 'admin' | null;
  isAdmin: boolean;
  maxSteps: number;
  /** Seconds until the server tries the model again, when offline. */
  retryInS: number | null;
  /** A load of the model runs on the server now (it is never cut short). */
  loading?: boolean;
  /** When that load started (ISO time). */
  loadingSince?: string | null;
  /**
   * The model's loaded context is under the 32k floor (CHAT-MEM-1): the fix
   * for admins, null for everyone else. Absent when the context is fine.
   */
  contextFloor?: { fix: string | null } | null;
  /** The model's usual load time in seconds, null until known (CHAT-STREAM-6). */
  loadEstimateSeconds?: number | null;
}

export interface AttachmentLimits {
  maxFileBytes: number;
  maxFiles: number;
  maxVideoSeconds: number;
  maxFrames: number;
}

export const DEFAULT_LIMITS: AttachmentLimits = {
  maxFileBytes: 50 * 1024 * 1024,
  maxFiles: 5,
  maxVideoSeconds: 60,
  maxFrames: 8,
};

export interface ChatSummary {
  id: string;
  title: string;
  createdAt: string;
  updatedAt: string;
  pinned: boolean;
  archived: boolean;
  skillId: string | null;
  skillName: string | null;
  /** The pinned skill was deleted: turns run with no skill (CHAT-SKILL-12). */
  skillDeleted?: boolean;
  portfolioId: string | null;
  portfolioName: string | null;
  portfolioLive: boolean;
  /** The pinned portfolio was deleted or archived since (CHAT-LIST-11). */
  portfolioGone?: boolean;
  /** A turn is running in this chat now (CHAT-LIST-8). */
  running: boolean;
  /** Suggested orders still waiting in Approvals (CHAT-LIST-8, CHAT-GENUI-22). */
  pendingOrders: number;
  /** A copy shared for review exists (C-DEL-2). */
  sharedCase: boolean;
  thinking: boolean;
  /** The chat's picked model (catalog id); null: the default (CHAT-MODEL-9). */
  model?: string | null;
  askBeforeChange: boolean;
  toolCategories: readonly string[] | null;
  contextPct: number | null;
  /** This chat leaves your saved memories out (CHAT-MEM-12). */
  memoryOff?: boolean;
  deletedAt: string | null;
  /** A temporary chat (CHAT-PRIV-9): never in the list, erased soon after its last answer. */
  temporary?: boolean;
}

export interface ChatPage {
  items: readonly ChatSummary[];
  nextCursor: string | null;
}

export interface SearchHit {
  conversationId: string;
  messageId: number;
  title: string;
  snippet: string;
  matchStart: number;
  matchEnd: number;
  /** The words to mark in the opened message: the matched text, else the search (CHAT-LIST-6). */
  query?: string;
}

export interface Starter {
  id: string;
  /** The starter in English with its values filled in. */
  text: string;
  /** The English catalogue text with {named} values, for translation (CHAT-CONV-9). */
  template?: string;
  params?: Readonly<Record<string, string>>;
}

export interface ToolEntry {
  name: string;
  label: string;
  badge: 'reads' | 'changes';
  researchWrite: boolean;
}

export interface ToolCategory {
  id: string;
  label: string;
  description: string;
  enabled: boolean;
  tools: readonly ToolEntry[];
}

export interface ToolCatalog {
  categories: readonly ToolCategory[];
  researchWrites: readonly string[];
  catalogVersion: string;
}

export interface SkillSummary {
  id: string;
  name: string;
  description: string;
  builtin: boolean;
  argumentHint: string | null;
}

export interface Skill extends SkillSummary {
  body: string;
  /** null: any tool this chat may use. */
  tools: readonly string[] | null;
  version: number;
  updatedAt: string | null;
  /** Tools in the list the role can no longer run (C-SKILL-10). */
  lostTools: readonly string[];
}

/** A tool a skill names that a turn would not offer, and why (CHAT-SKILL-14). */
export interface SkillToolOut {
  tool: string;
  label: string;
  reason:
    'never' | 'order_tools_off' | 'category_off' | 'research_only' | 'not_available' | 'unknown';
  category: string | null;
}

/** The tools a skill would offer in a turn now, before it is saved (CHAT-SKILL-14). */
export interface SkillDryRun {
  offered: readonly { tool: string; label: string }[];
  notOffered: readonly SkillToolOut[];
  anyTool: boolean;
  researchOnly: boolean;
}

export interface SkillWrite {
  name: string;
  description: string;
  body: string;
  tools: readonly string[] | null;
}

export interface Prefs {
  customInstructions: string;
  customInstructionsVersion: number;
  firstVisitDone: boolean;
  singleKeyShortcuts: boolean;
  notifyOnReady: boolean;
  /** null: the admin default. 0: keep forever. */
  retentionDays: number | null;
}

export interface Attachment {
  id: string;
  kind: 'text' | 'image' | 'video';
  name: string;
  sizeBytes: number;
}

export interface AssistantMetrics {
  rows: readonly {
    model: string;
    promptVersion: string;
    turns: number;
    medianTtftS: number | null;
    /** First words with the model already loaded, against the goal (CHAT-PERF-14). */
    warm?: WarmStart;
    tokensPerS: number | null;
    thumbsDownRate: number | null;
    unverifiedShare: number | null;
  }[];
  /** Use by person over 30 days, counts only (CHAT-PRIV-10). */
  people?: readonly PersonUsage[];
}

export interface WarmStart {
  answers: number;
  p50S: number | null;
  p95S: number | null;
  /** Null while there are too few answers to say. */
  onGoal: boolean | null;
}

export interface PersonUsage {
  userId: string;
  name: string;
  toolCalls: number;
  writes: number;
  refused: number;
  injectionFlags: number;
  freezes: number;
  sharedCases: number;
}
