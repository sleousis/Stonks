import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  getAppVersion,
  getDeployBanner,
  getDeploys,
  rollbackDeploy,
  sendDeployCommand,
} from './generated/sdk/deploys.gen';
import {
  cancelDrain,
  forceDrain,
  getDrain,
  getDrainResumeReport,
  startDrain,
} from './generated/sdk/operations.gen';
import type { BannerView, DeployCommandBody, DrainStatus, ResumeReport } from './models';

/** The console's actions on automatic deploys: one of these plus a reason. */
export type DeployAction = DeployCommandBody['action'];

/**
 * Automatic deploys on the home PC (docs/deploy.md): the Deploys view and
 * its commands for admins, and the running version for everyone signed in
 * (the shell footer and the Health page).
 */
@Injectable({ providedIn: 'root' })
export class DeploysService {
  /** The running release, the deployer's phase, history, DORA figures, commands. */
  overview() {
    return unwrap(getDeploys());
  }

  /** Pause, resume, or deploy the newest green commit now. */
  command(action: DeployAction, reason: string) {
    return unwrap(sendDeployCommand({ body: { action, reason } }));
  }

  /** Back to the previous release. Needs a fresh second factor (the session asks). */
  rollback(reason: string) {
    return unwrap(rollbackDeploy({ body: { reason } }));
  }

  /** The restart under way or the last one, `null` before the first. Silent: the
   * app is away for a moment while it restarts. */
  async drain(): Promise<DrainStatus | null> {
    const drain = await unwrap(getDrain({ headers: SILENT_HEADERS }));
    return drain && 'state' in drain ? drain : null; // 204 has no body
  }

  /** What the last restart paused and what continued after the start. */
  async resumeReport(): Promise<ResumeReport | null> {
    const report = await unwrap(getDrainResumeReport({ headers: SILENT_HEADERS }));
    return report && 'items' in report ? report : null;
  }

  /** Prepare, then restart the app by itself. The server picks the deadline. */
  restart(reason: string) {
    return unwrap(startDrain({ body: { origin: 'console', reason, exit_when_drained: true } }));
  }

  /** Call the restart off: held and paused work goes on now. */
  cancelRestart() {
    // i18n-ok: the reason the audit log keeps, in English like the rest of it.
    return unwrap(cancelDrain({ body: { reason: 'cancelled in the console' } }));
  }

  /** Restart without waiting for long jobs. The server checks the phrase. */
  forceRestart(reason: string, confirmation: string) {
    return unwrap(forceDrain({ body: { reason, confirmation } }));
  }

  /** "Stonks is updating" while an update is about to restart the app, else
   * `null` (REQ-OPS-CD-30). Silent: the shell asks in the background. */
  async banner(): Promise<BannerView | null> {
    const banner = await unwrap(getDeployBanner({ headers: SILENT_HEADERS }));
    return banner && 'until' in banner ? banner : null;
  }

  /** What this server runs. Silent: the footer never toasts an error. */
  version() {
    return unwrap(getAppVersion({ headers: SILENT_HEADERS }));
  }
}
