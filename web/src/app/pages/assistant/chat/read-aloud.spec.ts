import { TestBed } from '@angular/core/testing';

import { ReadAloud, speakableText } from './read-aloud';

class FakeUtterance {
  lang = '';
  onend: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(readonly text: string) {}
}

function fakeSpeech() {
  const spoken: FakeUtterance[] = [];
  const cancel = vi.fn();
  const g = globalThis as Record<string, unknown>;
  const before = { synth: g['speechSynthesis'], utter: g['SpeechSynthesisUtterance'] };
  Object.defineProperty(globalThis, 'speechSynthesis', {
    configurable: true,
    value: { speak: (u: FakeUtterance) => spoken.push(u), cancel },
  });
  Object.defineProperty(globalThis, 'SpeechSynthesisUtterance', {
    configurable: true,
    value: FakeUtterance,
  });
  const restore = () => {
    for (const [name, value] of [
      ['speechSynthesis', before.synth],
      ['SpeechSynthesisUtterance', before.utter],
    ] as const) {
      if (value === undefined) delete g[name];
      else Object.defineProperty(globalThis, name, { configurable: true, value });
    }
  };
  return { spoken, cancel, restore };
}

describe('speakableText', () => {
  it('CHAT-MSG-11: skips fenced code blocks and tables', () => {
    const md = [
      '## Growth',
      'Your **cash** is up.',
      '```python',
      'print("secret code")',
      '```',
      '| Ticker | Value |',
      '|---|---:|',
      '| AAPL.US | 1,234 |',
      '- Next, check [the report](/reports).',
      '> Quoted line',
      '~~~',
      'more code',
      '~~~',
      'Done.',
    ].join('\n');
    expect(speakableText(md)).toBe(
      'Growth\nYour cash is up.\nNext, check the report.\nQuoted line\nDone.',
    );
  });

  it('a table without outer pipes is skipped too', () => {
    expect(speakableText('Before\na | b\n--- | ---\n1 | 2\nAfter')).toBe('Before\nAfter');
  });

  it('an unclosed fence hides the rest, which is code', () => {
    expect(speakableText('Hi\n```\nx = 1')).toBe('Hi');
  });
});

describe('ReadAloud', () => {
  it('CHAT-MSG-11: speaks one answer at a time and can be stopped', () => {
    const fake = fakeSpeech();
    try {
      const reader = TestBed.inject(ReadAloud);
      expect(reader.available).toBe(true);
      expect(reader.speak('a1', 'Hello **there**', 'el')).toBe(true);
      expect(fake.spoken[0].text).toBe('Hello there');
      expect(fake.spoken[0].lang).toBe('el');
      expect(reader.speaking()).toBe('a1');
      reader.speak('a2', 'Second');
      expect(fake.cancel).toHaveBeenCalled();
      expect(reader.speaking()).toBe('a2');
      fake.spoken[0].onend?.(); // the first one ending never clears the second
      expect(reader.speaking()).toBe('a2');
      reader.stop();
      expect(reader.speaking()).toBeNull();
      expect(fake.cancel).toHaveBeenCalledTimes(3); // once per speak, once for Stop
    } finally {
      fake.restore();
    }
  });

  it('says nothing for an answer that is only code', () => {
    const fake = fakeSpeech();
    try {
      const reader = TestBed.inject(ReadAloud);
      expect(reader.speak('a1', '```\nx\n```')).toBe(false);
      expect(fake.spoken).toEqual([]);
    } finally {
      fake.restore();
    }
  });

  it('a browser without speech has no Read aloud', () => {
    const fake = fakeSpeech();
    delete (globalThis as Record<string, unknown>)['speechSynthesis'];
    try {
      const reader = TestBed.inject(ReadAloud);
      expect(reader.available).toBe(false);
      expect(reader.speak('a1', 'Hi')).toBe(false);
    } finally {
      fake.restore();
    }
  });
});
