// Fixtures and fakes for the page shell specs (spec 11.3). Never imported by app code.
import type { AssistantStatus, ChatSummary } from './models';
import { DEFAULT_LIMITS } from './models';

export function chat(id: string, updatedAt: string, extra: Partial<ChatSummary> = {}): ChatSummary {
  return {
    id,
    title: `Chat ${id}`,
    createdAt: updatedAt,
    updatedAt,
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
    ...extra,
  };
}


export function status(extra: Partial<AssistantStatus> = {}): AssistantStatus {
  return {
    configured: true,
    model: 'qwen3.5:9b-q4_K_M',
    reachable: true,
    capabilities: { tools: true, vision: true, thinking: true },
    visionModelsInstalled: ['qwen3.5:9b-q4_K_M'],
    envelope: {
      mode: 'can_suggest',
      frozenUntil: null,
      reason: null,
      liveSuggestions: true,
      researchWrites: ['Create a price alert', 'Add to a watchlist'],
    },
    halts: [],
    caps: { turnsPerMinute: 6, turnsLeftToday: null, resetsAt: null },
    limits: DEFAULT_LIMITS,
    remoteModel: null,
    role: 'trader',
    isAdmin: false,
    maxSteps: 8,
    retryInS: null,
    capped: null,
    ...extra,
  };
}
