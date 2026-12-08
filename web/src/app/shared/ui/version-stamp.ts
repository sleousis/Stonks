import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';

import { DeploysService } from '../../api/deploys.service';
import { SessionService } from '../../core/auth/session.service';
import { versionText } from '../../pages/ops/deploy-labels';

/**
 * The version this server runs, "Stonks 1.0.0 · abc1234 (#112)", in small
 * muted type, under every page of the shell. Read once per page load;
 * a failed read shows nothing (the footer is never an error).
 */
@Component({
  selector: 'app-version-stamp',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `@if (text(); as t) {
    <span class="num" [attr.title]="title()">{{ t }}</span>
  }`,
  styles: `
    :host {
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class VersionStamp {
  private readonly api = inject(DeploysService);
  private readonly session = inject(SessionService);
  /** Read once someone who may read is signed in (no read, no request). */
  protected readonly version = resource({
    params: () => (this.session.canRead() ? true : undefined),
    loader: () => this.api.version(),
  });
  protected readonly text = computed(() =>
    this.version.hasValue() ? versionText(this.version.value()) : '',
  );
  /** The pull request's title, when the release names it. */
  protected readonly title = computed(() =>
    this.version.hasValue() ? (this.version.value().title ?? null) : null,
  );
}
