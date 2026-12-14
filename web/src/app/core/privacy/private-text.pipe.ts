import { Pipe, type PipeTransform } from '@angular/core';

import { privateText } from './amounts';

/**
 * `{{ toast.message | t | privateText }}`: text someone else wrote (a toast,
 * a notification), with its amounts masked while Hide money amounts is on.
 * Not pure, so it follows the switch at once.
 */
@Pipe({ name: 'privateText', pure: false })
export class PrivateTextPipe implements PipeTransform {
  transform(text: string | null | undefined): string {
    return text ? privateText(text) : '';
  }
}
