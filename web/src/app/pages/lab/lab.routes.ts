import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';
import { confirmUnsavedChanges } from '../../core/router/unsaved-changes';

export default [
  {
    path: '',
    title: msg('Lab'),
    loadComponent: () => import('./lab.page').then((m) => m.LabPage),
  },
  {
    path: 'sweeps',
    title: msg('Lab sweep'),
    loadComponent: () => import('./sweeps.page').then((m) => m.SweepsPage),
  },
  {
    path: 'signal-ic',
    title: msg('Lab signal IC'),
    loadComponent: () => import('./signal-ic.page').then((m) => m.SignalIcPage),
  },
  {
    path: 'ledger',
    title: msg('Lab trial ledger'),
    loadComponent: () => import('./ledger.page').then((m) => m.LedgerPage),
  },
  {
    // Before :runId, which would take "compare" as a run.
    path: 'ledger/compare',
    title: msg('Compare lab runs'),
    loadComponent: () => import('./lab-compare.page').then((m) => m.LabComparePage),
  },
  {
    path: 'ledger/:runId',
    title: msg('Lab run in the ledger'),
    loadComponent: () => import('./ledger-run.page').then((m) => m.LedgerRunPage),
  },
  {
    path: 'verify',
    title: msg('Check a lab result again'),
    loadComponent: () => import('./verify/verify.page').then((m) => m.LabVerifyPage),
  },
  {
    path: 'factors',
    title: msg('Lab factors'),
    loadComponent: () => import('./factors/factors.page').then((m) => m.FactorsPage),
  },
  {
    // Before :factorId, which would take "bench" as a factor.
    path: 'factors/bench',
    title: msg('Compare factors'),
    loadComponent: () => import('./factors/bench/factor-bench.page').then((m) => m.FactorBenchPage),
  },
  {
    path: 'factors/:factorId',
    title: msg('Lab factor'),
    loadComponent: () => import('./factors/factor-detail.page').then((m) => m.FactorDetailPage),
  },
  {
    path: 'rankings',
    title: msg('Rankings'),
    loadComponent: () => import('./rankings/rankings.page').then((m) => m.RankingsPage),
  },
  {
    // `new` is a ranking not saved yet.
    path: 'rankings/:rankingId',
    title: msg('Ranking'),
    canDeactivate: [confirmUnsavedChanges],
    loadComponent: () => import('./rankings/ranking.page').then((m) => m.RankingPage),
  },
  {
    path: 'forecasters',
    title: msg('Lab forecasting models'),
    loadComponent: () => import('./forecasters.page').then((m) => m.ForecastersPage),
  },
  {
    path: 'research',
    title: msg('Lab research sessions'),
    loadComponent: () => import('./research/research.page').then((m) => m.ResearchPage),
  },
  {
    path: 'research/:sessionId',
    title: msg('Lab research session'),
    loadComponent: () =>
      import('./research/research-session.page').then((m) => m.ResearchSessionPage),
  },
] satisfies Routes;
