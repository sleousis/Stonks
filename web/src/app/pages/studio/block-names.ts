import { Injectable, computed, inject, resource } from '@angular/core';

import { StudioService } from '../../api/studio.service';
import { kinds, say } from './flow/flow-model';

/** The name of a measure by its kind in version 1 rules, such as `rsi`. */
export type MeasureName = (kind: string) => string;

/** A kind the catalogue does not know, or before it is read: `fcf_yield` reads "Fcf yield". */
export const plainKind: MeasureName = (kind) =>
  kind.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());

/**
 * The names of the measures as the server's block catalogue has them, read
 * once, for views that say version 1 rules in words (REQ-FLOW-API-2).
 */
@Injectable({ providedIn: 'root' })
export class BlockNames {
  private readonly studio = inject(StudioService);
  private readonly catalogue = resource({ loader: () => this.studio.catalogue() });

  readonly measure = computed<MeasureName>(() => {
    const byKind = kinds(this.catalogue.hasValue() ? this.catalogue.value() : null);
    return (kind) => say(byKind.get(`measure.${kind}`)?.name) || plainKind(kind);
  });
}
