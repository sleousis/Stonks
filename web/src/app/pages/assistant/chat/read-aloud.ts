import { Injectable, signal } from '@angular/core';

import { plainText } from '../../../shared/markdown/marked-renderer';

const FENCE = /^\s*(`{3,}|~{3,})/;
const TABLE_RULE = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;

/**
 * The words of an answer worth hearing (CHAT-MSG-11): fenced code blocks and
 * tables are left out, and markdown marks (headings, bullets, quotes,
 * emphasis, link targets) never reach the voice.
 */
export function speakableText(markdown: string): string {
  const lines = markdown.replace(/\r\n?/g, '\n').split('\n');
  const out: string[] = [];
  let fence: string | null = null;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const open = FENCE.exec(line);
    if (fence !== null) {
      if (open && open[1][0] === fence[0] && open[1].length >= fence.length) fence = null;
      continue;
    }
    if (open) {
      fence = open[1];
      continue;
    }
    // A table: a row with pipes over a |---|---| rule, then every row with pipes.
    if (line.includes('|') && TABLE_RULE.test(lines[i + 1] ?? '')) {
      i += 1;
      while (i + 1 < lines.length && lines[i + 1].includes('|')) i += 1;
      continue;
    }
    out.push(
      line
        .replace(/^\s{0,3}#{1,6}\s+/, '')
        .replace(/^\s*>\s?/, '')
        .replace(/^\s*(?:[-*+]|\d+[.)])\s+/, ''),
    );
  }
  return plainText(out.join('\n'))
    .replace(/\n{2,}/g, '\n')
    .trim();
}

/** True when this browser can speak (speechSynthesis with utterances). */
export function canSpeak(): boolean {
  return (
    typeof globalThis !== 'undefined' &&
    'speechSynthesis' in globalThis &&
    typeof (globalThis as { SpeechSynthesisUtterance?: unknown }).SpeechSynthesisUtterance ===
      'function'
  );
}

/**
 * Read aloud through the browser's own speech synthesis (CHAT-MSG-11). One
 * answer speaks at a time: starting another stops the first. Nothing leaves
 * the device. ``speaking`` names the answer being read, for its Stop button.
 */
@Injectable({ providedIn: 'root' })
export class ReadAloud {
  readonly speaking = signal<string | null>(null);

  get available(): boolean {
    return canSpeak();
  }

  /** Speak an answer's words. False when there is nothing to say or no voice. */
  speak(key: string, markdown: string, lang?: string | null): boolean {
    if (!canSpeak()) return false;
    const text = speakableText(markdown);
    if (!text) return false;
    const synth = globalThis.speechSynthesis;
    synth.cancel();
    const u = new SpeechSynthesisUtterance(text);
    if (lang) u.lang = lang;
    const done = () => {
      if (this.speaking() === key) this.speaking.set(null);
    };
    u.onend = done;
    u.onerror = done;
    this.speaking.set(key);
    synth.speak(u);
    return true;
  }

  stop(): void {
    if (canSpeak()) globalThis.speechSynthesis.cancel();
    this.speaking.set(null);
  }
}
