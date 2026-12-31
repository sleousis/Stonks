import { DestroyRef, inject } from '@angular/core';
import { Router } from '@angular/router';

import { jobBroke } from '../api/models';
import { OperationsService } from '../api/operations.service';
import { TicksService } from '../api/ticks.service';
import type { Permission } from '../core/auth/permissions';
import { SessionService } from '../core/auth/session.service';
import { FeatureFlagsService } from '../core/features/feature-flags.service';
import { type PaletteCommand, CommandRegistry } from '../core/commands/command-registry';
import { type KeySequence, ShortcutsService } from '../core/commands/shortcuts.service';
import { ConfirmService } from '../core/confirm/confirm.service';
import { HaltStateService } from '../core/halts/halt-state.service';
import { StopTradingService } from '../core/halts/stop-trading.service';
import { StopTradingVisibility } from './stop-visibility';
import { GLOSSARY_PATH } from '../core/help/glossary-path';
import { LanguageService } from '../core/i18n/language.service';
import { msg } from '../core/i18n/translate';
import { JobsService } from '../core/jobs/jobs.service';
import { ToastService } from '../core/notify/toast.service';
import { PrivacyService } from '../core/privacy/privacy.service';
import { ThemeService } from '../core/theme/theme.service';
import { type NavItem, NAV_ITEMS, navItemVisible, navViewer } from './nav-items';

/** The palette's sections; the palette translates them where it shows them. */
const ACTIONS = 'Actions' as const;
const PAGES = 'Pages' as const;

/**
 * Places below the top level that people jump to directly, named as their
 * tabs and views name them (UX-41): the Strategies views that replaced
 * Leaderboard, Trial results and Strategy review keep their old shortcuts
 * (g b, g w, g g), and pages that folded into another keep theirs.
 */
const SUB_PAGES: readonly (NavItem & { keywords: readonly string[] })[] = [
  {
    path: '/strategies?view=ranked',
    label: msg('Ranked strategies'),
    key: 'b',
    workspace: 'Strategies',
    keywords: [msg('leaderboard'), msg('rank'), msg('compare'), msg('best')],
  },
  {
    path: '/strategies?view=on-trial',
    label: msg('On trial'),
    key: 'w',
    workspace: 'Strategies',
    keywords: [msg('test books'), msg('trial results'), msg('paper trading')],
  },
  {
    // Approving a strategy moves no money: the approval check, any trader.
    path: '/strategies?view=review',
    label: msg('To review'),
    key: 'g',
    workspace: 'Strategies',
    permission: 'strategy.go_live',
    keywords: [msg('approval check'), msg('approve'), msg('strategy review'), msg('checks')],
  },
  {
    path: '/orders?tab=approvals',
    label: msg('Approvals'),
    workspace: 'Trade',
    permission: 'portfolio.trade',
    keywords: [msg('tickets'), msg('approve'), msg('order tickets'), msg('waiting')],
  },
  {
    path: '/orders/new',
    label: msg('New order'),
    workspace: 'Trade',
    permission: 'portfolio.trade',
    keywords: [msg('buy'), msg('sell'), msg('manual order'), msg('by hand')],
  },
  {
    path: '/orders/ticks',
    label: msg('Trading runs'),
    workspace: 'Trade',
    keywords: [msg('runs'), msg('history'), msg('orders')],
  },
  {
    path: '/orders/fills',
    label: msg('Fills'),
    workspace: 'Trade',
    keywords: [msg('executions'), msg('trades')],
  },
  {
    path: '/journal?tab=costs',
    label: msg('Trade costs'),
    workspace: 'Trade',
    keywords: [msg('costs'), msg('slippage'), msg('commissions')],
  },
  {
    path: '/connections',
    label: msg('Broker connections'),
    key: 'c',
    workspace: 'Portfolio',
    keywords: [msg('broker'), msg('import'), msg('csv statement')],
  },
  {
    path: '/ops/data-quality',
    label: msg('Data quality'),
    key: 'q',
    workspace: 'System',
    keywords: [msg('flags'), msg('statements'), msg('audit')],
  },
  {
    // Automatic updates on the home PC (REQ-OPS-CD-26).
    path: '/ops/deploys',
    label: msg('Deploys'),
    workspace: 'System',
    adminOnly: true,
    keywords: [
      msg('deploy'),
      msg('updates'),
      msg('version'),
      msg('release'),
      msg('roll back'),
      msg('pause updates'),
    ],
  },
  {
    // The app's last log lines (REQ-OPS-OBS-8).
    path: '/ops/logs',
    label: msg('Logs'),
    workspace: 'System',
    adminOnly: true,
    keywords: [
      msg('log'),
      msg('errors'),
      msg('warnings'),
      msg('trace'),
      msg('run id'),
      msg('request id'),
    ],
  },
  {
    path: '/notifications/settings',
    label: msg('Alert settings'),
    workspace: 'Account',
    keywords: [msg('telegram'), msg('push'), msg('quiet hours'), msg('webhook'), msg('delivery')],
  },
];

