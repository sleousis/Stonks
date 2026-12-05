import * as moved from '../../shared/ui/resume-sheet';
import { PAPER_RESUME_REASON, ResumeSheet } from './resume-sheet';

// The ticket itself is tested in shared/ui/resume-sheet.spec.ts.
describe('ops/resume-sheet', () => {
  it('re-exports the shared resume ticket', () => {
    expect(ResumeSheet).toBe(moved.ResumeSheet);
    expect(PAPER_RESUME_REASON).toBe(moved.PAPER_RESUME_REASON);
  });
});
