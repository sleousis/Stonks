/**
 * The words of model switching and Thinking, keyed by requirement
 * (docs/requirements/assistant-chat.md sections 23 and 24). Specs assert
 * these keys instead of retyping the sentences. Model names are never
 * hard-coded: each comes from the model's catalog entry. Every word is in
 * the console language (REQ-QUAL-I18N-9); the fixed ones are getters so a
 * language switch applies at once.
 */
import { msg, t } from '../../../core/i18n/translate';
import { plural } from './copy';

const secs = (s: number) => Math.round(s);

export const MODEL_COPY = {
  // The strip (CHAT-MODEL-3, -4, -5, -25, -28)
  waitingOther: (loaded: string, ahead: number, seconds: number | null) =>
    seconds !== null
      ? t(
          'Waiting for the model: another chat is using {loaded}. Your switch starts after {ahead}, about {s} s',
          {
            loaded,
            ahead: plural(ahead, msg('{n} request'), msg('{n} requests')),
            s: secs(seconds),
          },
        )
      : t(
          'Waiting for the model: another chat is using {loaded}. Your switch starts after {ahead}',
          {
            loaded,
            ahead: plural(ahead, msg('{n} request'), msg('{n} requests')),
          },
        ),
  waiting: (to: string) => t('Waiting to switch to {to}', { to }),
  unloading: (from: string) => t('Unloading {from}', { from }),
  loading: (to: string) => t('Loading {to}', { to }),
  loadingScheduled: (to: string) => t('Loading {to} for a scheduled task', { to }),
  usually: (s: number) => t('(usually about {s} s)', { s: secs(s) }),
  get firstLoads() {
    return t('First loads on this server can take up to a minute');
  },
  get slow() {
    return t('Taking longer than usual');
  },
  warming: (to: string) => t('Warming up {to}', { to }),
  ready: (to: string) => t('{to} is ready', { to }),
  // Placement after a load (CHAT-MODEL-18)
  partial: (to: string) =>
    t('{to} is running partly on the processor, so answers will be slow', { to }),
  // Slow mode on a chat that opens on such a model (CHAT-FAIL-19)
  slowModePartial: (to: string) =>
    t('Slow mode: {to} is running partly on the processor, so answers will be slow', { to }),
  slowModeCpu: (to: string) =>
    t('Slow mode: {to} is running on the processor only, so answers will be slow', { to }),
  get slowModeNote() {
    return t('Answers get more time before they count as stuck');
  },
  get thinkingOff() {
    return t('Turn Thinking off');
  },
  // Ends (CHAT-MODEL-7, -12, -22, -24)
  get cancelled() {
    return t('Switch cancelled');
  },
  unreachable: (s: number) => t('The model server is not answering. Retrying in {s} s', { s }),
  interrupted: (to: string) => t('The switch to {to} was interrupted by a restart', { to }),
  awaySwitched: (to: string) => t('Switched to {to} while you were away', { to }),
  awayFailed: (to: string, why: string) => t('The switch to {to} failed: {why}', { to, why }),
  // Announcements, once per phase (CHAT-MODEL-32)
  announceStart: (to: string) => t('Switching to {to}', { to }),
  announceFailed: (why: string) => t('Model switch failed: {why}', { why }),
  // Buttons
  get cancelSwitch() {
    return t('Cancel switch');
  },
  get retryNow() {
    return t('Retry now');
  },
  get tryAgain() {
    return t('Try again');
  },
  get dismiss() {
    return t('Dismiss');
  },
  // The chip and the picker (CHAT-MODEL-9, -26, -29, -31)
  afterAnswer: (to: string) => t('{to} after this answer', { to }),
  get stopAndSwitch() {
    return t('Stop and switch');
  },
  get pickerTitle() {
    return t('Model for this chat');
  },
  othersUsing: (loaded: string, s: number | null) =>
    s !== null
      ? t('Another chat is using {loaded}. Switching adds about {s} s for both of you', {
          loaded,
          s: secs(s),
        })
      : t('Another chat is using {loaded}. Switching adds a load for both of you', { loaded }),
  noVision: (model: string, other: string | null) =>
    other
      ? t('{model} cannot read images. Remove the image or switch to {other}', { model, other })
      : t('{model} cannot read images. Remove the image to send', { model }),
  noResearch: (model: string) =>
    t('Research needs a model with a known training cutoff. {model} has none', { model }),
  get locked() {
    return t('Locked by your admin');
  },
  sendsWhenReady: (to: string) => t('Sends when {to} is ready', { to }),
  // Thinking (CHAT-THINK-3, -7, -9)
  get thinking() {
    return t('Thinking');
  },
  thinkingSlower: (s: number, model: string) =>
    t('Thinking makes answers slower: about {s} s before the answer starts with {model}', {
      s: secs(s),
      model,
    }),
  get thinkingNoHistory() {
    return t('Thinking can add 30 s or more');
  },
  thinkingUnsupported: (model: string) => t('{model} does not support thinking', { model }),
  get thinkingAdminOff() {
    return t('Thinking is turned off by your admin');
  },
  // Capability badges in the picker (CHAT-CONV-15)
  get badgeTools() {
    return t('Tools');
  },
  get badgeImages() {
    return t('Images');
  },
  get badgeThinking() {
    return t('Thinking');
  },
};

/** The short reason for "Model switch failed: ..." and the away line (CHAT-MODEL-24, -32). */
export function failureReason(code: string | null, error: string | null): string {
  switch (code) {
    case 'low_memory':
      return t('not enough free memory');
    case 'out_of_memory':
      return t('the server ran out of memory');
    case 'not_installed':
      return t('the model is not installed');
    case 'load_rejected':
      return t('the model could not load');
    case 'unreachable':
      return t('the model server is not answering');
    case 'stuck':
      return t('the model server is stuck');
    case 'paused':
      return t('switching is paused');
    case 'load_failed_recently':
      return t('the model failed to load a few minutes ago');
    case 'locked':
      return t('your admin set one model for all chats');
    default:
      return error ? error.charAt(0).toLowerCase() + error.slice(1) : t('an unknown error');
  }
}
