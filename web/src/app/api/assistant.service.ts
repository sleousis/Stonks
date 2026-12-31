import { Injectable, InjectionToken } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import type {
  AssistantMetrics,
  AssistantStatus,
  Starter,
  ToolCatalog,
} from '../pages/assistant/shell/models';
import { DEFAULT_LIMITS } from '../pages/assistant/shell/models';
import { allItems, unwrap } from './api-call';
import {
  acceptAssistantRemoteModel,
  clearAssistantFreeze,
  getAssistantCase,
  getAssistantMetrics,
  getAssistantStatus,
  getAssistantTurnTrace,
  listAssistantCases,
  listAssistantEvalCandidates,
  listAssistantStarters,
  listAssistantTools,
  listAssistantTurns,
  promoteAssistantCase,
  setAssistantDefaultModel,
  warmAssistantModel,
} from './generated/sdk.gen';
import type {
  AssistantMetricsView,
  AssistantStatusView,
  CaseDetailView,
  CaseView,
  EvalCandidateView,
  ToolCatalogView,
} from './generated/types.gen';

/** The fetch the event streams use (tests swap it for canned streams). */
export const ASSISTANT_FETCH = new InjectionToken<typeof fetch>('ASSISTANT_FETCH', {
  providedIn: 'root',
  factory: () => (input, init) => globalThis.fetch(input, init),
});

/** The server's status view as the page shell reads it (spec 6.11). */
/** The context floor warning of a status, or null (CHAT-MEM-1). */
function contextFloor(v: AssistantStatusView): { fix: string | null } | null {
  const w = (v.warnings ?? []).find((x) => x.code === 'context_floor');
  return w ? { fix: w.adminFix ?? null } : null;
}

export function toStatus(v: AssistantStatusView): AssistantStatus {
  const env = v.envelope;
  const limits = v.limits;
  const role = v.role === 'viewer' || v.role === 'trader' || v.role === 'admin' ? v.role : null;
  return {
    configured: v.configured,
    model: v.model ?? null,
    reachable: v.reachable ?? false,
    capabilities: {
      tools: v.capabilities?.tools ?? true,
      vision: v.capabilities?.vision ?? false,
      thinking: v.capabilities?.thinking ?? false,
    },
    visionModelsInstalled: v.visionModelsInstalled ?? [],
    envelope: {
      mode: env.mode,
      frozenUntil: env.frozenUntil ?? null,
      reason: env.reason ?? null,
      liveSuggestions: env.liveSuggestions ?? false,
      researchWrites: (env.researchWrites ?? []).map((w) => w.label),
    },
    halts: (v.halts ?? []).map((h) => ({
      scope: h.scope,
      reason: h.reason ?? null,
      since: h.since ?? null,
    })),
    limits: {
      maxFileBytes: limits.maxFileBytes ?? DEFAULT_LIMITS.maxFileBytes,
      maxFiles: limits.maxFiles ?? DEFAULT_LIMITS.maxFiles,
      maxVideoSeconds: limits.maxVideoSeconds ?? DEFAULT_LIMITS.maxVideoSeconds,
      maxFrames: limits.maxFrames ?? DEFAULT_LIMITS.maxFrames,
    },
    remoteModel: v.remoteModel && !v.remoteModel.accepted ? v.remoteModel.host : null,
    role,
    isAdmin: v.isAdmin ?? role === 'admin',
    contextFloor: contextFloor(v),
    maxSteps: v.maxSteps ?? 8,
    retryInS: null,
    loading: v.loading ?? false,
    loadingSince: v.loadingSince ?? null,
    loadEstimateSeconds: v.loadEstimateSeconds ?? null,
  };
}

export function toCatalog(v: ToolCatalogView): ToolCatalog {
  const byName = new Map(v.tools.map((t) => [t.name, t]));
  return {
    catalogVersion: v.catalogVersion,
    researchWrites: v.researchWrites.map((w) => w.label),
    categories: v.categories.map((c) => ({
      id: c.name,
      label: c.name.charAt(0).toUpperCase() + c.name.slice(1).replace(/_/g, ' '),
      description: c.about,
      enabled: c.enabled,
      tools: c.tools
        .map((name) => byName.get(name))
        .filter((t) => !!t)
        .map((t) => ({
          name: t.name,
          label: t.label,
          badge: t.badge,
          researchWrite: t.researchWrite ?? false,
        })),
    })),
  };
}

