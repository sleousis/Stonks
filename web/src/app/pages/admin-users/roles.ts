import type { Role } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';

/** The roles, each with its line from docs/design/vocabulary.md (Roles). */
export const ROLES: readonly { value: Role; label: string; help: string }[] = [
  {
    value: 'viewer',
    label: msg('Viewer'),
    help: msg('Sees everything and runs paper portfolios. No real money.'),
  },
  {
    value: 'trader',
    label: msg('Trader'),
    help: msg('Follows strategies and approves orders on their own portfolios.'),
  },
  { value: 'admin', label: msg('Admin'), help: msg('Everything, including people and settings.') },
  {
    value: 'deputy',
    label: msg('Deputy'),
    help: msg('Can stop all trading while you are away, and nothing else.'),
  },
];

/** The role's word in the console language. */
export function roleLabel(role: Role): string {
  const label = ROLES.find((r) => r.value === role)?.label;
  return label ? t(label) : role;
}
