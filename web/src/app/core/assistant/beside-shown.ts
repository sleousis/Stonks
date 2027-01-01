import { Injectable, signal } from '@angular/core';

/**
 * Whether the assistant stands beside the page now. All the shell needs of
 * `AssistantBeside`, which sets it and loads with the first page that has
 * an Ask the assistant button.
 */
@Injectable({ providedIn: 'root' })
export class BesideShown {
  readonly on = signal(false);
}
