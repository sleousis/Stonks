import { Injectable } from '@angular/core';

import { allItems, unwrap } from './api-call';
import {
  getAssistantStatus,
  getStreamStatus,
  listModelCandidates,
  listOptionUnderlyings,
} from './generated/sdk/features.gen';

/**
 * Whether each optional feature is in use, asked on every visit. It has its
 * own small service, and its calls their own generated file
 * (`openapi-ts.config.ts`), so the first download does not carry the whole
 * assistant, options and engine clients for four questions.
 */
@Injectable({ providedIn: 'root' })
export class FeaturesService {
  /** The assistant has a model to talk to. */
  async assistant(): Promise<boolean> {
    return (await unwrap(getAssistantStatus())).configured;
  }

  /** Option chains are stored. */
  async options(): Promise<boolean> {
    return (await allItems((query) => unwrap(listOptionUnderlyings({ query })))).length > 0;
  }

  /** A portfolio trades during the day, or the engine has run. Admins only. */
  async intraday(): Promise<boolean> {
    const status = await unwrap(getStreamStatus());
    return !!status.engine_books || status.engines.length > 0;
  }

  /** A strategy that learns from data has a new fit waiting. Admins only. */
  async models(): Promise<boolean> {
    return (await allItems((query) => unwrap(listModelCandidates({ query })))).length > 0;
  }
}
