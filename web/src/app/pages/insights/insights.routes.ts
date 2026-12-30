import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Insights'),
    loadComponent: () => import('./insights.page').then((m) => m.InsightsPage),
  },
  {
    path: 'risk',
    title: msg('Risk'),
    loadComponent: () => import('./risk.page').then((m) => m.RiskPage),
  },
  {
    path: 'together',
    title: msg('What moves together'),
    loadComponent: () => import('./together/together.page').then((m) => m.TogetherPage),
  },
  {
    path: 'cash-flows',
    title: msg('Cash flows'),
    loadComponent: () => import('./cash-flows.page').then((m) => m.CashFlowsPage),
  },
  {
    path: 'report',
    title: msg('Period report'),
    loadComponent: () => import('./period-report.page').then((m) => m.PeriodReportPage),
  },
  {
    path: 'history',
    title: msg('Books history'),
    loadComponent: () => import('./books-history.page').then((m) => m.BooksHistoryPage),
  },
  {
    path: 'behaviour',
    title: msg('Behaviour'),
    loadComponent: () => import('./behaviour.page').then((m) => m.BehaviourPage),
  },
  {
    path: 'tax',
    title: msg('Tax'),
    loadComponent: () => import('./tax.page').then((m) => m.TaxPage),
  },
] satisfies Routes;