function toMetrics(v: AssistantMetricsView): AssistantMetrics {
  return {
    rows: v.rows.map((r) => ({
      model: r.model,
      promptVersion: r.promptVersion,
      turns: r.turns,
      medianTtftS: r.ttftP50Ms != null ? r.ttftP50Ms / 1000 : null,
      tokensPerS: r.tokensPerSecond ?? null,
      thumbsDownRate: r.thumbsDownRate ?? null,
      unverifiedShare: r.unverifiedShare ?? null,
    })),
    people: (v.people ?? []).map((p) => ({
      userId: p.userId,
      name: p.name,
      toolCalls: p.toolCalls ?? 0,
      writes: p.writes ?? 0,
      refused: p.refused ?? 0,
      injectionFlags: p.injectionFlags ?? 0,
      freezes: p.freezes ?? 0,
      sharedCases: p.sharedCases ?? 0,
    })),
  };
}

/**
 * The assistant as a whole: its status (what the model can do, the safety
 * envelope, limits), warming the model, starters, the tool catalog, the
 * admin metrics and the legacy turn list for the trace sheet. Chats,
 * skills, attachments and preferences have their own services.
 */
@Injectable({ providedIn: 'root' })
export class AssistantService {
  /**
   * The raw status view, with `enabled` kept for the feature flags (true when
   * a model endpoint is configured).
   */
  async status(): Promise<AssistantStatusView & { enabled: boolean }> {
    const view = await unwrap(getAssistantStatus());
    return { ...view, enabled: view.configured };
  }

  /** Whether strategies can be built from words here: null without a model (REQ-LEAD-AI-1). */
  async building(): Promise<'on' | 'trying_out' | null> {
    const view = await unwrap(getAssistantStatus({ headers: SILENT_HEADERS }));
    return view.configured ? (view.building ?? 'trying_out') : null;
  }

  /** Status for the page, read quietly: the page shows its own offline line. */
  async shellStatus(): Promise<AssistantStatus> {
    return toStatus(await unwrap(getAssistantStatus({ headers: SILENT_HEADERS })));
  }

  /** Ask the server to load the model (CHAT-PERF-6). No generation; quiet. */
  async warm(): Promise<void> {
    await unwrap(warmAssistantModel({ headers: SILENT_HEADERS }));
  }

  async starters(): Promise<readonly Starter[]> {
    const list = await unwrap(listAssistantStarters({ headers: SILENT_HEADERS }));
    return list.map((s) => ({
      id: s.id,
      text: s.text,
      template: s.template || s.text,
      params: s.params ?? {},
    }));
  }

  async tools(conversationId: string | null): Promise<ToolCatalog> {
    return toCatalog(
      await unwrap(
        listAssistantTools({ query: conversationId ? { conversation_id: conversationId } : {} }),
      ),
    );
  }

  async metrics(): Promise<AssistantMetrics> {
    return toMetrics(await unwrap(getAssistantMetrics()));
  }

  /** Models with a recorded eval, the one to pick first (CHAT-OBS-8). */
  evalCandidates(): Promise<EvalCandidateView[]> {
    return unwrap(listAssistantEvalCandidates());
  }

  /** Make a model the default; the server refuses one that scores lower. */
  setDefaultModel(model: string) {
    return unwrap(setAssistantDefaultModel({ body: { model } }));
  }

  /** Answers people shared for review with a thumbs down (CHAT-OBS-6). */
  cases(): Promise<CaseView[]> {
    return unwrap(listAssistantCases());
  }

  caseDetail(id: string): Promise<CaseDetailView> {
    return unwrap(getAssistantCase({ path: { case_id: id } }));
  }

  /** Strip personal data and add the case to the checks. */
  promoteCase(id: string): Promise<CaseView> {
    return unwrap(promoteAssistantCase({ path: { case_id: id } }));
  }

  acceptRemoteModel(host: string) {
    return unwrap(acceptAssistantRemoteModel({ body: { host } }));
  }

  /** Unfreeze after a burst of writes (asks for a fresh second factor). */
  clearFreeze(reason: string) {
    return unwrap(clearAssistantFreeze({ query: { reason } }));
  }

  /** The recorded turns of a conversation, for the trace sheet. */
  turns(id: string) {
    return allItems((query) =>
      unwrap(listAssistantTurns({ path: { conversation_id: id }, query })),
    );
  }

  trace(turnId: string) {
    return unwrap(getAssistantTurnTrace({ path: { turn_id: turnId } }));
  }
}