export const DRY_RUN_TICK = 'action.dry-run-tick';
export const NEW_BACKTEST = 'action.new-backtest';
export const BACK_UP_NOW = 'action.back-up-now';

/**
 * Registers the palette's pages and global actions and the keyboard
 * sequences for them. Called once from the shell's constructor. Words and
 * scope match the nav: pages and actions the user may not use are left out,
 * and that follows the signed-in user as it changes.
 */
export function registerShellCommands(): void {
  const registry = inject(CommandRegistry);
  const shortcuts = inject(ShortcutsService);
  const router = inject(Router);
  const ticks = inject(TicksService);
  const jobs = inject(JobsService);
  const confirm = inject(ConfirmService);
  const toasts = inject(ToastService);
  const theme = inject(ThemeService);
  const privacy = inject(PrivacyService);
  const language = inject(LanguageService);
  const session = inject(SessionService);
  const stopVisibility = inject(StopTradingVisibility);
  const stopVisible = stopVisibility.show;
  const viewer = navViewer(session, inject(FeatureFlagsService), stopVisibility);
  const stopTrading = inject(StopTradingService);
  const halts = inject(HaltStateService);
  const operations = inject(OperationsService);
  const destroyRef = inject(DestroyRef);

  const go = (path: string) => () => void router.navigateByUrl(path);
  const allowedTo = (permission: Permission) => () => viewer.can(permission);
  const shows = (item: NavItem) => () => navItemVisible(item, viewer);

  const pages: PaletteCommand[] = [
    ...NAV_ITEMS.map((item) => ({
      id: `page.${item.path}`,
      label: item.label,
      group: PAGES,
      keywords: [...(item.keywords ?? []), item.workspace.toLowerCase()],
      detail: item.workspace,
      hint: item.key ? `g ${item.key}` : undefined,
      visible: shows(item),
      run: go(item.path),
    })),
    ...SUB_PAGES.map((p) => ({
      id: `page.${p.path}`,
      label: p.label,
      group: PAGES,
      keywords: p.keywords,
      detail: p.workspace,
      hint: p.key ? `g ${p.key}` : undefined,
      visible: shows(p),
      run: go(p.path),
    })),
  ];

  async function dryRunTick(): Promise<void> {
    const ok = await confirm.confirm({
      title: msg('Try a dry run?'),
      message: msg(
        'Strategies decide and orders are sized, but nothing is sent to the broker and no fills are recorded.',
      ),
      confirmLabel: msg('Run dry run'),
    });
    if (!ok) return;
    try {
      const job = await ticks.start({ dry_run: true, as_of: null, tickers: null });
      toasts.info(msg('Follow it on the Trading runs page.'), msg('Dry run started'));
      const last = await jobs.track(job.id, destroyRef).finished;
      ticks.announceFinished();
      if (last?.status === 'succeeded')
        toasts.success(
          msg('See the sized orders on the Trading runs page.'),
          msg('Dry run finished'),
        );
      else if (jobBroke(last?.status))
        toasts.error(
          last?.error ??
            msg('The dry run failed. Try again. If it keeps happening, tell your admin.'),
          msg('Dry run failed'),
        );
    } catch {
      // The error interceptor already showed the API's message.
    }
  }

  async function backUpNow(): Promise<void> {
    const reason = await confirm.confirmWithReason({
      title: msg('Back up now?'),
      message: msg(
        'Stonks copies the lake, the state and the artifacts to a new backup, checks it and prunes old ones. Trading carries on.',
      ),
      confirmLabel: msg('Back up now'),
      reason: { hint: msg('Kept in the audit log.') },
    });
    if (reason === null) return;
    try {
      const job = await operations.startBackup(reason);
      toasts.info(msg('See it on the Schedule page when it is done.'), msg('Backup started'));
      const last = await jobs.track(job.id, destroyRef).finished;
      if (last?.status === 'succeeded')
        toasts.success(msg('The backup is checked and on disk.'), msg('Backup done'));
      else if (jobBroke(last?.status))
        toasts.error(
          last?.error ??
            msg('The backup failed. Try again. If it keeps happening, tell your admin.'),
          msg('Backup failed'),
        );
    } catch {
      // The error interceptor already showed the API's message.
    }
  }

  const actions: PaletteCommand[] = [
    {
      id: DRY_RUN_TICK,
      label: msg('Try a dry run'),
      group: ACTIONS,
      keywords: [msg('trading run'), msg('dry run'), msg('practice'), msg('orders')],
      hint: 'n t',
      visible: allowedTo('operations.run'),
      run: dryRunTick,
    },
    {
      id: NEW_BACKTEST,
      label: msg('New backtest'),
      group: ACTIONS,
      keywords: [msg('lab'), msg('test'), msg('simulate')],
      hint: 'n b',
      visible: allowedTo('lab.run'),
      run: go('/lab'),
    },
    {
      id: 'action.stop-trading',
      label: msg('Stop trading'),
      group: ACTIONS,
      keywords: ['kill switch', msg('halt'), msg('emergency')],
      // Only once something trades for you (FR-06); open reads keep it.
      visible: () => viewer.can('killswitch.user') && (session.me() === null || stopVisible()),
      run: () => stopTrading.open.set(true),
    },
    {
      // F136: the way back from a stop. The page holds every resume check.
      id: 'action.resume-trading',
      label: msg('Resume trading'),
      group: ACTIONS,
      keywords: ['kill switch', msg('halt'), msg('resume'), msg('restart'), msg('stop and resume')],
      visible: () => viewer.can('killswitch.user') && halts.active().length > 0,
      run: go('/ops/halts'),
    },
    {
      id: 'action.add-person',
      label: msg('Add person'),
      group: ACTIONS,
      keywords: [msg('user'), msg('people'), msg('invite'), msg('trader'), msg('account')],
      visible: () => viewer.isAdmin(),
      run: go('/admin/users?add=1'),
    },
    {
      // Open sign-up (5.12): the accounts that wait for an admin.
      id: 'action.new-signups',
      label: msg('Review new sign-ups'),
      group: ACTIONS,
      keywords: [
        msg('sign-ups'),
        msg('signups'),
        msg('approve'),
        msg('pending'),
        msg('new accounts'),
        msg('people'),
      ],
      visible: () => viewer.isAdmin(),
      run: go('/admin/users?view=signups'),
    },
    {
      // REQ-UX-AUDIT-2: every recorded action, filtered and exported.
      id: 'action.audit-log',
      label: msg('Open the audit log'),
      group: ACTIONS,
      keywords: [
        msg('audit'),
        msg('audit trail'),
        msg('who did what'),
        msg('history of actions'),
        msg('export audit'),
      ],
      visible: () => viewer.isAdmin(),
      run: go('/admin/audit'),
    },
    {
      id: BACK_UP_NOW,
      label: msg('Back up now'),
      group: ACTIONS,
      keywords: [msg('backup'), msg('snapshot'), msg('restore'), msg('schedule')],
      visible: allowedTo('operations.run'),
      run: backUpNow,
    },
    {
      id: 'action.theme',
      label: msg('Switch light or dark theme'),
      group: ACTIONS,
      keywords: [msg('theme'), msg('dark'), msg('light'), msg('appearance')],
      run: () => theme.toggle(),
    },
    {
      // REQ-QUAL-I18N-9: the console switches in place, nothing reloads.
      // Only the switch to the other language shows; Greek words find both.
      id: 'action.language.el',
      label: msg('Switch to Greek'),
      group: ACTIONS,
      keywords: [msg('language'), msg('greek'), 'ελληνικά', 'γλώσσα', 'el'],
      visible: () => language.language() !== 'el',
      run: () => language.set('el'),
    },
    {
      id: 'action.language.en',
      label: msg('Switch to English'),
      group: ACTIONS,
      keywords: [msg('language'), msg('english'), 'αγγλικά', 'γλώσσα', 'en'],
      visible: () => language.language() !== 'en',
      run: () => language.set('en'),
    },
    {
      id: 'action.privacy',
      label: msg('Hide or show money amounts'),
      group: ACTIONS,
      keywords: [msg('privacy'), msg('hide'), msg('amounts'), msg('money'), msg('screen share')],
      hint: 'h',
      run: () => privacy.toggle(),
    },
    {
      id: 'action.shortcuts',
      label: msg('Show keyboard shortcuts'),
      group: ACTIONS,
      keywords: [msg('keys'), msg('help'), msg('hotkeys')],
      hint: '?',
      run: () => shortcuts.openHelp(),
    },
    {
      id: 'action.glossary',
      label: msg('Open the glossary'),
      group: ACTIONS,
      keywords: [msg('help'), msg('metrics'), msg('definitions'), msg('words')],
      run: () => void router.navigateByUrl(GLOSSARY_PATH),
    },
  ];

  const pageSequences: KeySequence[] = [...NAV_ITEMS, ...SUB_PAGES].flatMap((item) =>
    item.key
      ? [
          {
            prefix: 'g' as const,
            key: item.key,
            label: item.label,
            path: item.path,
            visible: shows(item),
          },
        ]
      : [],
  );

  registry.register([...pages, ...actions], destroyRef);
  shortcuts.setSequences([
    ...pageSequences,
    {
      prefix: 'n',
      key: 'b',
      label: msg('New backtest'),
      commandId: NEW_BACKTEST,
      visible: allowedTo('lab.run'),
    },
    {
      prefix: 'n',
      key: 't',
      label: msg('Try a dry run'),
      commandId: DRY_RUN_TICK,
      visible: allowedTo('operations.run'),
    },
  ]);
}
