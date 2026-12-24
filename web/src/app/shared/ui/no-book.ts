import {
  ChangeDetectionStrategy,
  Component,
  booleanAttribute,
  computed,
  inject,
  input,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { SessionService } from '../../core/auth/session.service';
import type { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { IMPORT_CSV_LINK } from './first-trade';
import { PermissionNote } from './permission-note';
import { EmptyState } from './states';

/** Where "Open a paper portfolio" goes: the first-run guide, portfolio step open. */
export const OPEN_PORTFOLIO_LINK = '/welcome';
export const OPEN_PORTFOLIO_QUERY = { step: 'portfolio' } as const;

/**
 * Whether a money page may read the picked portfolio (UX-13):
 * - `pending` while the portfolio list loads for the first time (read nothing
 *   yet). A repeat after a failure keeps the page, and what is typed on it,
 * - `none` once it has loaded empty (show `<app-no-book>`, read nothing),
 * - `ready` otherwise. A list that failed, a server without the list route,
 *   or a list nobody asked for (`idle`, as in page tests) all read as before.
 *
 * Put it in a resource's params: `bookState(ctx) === 'ready' ? {...} : undefined`.
 */
export function bookState(ctx: PortfolioContextService): 'pending' | 'none' | 'ready' {
  if (ctx.state() === 'loading' && !ctx.askedBefore()) return 'pending';
  return ctx.noBook() ? 'none' : 'ready';
}

/**
 * The empty state of every money page for a trader with no portfolio: one
 * action, straight to opening a paper portfolio in the first-run guide. The
 * books pages add a second one, importing a CSV, which opens a portfolio too
 * (REQ-BOOKS-ROLE-1).
 */
@Component({
  selector: 'app-no-book',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, EmptyState, PermissionNote, TranslatePipe],
  template: `
    <app-empty-state [title]="title() | t" [message]="message() | t">
      <a [routerLink]="link" [queryParams]="query" class="btn btn-primary">{{
        'Open a paper portfolio' | t
      }}</a>
      @if (canImport()) {
        <a [routerLink]="importLink" class="btn">{{ 'Import a CSV' | t }}</a>
      } @else if (importCsv()) {
        <app-permission-note permission="portfolio.manage" [action]="importAction" />
      }
    </app-empty-state>
  `,
  styles: `
    :host {
      display: block;
    }
  `,
})
export class NoBook {
  private readonly session = inject(SessionService);
  readonly title = input(msg('No portfolio yet'));
  readonly message = input(
    msg(
      'A paper portfolio trades with pretend money, so you can see what a strategy would do. It takes a minute to open one.',
    ),
  );
  /** Also offer a CSV import, to people who may import. */
  readonly importCsv = input(false, { transform: booleanAttribute });
  protected readonly canImport = computed(
    () => this.importCsv() && this.session.can('portfolio.manage'),
  );
  protected readonly importLink = IMPORT_CSV_LINK;
  protected readonly importAction = msg('Import a CSV');
  protected readonly link = OPEN_PORTFOLIO_LINK;
  protected readonly query = OPEN_PORTFOLIO_QUERY;
}
