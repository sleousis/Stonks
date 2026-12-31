import { t } from '../i18n/translate';
import type { ToastAction, ToastService } from './toast.service';

/**
 * The Undo on a toast after something was deleted (REQ-UX-SAFE-9). `restore`
 * puts it back, `after` reads the page again. The toast stays at least 10
 * seconds (ToastService), the server keeps the copy for 15 minutes. A
 * restore that fails is said by the error interceptor.
 *
 *   this.toasts.success(t('Deleted {name}.', { name }), undefined,
 *     undoDelete(this.toasts, name, () => this.api.restore(id), () => this.list.reload()));
 */
export function undoDelete(
  toasts: ToastService,
  name: string,
  restore: () => Promise<unknown>,
  after: () => void,
): ToastAction {
  return {
    label: t('Undo'),
    run: async () => {
      try {
        await restore();
        toasts.success(t('{name} is back.', { name }));
      } catch {
        // The error interceptor already showed the API's message.
      }
      after();
    },
  };
}
