import {
  COMMANDS,
  ChatCommandBus,
  findCommand,
  matchScore,
  mentionToken,
  paletteRows,
  parseCommand,
  slashToken,
} from './commands';

const skill = (name: string) => ({
  id: name,
  name,
  description: `${name} skill`,
  builtin: true,
  argumentHint: '<ticker>',
});

describe('slash commands (spec 5.7)', () => {
  it('lists every command of the spec once, with its aliases', () => {
    expect(COMMANDS.map((c) => c.name)).toEqual([
      'new',
      'rewind',
      'compact',
      'context',
      'model',
      'think',
      'mode',
      'plan',
      'tools',
      'skills',
      'btw',
      'remember',
      'copy',
      'export',
      'rename',
      'history',
      'usage',
      'help',
    ]);
    expect(findCommand('clear')?.id).toBe('new');
    expect(findCommand('undo')?.id).toBe('rewind');
    expect(findCommand('shortcuts')?.id).toBe('help');
    expect(findCommand('nope')).toBeNull();
  });

  it('CHAT-MEM-12: /remember runs on the page and takes the note', () => {
    const c = findCommand('remember')!;
    expect(c.scope).toBe('page');
    expect(c.argHint).toBe('note');
    expect(parseCommand('/remember I hold EUR.')).toEqual({ name: 'remember', arg: 'I hold EUR.' });
  });

  it('matches from the start or a word start, ignoring "-", "_" and ":"', () => {
    expect(matchScore('expo', 'export')).toBe(2);
    expect(matchScore('dir', 'add-dir')).toBe(1);
    expect(matchScore('adddir', 'add-dir')).toBe(3);
    expect(matchScore('add_d', 'add-dir')).toBe(2);
    expect(matchScore('xyz', 'export')).toBe(0);
  });

  it('"/expo" gives /export first, a typo gives no row, and an alias finds its command', () => {
    expect(paletteRows('expo', [])[0].name).toBe('export');
    expect(paletteRows('exprot', [])).toEqual([]);
    expect(paletteRows('clear', [])[0].name).toBe('new');
  });

  it('skills follow commands in their own group, with argument hints', () => {
    const rows = paletteRows('', [skill('earnings-review')]);
    expect(rows.at(-1)).toMatchObject({
      group: 'skills',
      name: 'earnings-review',
      argHint: '<ticker>',
    });
    expect(paletteRows('review', [skill('earnings-review')])[0].group).toBe('skills');
  });

  it('parses a whole command with its argument', () => {
    expect(parseCommand('/mode research')).toEqual({ name: 'mode', arg: 'research' });
    expect(parseCommand('/copy')).toEqual({ name: 'copy', arg: '' });
    expect(parseCommand('hello /mode')).toBeNull();
  });

  it('finds the "/" and "@" token at the caret, at the start or after a space', () => {
    expect(slashToken('/exp', 4)).toEqual({ start: 0, query: 'exp' });
    expect(slashToken('see /mo', 7)).toEqual({ start: 4, query: 'mo' });
    expect(slashToken('a/b', 3)).toBeNull();
    expect(mentionToken('check @AAP', 10)).toEqual({ start: 6, query: 'AAP' });
    expect(mentionToken('me@mail', 7)).toBeNull();
  });

  it('the bus hands a command to the first listener that takes it', () => {
    const bus = new ChatCommandBus();
    const page = vi.fn(() => false);
    const composer = vi.fn(() => true);
    const off = bus.listen(page);
    bus.listen(composer);
    expect(bus.run({ id: 'think', arg: '' })).toBe(true);
    expect(page).toHaveBeenCalled();
    off();
    bus.run({ id: 'mode', arg: '' });
    expect(page).toHaveBeenCalledTimes(1);
  });
});
