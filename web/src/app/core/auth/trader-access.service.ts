import { Injectable, computed, inject, signal } from '@angular/core';

import { AccessRequestsService } from '../../api/access-requests.service';
import type { AccessRequestView } from '../../api/models';
import { t } from '../i18n/translate';
import { ToastService } from '../notify/toast.service';
import { SessionService } from './session.service';

/**
 * A viewer's request to be made a trader (REQ-UX-ROLE-10). Its state comes
 * with the signed-in identity, so a note on any page knows it without a
 * request of its own. The API keeps the once-a-week rule; this only hides
 * the button meanwhile.
 */
@Injectable({ providedIn: 'root' })
export class TraderAccessService {
  private readonly api = inject(AccessRequestsService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  readonly busy = signal(false);
  /** A viewer in a signed-in browser: the only one who asks. */
  readonly applies = computed(() => {
    const me = this.session.me();
    return me?.role === 'viewer' && me.via === 'session';
  });
  /**
   * The last request. A viewer whose request was granted was made a viewer
   * again since, so that answer says nothing about now.
   */
  readonly request = computed<AccessRequestView | null>(() => {
    const me = this.session.me();
    const last = me?.access_request ?? null;
    return last?.status === 'granted' && me?.role === 'viewer' ? null : last;
  });
  /** A week has passed since the last one, or there was none. */
  readonly canAsk = computed(() => {
    const next = this.session.me()?.access_request?.next_at;
    return this.applies() && (!next || Date.parse(next) <= Date.now());
  });

  async ask(): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      this.session.noteAccessRequest(await this.api.send());
      this.toasts.success(t('Asked. An admin answers, and your profile shows the answer.'));
    } catch {
      // The error interceptor already showed the API's message. Another tab
      // may have asked, or the role changed: read where things stand.
      await this.session.load(true);
    } finally {
      this.busy.set(false);
    }
  }
}
