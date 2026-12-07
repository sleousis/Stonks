import { Pipe, type PipeTransform } from '@angular/core';

import { type MessageValues, t } from './translate';

/**
 * `{{ 'Orders' | t }}` or `{{ item.label | t }}`: console text in the
 * console language. Not pure, so it follows a language switch at once; the
 * work per call is one map lookup.
 */
@Pipe({ name: 't', pure: false })
export class TranslatePipe implements PipeTransform {
  transform(text: string | null | undefined, values?: MessageValues): string {
    return text ? t(text, values) : '';
  }
}
