import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';
import { settingsMovedGuard } from './settings.guards';

export default [
  {
    path: '',
    title: msg('Settings'),
    // System settings live in System now, and a trader's settings on Profile (F24).
    // The page's own System tab sets ?tab=system: check that too.
    canActivate: [settingsMovedGuard],
    runGuardsAndResolvers: 'paramsOrQueryParamsChange',
    loadComponent: () => import('./settings.page').then((m) => m.SettingsPage),
  },
] satisfies Routes;
