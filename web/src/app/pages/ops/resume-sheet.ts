/**
 * The resume ticket moved to shared/ui (F8): the Halts page and the session
 * strip use one ticket for resuming a kill switch and clearing a breaker.
 * This module keeps the old import path working.
 */
export {
  PAPER_RESUME_REASON,
  ResumeSheet,
  type ChecksState,
  type RestartAction,
  type ResumeAnswer,
  type ResumeRequest,
} from '../../shared/ui/resume-sheet';
