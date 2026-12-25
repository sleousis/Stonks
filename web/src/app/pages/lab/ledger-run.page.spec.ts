import { starterText } from './ledger-run.page';

describe('starterText (REQ-LAB-ROLE-8)', () => {
  it('says who or what started a run in words', () => {
    expect(starterText('cli')).toBe('A command run on the server');
    expect(starterText('scheduler')).toBe('The scheduler');
    expect(starterText('assistant:sess_1')).toBe('The assistant');
    expect(starterText('worker:w1')).toBe('A lab worker');
    // a person the API could not name: their account is gone
    expect(starterText('user:u_gone')).toBe('A person whose account is gone');
    expect(starterText('something-new')).toBe('something-new');
  });
});
