import { inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, convertToParamMap } from '@angular/router';
import { EMPTY } from 'rxjs';

import { AddressWriter, pageNumber } from '../../../core/router/url-state';
import type { SortState, TableColumn } from './table-types';

/** What a table keeps in the address (REQ-UX-NAV-12). */
export interface TableAddress {
  sort: SortState | null;
  /** From 0. */
  page: number;
  query: string;
  /** Column key to the picked value. */
  facets: Record<string, string>;
}

export const NO_ADDRESS: TableAddress = { sort: null, page: 0, query: '', facets: {} };

/**
 * Reads and writes a table's view in the address: `?orders-sort=price.desc`,
 * `orders-page=3`, `orders-q=aapl`, `orders-status=open`. A value the table
 * does not know is ignored, a default leaves the address clean. Call it in a
 * component's fields.
 */
export function tableAddress() {
  const route = inject(ActivatedRoute, { optional: true });
  const address = inject(AddressWriter);
  const params = toSignal(route?.queryParamMap ?? EMPTY, {
    initialValue: route?.snapshot?.queryParamMap ?? convertToParamMap({}),
  });

  return {
    read<T>(key: string, columns: readonly TableColumn<T>[]): TableAddress {
      const at = params();
      const [, by, dir] = /^(.+)\.(asc|desc)$/.exec(at.get(`${key}-sort`) ?? '') ?? [];
      const facets: Record<string, string> = {};
      for (const col of columns) {
        const value = col.facet ? at.get(`${key}-${col.key}`) : null;
        if (value) facets[col.key] = value;
      }
      return {
        sort: columns.some((c) => c.key === by) ? { key: by, dir: dir as SortState['dir'] } : null,
        page: pageNumber(at.get(`${key}-page`)) - 1,
        query: at.get(`${key}-q`) ?? '',
        facets,
      };
    },

    write(key: string, before: TableAddress, now: TableAddress): void {
      if (!route) return;
      const was = asParams(key, before);
      const next = asParams(key, now);
      const changed: Record<string, string | null> = {};
      for (const name of new Set([...Object.keys(was), ...Object.keys(next)])) {
        if ((was[name] ?? null) !== (next[name] ?? null)) changed[name] = next[name] ?? null;
      }
      if (!Object.keys(changed).length) return;
      address.set(route, changed);
    },
  };
}

function asParams(key: string, view: TableAddress): Record<string, string | null> {
  const out: Record<string, string | null> = {
    [`${key}-sort`]: view.sort ? `${view.sort.key}.${view.sort.dir}` : null,
    [`${key}-page`]: view.page > 0 ? String(view.page + 1) : null,
    [`${key}-q`]: view.query || null,
  };
  for (const [col, value] of Object.entries(view.facets)) out[`${key}-${col}`] = value || null;
  return out;
}
