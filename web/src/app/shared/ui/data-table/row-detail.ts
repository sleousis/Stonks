import {
  ChangeDetectionStrategy,
  Component,
  Directive,
  TemplateRef,
  inject,
  input,
} from '@angular/core';

import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ValueText } from '../value-text';

export interface RowDetailContext<T> {
  $implicit: T;
}

/**
 * A row's detail band: the table adds a toggle at the row end and shows
 * this template in a full-width row under it. One row open at a time; Esc
 * closes it and returns focus to the toggle. Pass the same rows to
 * `appRowDetailOf` so `row` is typed.
 *
 *   <ng-template appRowDetail [appRowDetailOf]="trials" let-row> ... </ng-template>
 *
 * Without a template, a table with priority 3 columns gets a default
 * detail: those columns as a definition list grouped by `group`.
 */
@Directive({ selector: 'ng-template[appRowDetail]' })
export class RowDetail<T = unknown> {
  /** Only used for template type-checking of `let-row`. */
  readonly appRowDetailOf = input<readonly T[]>([]);
  readonly template = inject<TemplateRef<RowDetailContext<unknown>>>(TemplateRef);

  static ngTemplateContextGuard<T>(
    // eslint-disable-next-line @typescript-eslint/no-unused-vars -- type guard signature
    _dir: RowDetail<T>,
    // eslint-disable-next-line @typescript-eslint/no-unused-vars -- type guard signature
    ctx: unknown,
  ): ctx is RowDetailContext<T> {
    return true;
  }
}

export interface DetailItem {
  label: string;
  text: string;
  /** Long text (a reason, an error): set first, at body size. */
  long?: boolean;
  /** Set in the mono figure face. */
  figure?: boolean;
}

export interface DetailGroup {
  title: string;
  items: readonly DetailItem[];
}

/**
 * Label and value pairs grouped by meaning: 3 columns on desktop, 2 on
 * tablets, 1 on phones, a small heading per group. For a row detail
 * template, or any "everything about this item" list.
 *
 *   <app-detail-groups [groups]="[{ title: 'Order', items: [...] }]" />
 */
@Component({
  selector: 'app-detail-groups',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ValueText, TranslatePipe],
  template: `
    @for (group of groups(); track group.title) {
      <section class="group" [attr.aria-label]="group.title | t">
        @if (groups().length > 1 || group.title !== 'More') {
          <p class="heading">{{ group.title | t }}</p>
        }
        <dl>
          @for (item of group.items; track item.label) {
            <div class="item" [class.long]="item.long">
              <dt>{{ item.label | t }}</dt>
              <dd [class.num]="item.figure"><app-value [text]="item.text" /></dd>
            </div>
          }
        </dl>
      </section>
    }
  `,
  styleUrl: './detail-groups.scss',
})
export class DetailGroups {
  readonly groups = input.required<readonly DetailGroup[]>();
}
