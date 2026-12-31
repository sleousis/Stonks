import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { allItems, unwrap } from './api-call';
import {
  createScreen,
  deleteScreen,
  deleteScreenAlert,
  getScreen,
  getScreenJobResult,
  getScreenMetricRanges,
  listScreenAlertEvents,
  listScreenAlerts,
  listScreenMetrics,
  listScreenPresets,
  listScreens,
  restoreScreen,
  restoreScreenAlert,
  runScreen,
  saveScreenAsUniverse,
  setScreenAlert,
  sizeScreen,
  submitScreenJob,
  updateScreen,
} from './generated/sdk/screener.gen';
import type {
  MetricRangesRequest,
  SavedScreenCreate,
  SavedScreenUpdate,
  ScreenAlertSet,
  ScreenRunRequest,
  ScreenUniverseRequest,
} from './models';

/** Screens on price and fundamental metrics, saved screens, and screens as universes. */
@Injectable({ providedIn: 'root' })
export class ScreenerService {
  metrics() {
    return unwrap(listScreenMetrics());
  }

  /** Named starting screens (value, momentum, quality, new highs, dividends). */
  presets() {
    return unwrap(listScreenPresets());
  }

  run(body: ScreenRunRequest) {
    return unwrap(runScreen({ body }));
  }

  /** How many candidates the screen has, and whether to run it as a job. */
  size(body: ScreenRunRequest) {
    return unwrap(sizeScreen({ body }));
  }

  /**
   * The lowest and highest value of each metric among the screen's
   * candidates. Silent: it is a hint, and a failed one shows nothing.
   */
  ranges(body: MetricRangesRequest) {
    return unwrap(getScreenMetricRanges({ body, headers: SILENT_HEADERS }));
  }

  /** Queue a large screen as a background job; follow it with JobsService.track(). */
  submitJob(body: ScreenRunRequest) {
    return unwrap(submitScreenJob({ body }));
  }

  /** The rows of a finished screen job. Silent: the page shows a failed read with Try again. */
  jobResult(jobId: string) {
    return unwrap(getScreenJobResult({ path: { job_id: jobId }, headers: SILENT_HEADERS }));
  }

  /** Every saved screen of yours. */
  list() {
    return allItems((query) => unwrap(listScreens({ query })));
  }

  get(id: string) {
    return unwrap(getScreen({ path: { screen_id: id } }));
  }

  create(body: SavedScreenCreate) {
    return unwrap(createScreen({ body }));
  }

  update(id: string, body: SavedScreenUpdate) {
    return unwrap(updateScreen({ path: { screen_id: id }, body }));
  }

  delete(id: string) {
    return unwrap(deleteScreen({ path: { screen_id: id } }));
  }

  /** Undo a delete: the screen comes back with its alert. */
  restore(id: string) {
    return unwrap(restoreScreen({ path: { screen_id: id } }));
  }

  /**
   * Store a screen as a universe for the lab (queues its refresh). Silent:
   * the dialog shows a failure where the trader is looking.
   */
  saveAsUniverse(body: ScreenUniverseRequest) {
    return unwrap(saveScreenAsUniverse({ body, headers: SILENT_HEADERS }));
  }

  /** Your screen alerts: which saved screens notify you, and about what. */
  alerts() {
    return allItems((query) => unwrap(listScreenAlerts({ query })));
  }

  /** Turn on or change the alert of a saved screen. */
  setAlert(screenId: string, body: ScreenAlertSet) {
    return unwrap(setScreenAlert({ path: { screen_id: screenId }, body }));
  }

  /** Remove the alert (the screen stays). */
  deleteAlert(screenId: string) {
    return unwrap(deleteScreenAlert({ path: { screen_id: screenId } }));
  }

  /** Undo a removed alert: it still knows the names it found. */
  restoreAlert(screenId: string) {
    return unwrap(restoreScreenAlert({ path: { screen_id: screenId } }));
  }

  /** When your screens found new names, or lost some, newest first. */
  alertEvents(query: { limit?: number; offset?: number; screen_id?: string | null } = {}) {
    return unwrap(listScreenAlertEvents({ query }));
  }
}
