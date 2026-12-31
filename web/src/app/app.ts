import { ChangeDetectionStrategy, Component, afterNextRender } from '@angular/core';

import { loadErrorCodes } from './core/http/error-codes';
import { Shell } from './shell/shell';

@Component({
  selector: 'app-root',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Shell],
  template: '<app-shell />',
})
export class App {
  constructor() {
    // The words of each error code, once the first screen is up and the browser is idle.
    afterNextRender(() => {
      const ask = () => void loadErrorCodes();
      if ('requestIdleCallback' in window) window.requestIdleCallback(ask, { timeout: 3000 });
      else setTimeout(ask, 500);
    });
  }
}
