import { codeCopy, toApiError } from './api-error';
import { errorCode, errorCodesReady, keepErrorCodes, loadErrorCodes } from './error-codes';
import { ERROR_CODES } from './error-codes.gen';
import { saysNextStep } from './next-step';

const problem = (status: number, body: Record<string, unknown>) =>
  toApiError({ title: 'x', status, ...body }, { status });

/** The list is a lazy chunk (docs/ui.md, Lighthouse budget): a failure can come first. */
describe('a failure before the list of error codes is here', () => {
  beforeEach(() => keepErrorCodes(null));
  afterEach(() => keepErrorCodes(ERROR_CODES));

  it('says in a plain sentence what to do, for every code', () => {
    for (const [code, info] of Object.entries(ERROR_CODES)) {
      for (const detail of ['something is wrong', code, undefined]) {
        const { message } = problem(info.status, { code, detail });
        expect(saysNextStep(message), `${code}: ${message}`).toBe(true);
        expect(message, code).not.toMatch(/[a-z]_[a-z]/);
      }
    }
  });

  it('never claims that nothing was changed when it cannot know', () => {
    // `timeout` may still finish: "try again" alone could send it twice.
    for (const detail of ['timeout', undefined, 'the server took too long']) {
      const { message } = problem(503, { code: 'timeout', detail });
      expect(message).not.toContain('Nothing was changed');
      expect(message).toContain('Reload the page to see where it stands, then try again.');
    }
  });

  it('asks for the list, so the next failure has its own words', async () => {
    expect(codeCopy('lake_busy')).toBeNull();
    problem(503, { code: 'lake_busy', detail: 'lake_busy' });
    await vi.waitFor(() => expect(errorCode('lake_busy')).toBeDefined());
    expect(problem(503, { code: 'lake_busy', detail: 'lake_busy' }).message).toBe(
      codeCopy('lake_busy'),
    );
  });
});

describe('loadErrorCodes', () => {
  beforeEach(() => keepErrorCodes(null));
  afterEach(() => keepErrorCodes(ERROR_CODES));

  it('fetches once for callers at the same time, and not again', async () => {
    const read = vi.fn(() => Promise.resolve({ ERROR_CODES }));
    await Promise.all([loadErrorCodes(read), loadErrorCodes(read)]);
    await loadErrorCodes(read);
    expect(read).toHaveBeenCalledTimes(1);
    expect(errorCodesReady()).toBe(true);
  });

  it('is quiet offline and tries again later', async () => {
    const offline = vi.fn(() => Promise.reject(new TypeError('Failed to fetch')));
    await expect(loadErrorCodes(offline)).resolves.toBeUndefined();
    expect(errorCode('lake_busy')).toBeUndefined();
    await loadErrorCodes(() => Promise.resolve({ ERROR_CODES }));
    expect(errorCode('lake_busy')).toBeDefined();
  });
});
