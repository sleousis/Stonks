import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import { getAppVersion, getDeploys, rollbackDeploy, sendDeployCommand } from './generated/sdk.gen';
import type { DeployCommandBody } from './models';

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

  /** What this server runs. Silent: the footer never toasts an error. */
  version() {
    return unwrap(getAppVersion({ headers: SILENT_HEADERS }));
  }
}
