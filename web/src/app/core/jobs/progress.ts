/**
 * The nested progress of a background job (docs/design/live-progress.md,
 * section 2.1), and the reads the console makes on it.
 *
 * The shapes mirror the API's `JobProgress`, `ProgressNode` and
 * `ProgressStep`. They are declared here so the console reads them the same
 * way whether or not the server sends them: an old server or an old job has
 * no tree, and every read below falls back to the plain fraction and message.
 */

export type StepStatus = 'pending' | 'running' | 'done' | 'failed' | 'cancelled' | 'skipped';

/** One step of the tree. Times are ISO strings. */
export interface ProgressNode {
  key: string;
  label: string;
  status: StepStatus;
  done: number;
  total?: number | null;
  unit?: string | null;
  weight?: number;
  fraction?: number;
  started_at?: string | null;
  finished_at?: string | null;
  updated_at?: string | null;
  eta_seconds?: number | null;
  detail?: string | null;
  hidden_done?: number;
  children?: ProgressNode[];
}

/** One level of the active path: the task, step and sub-step lines. */
export interface ProgressStep {
  key: string;
  label: string;
  done: number;
  total?: number | null;
  unit?: string | null;
  detail?: string | null;
}

/** The stored progress document of a job. */
export interface JobProgressDoc {
  root: ProgressNode;
  fraction: number;
  eta_seconds?: number | null;
  eta_basis?: 'step' | 'rough' | null;
  active_path?: ProgressStep[];
  updated_at?: string | null;
  alive_at?: string | null;
  version?: number;
}

/** The progress fields a `Job` or `JobEvent` may carry (all optional on an old server). */
export interface ProgressFields {
  progress_tree?: JobProgressDoc | null;
  steps?: ProgressStep[] | null;
  eta_seconds?: number | null;
  eta_basis?: 'step' | 'rough' | null;
  updated_at?: string | null;
  alive_at?: string | null;
  server_time?: string | null;
  cancellable?: boolean | null;
  cancel_requested?: boolean | null;
  /** Set by the server when the job's progress stopped for the stall limit (ISO). */
  stalled_since?: string | null;
  /** The step a stalled job is in, in words. */
  stalled_step?: string | null;
  /** The queue lane a queued job waits on, when the server names it. */
  lane?: string | null;
}

/** A heartbeat with nothing moved: the SSE `beat` event. */
export interface JobBeat {
  job_id?: string;
  alive_at?: string | null;
  server_time?: string | null;
  stalled_since?: string | null;
  stalled_step?: string | null;
}

/** Reads the progress fields off a `Job` or `JobEvent`, typed or not. */
export function progressFields(value: unknown): ProgressFields {
  return (value ?? {}) as ProgressFields;
}

/** Milliseconds since the epoch, or null for a missing or bad time. */
export function ms(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? null : t;
}

/** The nodes of the active path, found by key from the root's children down. */
export function pathNodes(
  root: ProgressNode | null | undefined,
  path: readonly ProgressStep[],
): (ProgressNode | null)[] {
  const out: (ProgressNode | null)[] = [];
  let level: ProgressNode[] = root?.children ?? [];
  for (const step of path) {
    const node = level.find((n) => n.key === step.key) ?? null;
    out.push(node);
    level = node?.children ?? [];
  }
  return out;
}

/**
 * The active path: the server's, else the chain of running nodes from the
 * root's first running child down to the deepest running leaf.
 */
export function activePath(doc: JobProgressDoc | null | undefined): ProgressStep[] {
  if (!doc) return [];
  if (doc.active_path?.length) return doc.active_path;
  const path: ProgressStep[] = [];
  let node = doc.root?.children?.find((c) => c.status === 'running');
  while (node) {
    path.push({
      key: node.key,
      label: node.label,
      done: node.done,
      total: node.total ?? null,
      unit: node.unit ?? null,
      detail: node.detail ?? null,
    });
    node = node.children?.find((c) => c.status === 'running');
  }
  return path;
}

/** The first failed node, depth first: the step a failed job stopped in. */
export function failedNode(root: ProgressNode | null | undefined): ProgressNode | null {
  if (!root) return null;
  for (const child of root.children ?? []) {
    const deeper = failedNode(child);
    if (deeper) return deeper;
    if (child.status === 'failed') return child;
  }
  return null;
}

/** Seconds a node ran, from its start to its finish (or `now`). */
export function nodeSeconds(node: ProgressNode, nowMs: number): number | null {
  const start = ms(node.started_at);
  if (start === null) return null;
  const end = ms(node.finished_at) ?? nowMs;
  return Math.max(0, (end - start) / 1000);
}

/** Seconds per finished unit of a counted node, once one unit is done. */
export function secondsPerUnit(node: ProgressNode | null, nowMs: number): number | null {
  if (!node || !node.done) return null;
  const s = nodeSeconds(node, ms(node.updated_at) ?? nowMs);
  return s === null ? null : s / node.done;
}

export const STALL_FLOOR_S = 120;
export const GONE_AFTER_S = 60;

/**
 * Seconds since anything moved, when that is long enough to say so: more
 * than the larger of 2 min and 3 times the active leaf's pace per unit.
 * Null while things move, or when nothing says when it last moved.
 */
export function stalledFor(
  doc: JobProgressDoc | null | undefined,
  leaf: ProgressNode | null,
  nowMs: number,
): number | null {
  const updated = ms(doc?.updated_at);
  if (updated === null) return null;
  const quiet = (nowMs - updated) / 1000;
  const pace = secondsPerUnit(leaf, nowMs) ?? 0;
  return quiet > Math.max(STALL_FLOOR_S, 3 * pace) ? quiet : null;
}

/** Seconds since the last heartbeat, when it is older than 60 s; else null. */
export function silentFor(aliveAt: string | null | undefined, nowMs: number): number | null {
  const alive = ms(aliveAt);
  if (alive === null) return null;
  const quiet = (nowMs - alive) / 1000;
  return quiet > GONE_AFTER_S ? quiet : null;
}

/**
 * Where the hatched segment of an indeterminate top-level step sits on the
 * overall bar, as fractions: it starts at the bar's end and spans that
 * step's share of the work. Null when the running step can count.
 */
export function indeterminateSegment(
  doc: JobProgressDoc | null | undefined,
  shown: number,
): { start: number; width: number } | null {
  const children = doc?.root?.children ?? [];
  const running = children.find((c) => c.status === 'running');
  if (!running || running.total != null || running.children?.length) return null;
  const sum = children.reduce((s, c) => s + (c.weight ?? 1), 0);
  if (sum <= 0) return null;
  const width = Math.min((running.weight ?? 1) / sum, 1 - shown);
  return width > 0 ? { start: shown, width } : null;
}
