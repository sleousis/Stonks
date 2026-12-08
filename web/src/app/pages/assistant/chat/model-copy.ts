/**
 * The words of model switching and Thinking, keyed by requirement
 * (docs/requirements/assistant-chat.md sections 23 and 24). Specs assert
 * these keys instead of retyping the sentences. Model names are never
 * hard-coded: each comes from the model's catalog entry.
 */
import { plural } from './copy';

export const MODEL_COPY = {
  // The strip (CHAT-MODEL-3, -4, -5, -25, -28)
  waitingOther: (loaded: string, ahead: number, seconds: number | null) =>
    `Waiting for the model: another chat is using ${loaded}. Your switch starts after ${plural(
      ahead,
      'request',
      'requests',
    )}${seconds !== null ? `, about ${Math.round(seconds)} s` : ''}`,
  waiting: (to: string) => `Waiting to switch to ${to}`,
  unloading: (from: string) => `Unloading ${from}`,
  loading: (to: string) => `Loading ${to}`,
  loadingScheduled: (to: string) => `Loading ${to} for a scheduled task`,
  usually: (s: number) => `(usually about ${Math.round(s)} s)`,
  firstLoads: 'First loads on this server can take up to a minute',
  slow: 'Taking longer than usual',
  warming: (to: string) => `Warming up ${to}`,
  ready: (to: string) => `${to} is ready`,
  // Placement after a load (CHAT-MODEL-18)
  partial: (to: string) => `${to} is running partly on the processor, so answers will be slow`,
  // Ends (CHAT-MODEL-7, -12, -22, -24)
  cancelled: 'Switch cancelled',
  unreachable: (s: number) => `The model server is not answering. Retrying in ${s} s`,
  interrupted: (to: string) => `The switch to ${to} was interrupted by a restart`,
  awaySwitched: (to: string) => `Switched to ${to} while you were away`,
  awayFailed: (to: string, why: string) => `The switch to ${to} failed: ${why}`,
  // Announcements, once per phase (CHAT-MODEL-32)
  announceStart: (to: string) => `Switching to ${to}`,
  announceFailed: (why: string) => `Model switch failed: ${why}`,
  // Buttons
  cancelSwitch: 'Cancel switch',
  retryNow: 'Retry now',
  tryAgain: 'Try again',
  dismiss: 'Dismiss',
  // The chip and the picker (CHAT-MODEL-9, -26, -29, -31)
  afterAnswer: (to: string) => `${to} after this answer`,
  stopAndSwitch: 'Stop and switch',
  pickerTitle: 'Model for this chat',
  othersUsing: (loaded: string, s: number | null) =>
    `Another chat is using ${loaded}. Switching adds ${
      s !== null ? `about ${Math.round(s)} s` : 'a load'
    } for both of you`,
  noVision: (model: string, other: string | null) =>
    other
      ? `${model} cannot read images. Remove the image or switch to ${other}`
      : `${model} cannot read images. Remove the image to send`,
  noResearch: (model: string) =>
    `Research needs a model with a known training cutoff. ${model} has none`,
  locked: 'Locked by your admin',
  sendsWhenReady: (to: string) => `Sends when ${to} is ready`,
  // Thinking (CHAT-THINK-3, -7, -9)
  thinking: 'Thinking',
  thinkingSlower: (s: number, model: string) =>
    `Thinking makes answers slower: about ${Math.round(s)} s before the answer starts with ${model}`,
  thinkingNoHistory: 'Thinking can add 30 s or more',
  thinkingUnsupported: (model: string) => `${model} does not support thinking`,
  thinkingAdminOff: 'Thinking is turned off by your admin',
} as const;

/** The short reason for "Model switch failed: ..." and the away line (CHAT-MODEL-24, -32). */
export function failureReason(code: string | null, error: string | null): string {
  switch (code) {
    case 'low_memory':
      return 'not enough free memory';
    case 'out_of_memory':
      return 'the server ran out of memory';
    case 'not_installed':
      return 'the model is not installed';
    case 'load_rejected':
      return 'the model could not load';
    case 'unreachable':
      return 'the model server is not answering';
    case 'stuck':
      return 'the model server is stuck';
    case 'paused':
      return 'switching is paused';
    case 'load_failed_recently':
      return 'the model failed to load a few minutes ago';
    case 'locked':
      return 'your admin set one model for all chats';
    default:
      return error ? error.charAt(0).toLowerCase() + error.slice(1) : 'an unknown error';
  }
}
