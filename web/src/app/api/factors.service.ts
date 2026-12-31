import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  checkFactorExpression,
  getFactor,
  getFactorBenchResult,
  getFactorTearsheetResult,
  getFactorValueSources,
  getFactorValues,
  getFactorValuesResult,
  listFactors,
  startFactorBench,
  startFactorTearsheet,
  startFactorValues,
} from './generated/sdk/factors.gen';
import type {
  FactorBenchRequest,
  FactorSourcesRequest,
  FactorTearSheetRequest,
  FactorValuesRequest,
  ListFactorsData,
} from './models';

/**
 * The factor library, the formula checker, factor values on a date and
 * factor tear sheets (a background job).
 */
@Injectable({ providedIn: 'root' })
export class FactorsService {
  /** The library with its sets and families, optionally narrowed. */
  list(query?: ListFactorsData['query']) {
    return unwrap(listFactors({ query }));
  }

  get(id: string) {
    return unwrap(getFactor({ path: { factor_id: id } }));
  }

  /** Parses a formula; silent, because the editor shows the answer inline. */
  check(expression: string) {
    return unwrap(checkFactorExpression({ body: { expression }, headers: SILENT_HEADERS }));
  }

  /**
   * A read sent as a POST; silent, because the panel shows its own error.
   * Too many names or too slow is a `needs_job` error: use `startValues`.
   */
  values(body: FactorValuesRequest) {
    return unwrap(getFactorValues({ body, headers: SILENT_HEADERS }));
  }

  /** The same values as a background job. Silent: the panel shows its own error. */
  startValues(body: FactorValuesRequest) {
    return unwrap(startFactorValues({ body, headers: SILENT_HEADERS }));
  }

  /**
   * Where the statement figures behind one name's value came from. Silent:
   * the panel shows its own error.
   */
  sources(body: FactorSourcesRequest) {
    return unwrap(getFactorValueSources({ body, headers: SILENT_HEADERS }));
  }

  valuesResult(jobId: string) {
    return unwrap(getFactorValuesResult({ path: { job_id: jobId } }));
  }

  startTearsheet(body: FactorTearSheetRequest) {
    return unwrap(startFactorTearsheet({ body }));
  }

  tearsheetResult(jobId: string) {
    return unwrap(getFactorTearsheetResult({ path: { job_id: jobId } }));
  }

  /** Many factors on the same names. Each one counts as a try. */
  startBench(body: FactorBenchRequest) {
    return unwrap(startFactorBench({ body }));
  }

  benchResult(jobId: string) {
    return unwrap(getFactorBenchResult({ path: { job_id: jobId } }));
  }
}
