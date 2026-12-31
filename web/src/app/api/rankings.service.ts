import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  createRankingSystem,
  deleteRankingSystem,
  explainRankingScore,
  getRankTestResult,
  getRankingExplainResult,
  getRankingScores,
  getRankingScoresResult,
  getRankingSystem,
  getRankingVersions,
  listRankingSystems,
  startRankTest,
  startRankingExplain,
  startRankingScores,
  updateRankingSystem,
} from './generated/sdk/factors.gen';
import type {
  RankTestRequest,
  RankingExplainRequest,
  RankingScoresRequest,
  RankingSystemCreate,
  RankingSystemUpdate,
} from './models';

/**
 * Your rankings (saved weighted lists of factors), their versions, the
 * scores they give a universe and rank tests.
 */
@Injectable({ providedIn: 'root' })
export class RankingsService {
  /** Your rankings, oldest first. */
  async list() {
    return (await unwrap(listRankingSystems({ query: { limit: 500 } }))).items;
  }

  get(id: string) {
    return unwrap(getRankingSystem({ path: { ranking_id: id } }));
  }

  create(body: RankingSystemCreate) {
    return unwrap(createRankingSystem({ body }));
  }

  /** A changed tree becomes the next version; a new name does not. */
  update(id: string, body: RankingSystemUpdate) {
    return unwrap(updateRankingSystem({ path: { ranking_id: id }, body }));
  }

  remove(id: string) {
    return unwrap(deleteRankingSystem({ path: { ranking_id: id } }));
  }

  /** Every version, newest first, and the strategies that hold one. */
  versions(id: string) {
    return unwrap(getRankingVersions({ path: { ranking_id: id } }));
  }

  /**
   * A read sent as a POST; silent, because the panel shows its own error.
   * Too many names or too slow is a `needs_job` error: use `startScores`.
   */
  scores(ref: string, body: RankingScoresRequest) {
    return unwrap(getRankingScores({ path: { ranking_id: ref }, body, headers: SILENT_HEADERS }));
  }

  /** The same scores as a background job. */
  startScores(ref: string, body: RankingScoresRequest) {
    return unwrap(startRankingScores({ path: { ranking_id: ref }, body, headers: SILENT_HEADERS }));
  }

  scoresResult(ref: string, jobId: string) {
    return unwrap(getRankingScoresResult({ path: { ranking_id: ref, job_id: jobId } }));
  }

  /**
   * Why one name has its score. Silent: the row shows its own error. Too
   * many names or too slow is a `needs_job` error: use `startExplain`.
   */
  explain(ref: string, body: RankingExplainRequest) {
    return unwrap(
      explainRankingScore({ path: { ranking_id: ref }, body, headers: SILENT_HEADERS }),
    );
  }

  /** The same parts as a background job, for a big universe. */
  startExplain(ref: string, body: RankingExplainRequest) {
    return unwrap(
      startRankingExplain({ path: { ranking_id: ref }, body, headers: SILENT_HEADERS }),
    );
  }

  explainResult(ref: string, jobId: string) {
    return unwrap(getRankingExplainResult({ path: { ranking_id: ref, job_id: jobId } }));
  }

  /** A rank test of a factor id, a formula or a ranking (`rks_...@3`). */
  startRankTest(body: RankTestRequest) {
    return unwrap(startRankTest({ body }));
  }

  rankTestResult(jobId: string) {
    return unwrap(getRankTestResult({ path: { job_id: jobId } }));
  }
}
