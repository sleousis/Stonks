import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { AssistantService } from '../../api/assistant.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * To the assistant with the start of a message typed, never sent
 * (REQ-FLOW-AI-1). Draws nothing without a model. "Trying out" stands beside
 * it until this model was measured right often enough (REQ-LEAD-AI-1).
 */
@Component({
  selector: 'app-describe-link',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  template: `
    @if (state(); as s) {
      <a class="btn" routerLink="/assistant" [queryParams]="{ share_text: start() }">
        {{ (draftId() ? 'Describe a change' : 'Describe an idea') | t }}
      </a>
      @if (s === 'trying_out') {
        <span
          class="trying"
          [title]="
            'This model was not measured on enough strategies yet. Check what it suggests.' | t
          "
          >{{ 'Trying out' | t }}</span
        >
      }
    }
  `,
  styles: `
    :host {
      display: inline-flex;
      align-items: center;
      flex-wrap: wrap;
      gap: var(--space-1) var(--space-2);
      min-width: 0;
      max-width: 100%;
      &:empty {
        display: none;
      }
    }
    .btn {
      flex: 1 1 auto;
    }
    .trying {
      font-size: var(--text-xs);
      color: var(--muted);
      white-space: nowrap;
    }
  `,
})
export class DescribeLink {
  private readonly assistant = inject(AssistantService);

  /** Left out: a new idea. */
  readonly draftId = input<string | null>(null);
  readonly name = input('');

  protected readonly start = computed(() =>
    this.draftId()
      ? t('Change my strategy “{name}” ({id}): ', { name: this.name(), id: this.draftId()! })
      : t('Build me a strategy that '),
  );
  private readonly status = resource({
    loader: async () => {
      try {
        return await this.assistant.building();
      } catch {
        return null; // No assistant here: the Studio works without it.
      }
    },
  });
  protected readonly state = computed(() => (this.status.hasValue() ? this.status.value() : null));
}
