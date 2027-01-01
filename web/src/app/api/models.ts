// Contract types for components and pages. Import models from here, never
// from ./generated directly, so a generator swap only touches src/app/api/.
export type * from './generated/types.gen';

/** Paged list shape shared by every `Page_*_` response. */
export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export type StrategyStatus = 'active' | 'shadow' | 'retired';
/** What a periodic review found (REQ-STRAT-MON-5). */
export type ReviewOutcome = 'passed' | 'watch' | 'retire';
export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'interrupted';
export const TERMINAL_JOB_STATUSES: readonly JobStatus[] = [
  'succeeded',
  'failed',
  'cancelled',
  'interrupted',
];

/** Ended without a result and nobody asked: it broke, or a server stop cut it off. */
export function jobBroke(status: JobStatus | null | undefined): boolean {
  return status === 'failed' || status === 'interrupted';
}

/** An account a broker connection found (the connections flavour of BrokerAccountView). */
export type { StonksAppConnectionsBrokerAccountView as ConnectedAccountView } from './generated/types.gen';
// Two VerifyView models (backups, email confirm): the backups one keeps the short name.
export type { StonksAppBackupsVerifyView as VerifyView } from './generated/types.gen';
