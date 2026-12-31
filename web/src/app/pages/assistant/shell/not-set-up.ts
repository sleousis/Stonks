import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { BrandMark } from '../../../shared/ui/brand-mark';
import { COPY } from './copy';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';

/**
 * The assistant is off: no model address on the server (CHAT-STATE-1).
 * The brand mark, not a speech bubble; no composer. An admin sees the setup
 * steps and a link to Settings (C-STATE-1), everyone else "Ask your admin"
 * (C-STATE-2). The rest of Stonks works as before.
 */
@Component({
  selector: 'app-not-set-up',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, RouterLink, BrandMark],
  template: `
    <section class="off" aria-labelledby="off-title">
      <app-brand-mark mode="still" [size]="40" />
      <h2 id="off-title">{{ isAdmin() ? admin : others }}</h2>
      @if (isAdmin()) {
        <ol class="steps">
          <li>{{ 'Run a model server on this machine or your network, such as Ollama.' | t }}</li>
          <li>
            {{ 'Pull a model that can use tools, for example' | t }}
            <span class="code">qwen3.5:9b-q4_K_M</span>.
          </li>
          <li>
            {{ 'Set the model address under Settings, assistant, then reload this page.' | t }}
          </li>
        </ol>
        <a class="btn" routerLink="/settings">{{ 'Open Settings' | t }}</a>
      } @else {
        <a class="btn" routerLink="/">{{ 'Back to Today' | t }}</a>
      }
    </section>
  `,
  styles: `
    .off {
      display: grid;
      justify-items: start;
      gap: var(--space-3);
      max-width: var(--measure);
      padding: var(--space-6) 0;
      border-top: 2px solid var(--rule-strong);
    }
    h2 {
      font-size: var(--text-section);
      font-weight: var(--weight-bold);
    }
    .steps {
      display: grid;
      gap: var(--space-1);
      padding-left: 1.2em;
      color: var(--ink-2);
    }
    .code {
      font-family: var(--font-mono);
      font-size: var(--mono-scale);
    }
  `,
})
export class NotSetUp {
  readonly isAdmin = input(false);
  protected readonly admin = COPY['C-STATE-1'];
  protected readonly others = COPY['C-STATE-2'];
}
