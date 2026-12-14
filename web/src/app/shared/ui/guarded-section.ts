import { NgTemplateOutlet } from '@angular/common';
import {
  ApplicationRef,
  ChangeDetectionStrategy,
  Component,
  Directive,
  EnvironmentInjector,
  Injectable,
  TemplateRef,
  ViewContainerRef,
  createComponent,
  inject,
  viewChild,
} from '@angular/core';

import { SectionError } from './section-error';

/** Holds the one template every guarded section is drawn through. */
@Component({
  selector: 'app-guard-template',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgTemplateOutlet, SectionError],
  template: `
    <ng-template #guard let-section>
      @boundary {
        <ng-container [ngTemplateOutlet]="section" />
      } @error (let again = $reset) {
        <app-section-error (again)="again()" />
      }
    </ng-template>
  `,
})
class GuardTemplate {
  readonly guard = viewChild.required<TemplateRef<{ $implicit: TemplateRef<unknown> }>>('guard');
}

/** Builds `GuardTemplate` once, off the page, for the whole app. */
@Injectable({ providedIn: 'root' })
class GuardTemplates {
  readonly template: TemplateRef<{ $implicit: TemplateRef<unknown> }>;

  constructor() {
    const app = inject(ApplicationRef);
    const ref = createComponent(GuardTemplate, {
      environmentInjector: inject(EnvironmentInjector),
    });
    ref.changeDetectorRef.detectChanges();
    this.template = ref.instance.guard();
    app.onDestroy(() => ref.destroy());
  }
}

/**
 * Keeps an error inside one page section in that section (REQ-UX-RESIL-3).
 * When showing it fails, `SectionError` stands in its place, and the other
 * sections go on. Adds no element, so the page's layout stays as it is.
 *
 *   <section class="panel" *appSection>...</section>
 *   <app-holdings-section *appSection />
 *
 * The same as an `@boundary` around the element, in one word.
 */
@Directive({ selector: '[appSection]' })
export class GuardedSection {
  constructor() {
    inject(ViewContainerRef).createEmbeddedView(inject(GuardTemplates).template, {
      $implicit: inject<TemplateRef<unknown>>(TemplateRef),
    });
  }
}
