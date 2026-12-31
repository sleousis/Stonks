import type { PublishBlockerView } from '../../api/models';
import { msg } from '../../core/i18n/translate';

/** What still keeps publishing off, in console words (REQ-LEAD-PUB-10). */
export const BLOCKER_WORDS: Record<PublishBlockerView['code'], string> = {
  legal_check: msg('No passed legal check on public results is recorded.'),
  outside_timestamps: msg('No record has outside timestamps on.'),
  host: msg('No folder for the public files is set.'),
  address: msg('No public address is set.'),
};
