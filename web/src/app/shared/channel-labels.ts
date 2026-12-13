import { msg, t } from '../core/i18n/translate';

/** The notification channels in plain words. */
const CHANNEL_LABELS: Readonly<Record<string, string>> = {
  webpush: msg('Push'),
  email: msg('Email'),
  webhook: msg('Webhook'),
  telegram: 'Telegram',
};

export function channelLabel(channel: string): string {
  return t(CHANNEL_LABELS[channel] ?? channel);
}
