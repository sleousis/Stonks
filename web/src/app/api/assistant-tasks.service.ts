import { Injectable } from '@angular/core';

import { unwrap } from './api-call';
import {
  changeAssistantTask,
  createAssistantTask,
  deleteAssistantTask,
  getAssistantTasks,
  listAssistantTaskRuns,
  pauseAssistantTasks,
  runAssistantTask,
} from './generated/sdk/assistant.gen';
import type { TaskWrite } from './models';

/** Your repeated questions for the assistant, and how their runs ended. */
@Injectable({ providedIn: 'root' })
export class AssistantTasksService {
  all() {
    return unwrap(getAssistantTasks());
  }

  create(body: TaskWrite) {
    return unwrap(createAssistantTask({ body }));
  }

  change(id: string, body: TaskWrite) {
    return unwrap(changeAssistantTask({ path: { task_id: id }, body }));
  }

  remove(id: string) {
    return unwrap(deleteAssistantTask({ path: { task_id: id } }));
  }

  /** The last runs, newest first. */
  runs(id: string) {
    return unwrap(listAssistantTaskRuns({ path: { task_id: id } }));
  }

  /** Ask it once now: the chat the answer comes in. */
  runNow(id: string) {
    return unwrap(runAssistantTask({ path: { task_id: id } }));
  }

  /** Hold every task and briefing, or go on from now. */
  pause(paused: boolean) {
    return unwrap(pauseAssistantTasks({ body: { paused } }));
  }
}
