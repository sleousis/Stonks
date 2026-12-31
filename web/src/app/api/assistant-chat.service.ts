import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  branchAssistantConversation,
  continueAssistantTurn,
  createAssistantConversation,
  getAssistantBranchImpact,
  getAssistantConversation,
  getAssistantConversationAway,
  getAssistantToolResult,
  holdAssistantQueueItem,
  listAssistantCreatedObjects,
  keepGoingAssistantTurn,
  listAssistantSuggestedOrderStatuses,
  markAssistantConversationSeen,
  refreshAssistantFigures,
  regenerateAssistantAnswer,
  saveAssistantAnswerToJournal,
  releaseAssistantQueue,
  releaseAssistantQueueItem,
  removeAssistantQueueItem,
  resumeAssistantTurn,
  retryAssistantTurn,
  returnAssistantQueue,
  sendAssistantMessage,
  setAssistantActiveVersion,
  setAssistantFeedback,
  setAssistantPresence,
  stopAssistantTurn,
  undoAssistantToolCall,
  updateAssistantConversation,
  updateAssistantQueueItem,
} from './generated/sdk/assistant.gen';
import type {
  ConversationDetailView,
  CreatedObjectView,
  FeedbackSet,
  JournalSave,
  MessageSend,
  AssistantResumeRequest,
  SuggestedOrderStatusView,
} from './generated/types.gen';

/**
 * The chat routes the transcript uses (spec 5.3). Sending returns at once
 * (202); the turn's events arrive on the conversation's event stream
 * (`assistant-stream.ts`). Only `stop` ever cancels a turn (spec D3).
 */
@Injectable({ providedIn: 'root' })
export class AssistantChatService {
  create(
    body: {
      title?: string;
      thinking?: boolean;
      model?: string | null;
      mode?: 'ask' | 'auto' | 'research' | null;
      temporary?: boolean;
    } = {},
  ) {
    return unwrap(createAssistantConversation({ body }));
  }

  /**
   * A page of a chat. `fresh`: as the server has it now or a failure, never the
   * copy the service worker keeps for reading offline. For every read that
   * corrects what is on screen.
   */
  detail(
    conversationId: string,
    query: { before_id?: number; limit?: number; focus_message_id?: number } = {},
    { fresh = false } = {},
  ): Promise<ConversationDetailView> {
    return unwrap(
      getAssistantConversation({
        path: { conversation_id: conversationId },
        query,
        ...(fresh ? { headers: { 'ngsw-bypass': 'true' } } : {}),
      }),
    );
  }

  /** Each suggested order's card status now, read while the chat is open (CHAT-GENUI-19). */
  suggestedStatuses(conversationId: string): Promise<SuggestedOrderStatusView[]> {
    return unwrap(
      listAssistantSuggestedOrderStatuses({
        path: { conversation_id: conversationId },
        headers: SILENT_HEADERS,
      }),
    );
  }

  send(conversationId: string, body: MessageSend) {
    return unwrap(sendAssistantMessage({ path: { conversation_id: conversationId }, body }));
  }

  stop(turnId: string) {
    return unwrap(stopAssistantTurn({ path: { turn_id: turnId } }));
  }

  retry(turnId: string, clientMessageId: string) {
    return unwrap(retryAssistantTurn({ path: { turn_id: turnId }, body: { clientMessageId } }));
  }

  continueTurn(turnId: string) {
    return unwrap(continueAssistantTurn({ path: { turn_id: turnId } }));
  }

  keepGoing(turnId: string) {
    return unwrap(keepGoingAssistantTurn({ path: { turn_id: turnId } }));
  }

  refresh(turnId: string) {
    return unwrap(refreshAssistantFigures({ path: { turn_id: turnId } }));
  }

  resume(turnId: string, body: AssistantResumeRequest) {
    return unwrap(resumeAssistantTurn({ path: { turn_id: turnId }, body }));
  }

  /** ``model``: another installed model for this one version (CHAT-MSG-9). */
  regenerate(
    messageId: number,
    clientMessageId: string,
    withdrawDraftIds: string[] = [],
    model?: string,
  ) {
    return unwrap(
      regenerateAssistantAnswer({
        path: { message_id: messageId },
        body: { clientMessageId, withdrawDraftIds, ...(model ? { model } : {}) },
      }),
    );
  }

  setActiveVersion(conversationId: string, messageId: number) {
    return unwrap(
      setAssistantActiveVersion({ path: { conversation_id: conversationId }, body: { messageId } }),
    );
  }

  branchImpact(conversationId: string, fromMessageId: number) {
    return unwrap(
      getAssistantBranchImpact({
        path: { conversation_id: conversationId },
        query: { from_message_id: fromMessageId },
      }),
    );
  }

  branchToNew(messageId: number) {
    return unwrap(branchAssistantConversation({ path: { message_id: messageId } }));
  }

  feedback(messageId: number, body: FeedbackSet) {
    return unwrap(setAssistantFeedback({ path: { message_id: messageId }, body }));
  }

  /** The whole answer as a journal note on a ticker or a playbook (CHAT-MSG-10). */
  saveToJournal(messageId: number, body: JournalSave) {
    return unwrap(
      saveAssistantAnswerToJournal({
        path: { message_id: messageId },
        body,
        headers: SILENT_HEADERS,
      }),
    );
  }

  toolResult(toolCallId: string) {
    return unwrap(getAssistantToolResult({ path: { tool_call_id: toolCallId } }));
  }

  /**
   * Your objects of one kind a chat created, each with the chat to link back
   * to (CHAT-TOOL-10). A background read: a failure is never toasted.
   */
  createdObjects(kind: CreatedObjectView['kind']) {
    return unwrap(listAssistantCreatedObjects({ query: { kind }, headers: SILENT_HEADERS }));
  }

  /** Undo a change the assistant made, by its inverse, once (CHAT-TOOL-9). */
  undoToolCall(conversationId: string, toolCallId: string) {
    return unwrap(
      undoAssistantToolCall({
        path: { conversation_id: conversationId, tool_call_id: toolCallId },
      }),
    );
  }

  /** What happened since you last saw the chat (CHAT-FAIL-25); null when nothing did. */
  away(conversationId: string) {
    return unwrap(getAssistantConversationAway({ path: { conversation_id: conversationId } }));
  }

  /** This tab came into sight or left it (CHAT-PHONE-10). */
  setPresence(clientId: string, visible: boolean) {
    return unwrap(setAssistantPresence({ body: { clientId, visible } }));
  }

  markSeen(conversationId: string, seq: number) {
    return unwrap(
      markAssistantConversationSeen({ path: { conversation_id: conversationId }, body: { seq } }),
    );
  }

  updateQueueItem(conversationId: string, itemId: string, text: string) {
    return unwrap(
      updateAssistantQueueItem({
        path: { conversation_id: conversationId, item_id: itemId },
        body: { text },
      }),
    );
  }

  removeQueueItem(conversationId: string, itemId: string) {
    return unwrap(
      removeAssistantQueueItem({ path: { conversation_id: conversationId, item_id: itemId } }),
    );
  }

  returnQueue(conversationId: string) {
    return unwrap(returnAssistantQueue({ path: { conversation_id: conversationId } }));
  }

  /** Hold a queued row while it is edited (CHAT-QUEUE-2); a lease on the server. */
  holdQueueItem(conversationId: string, itemId: string) {
    return unwrap(
      holdAssistantQueueItem({ path: { conversation_id: conversationId, item_id: itemId } }),
    );
  }

  releaseQueueItem(conversationId: string, itemId: string) {
    return unwrap(
      releaseAssistantQueueItem({ path: { conversation_id: conversationId, item_id: itemId } }),
    );
  }

  /** Chat settings the transcript owns (Thinking); the server echoes a conversation event. */
  updateSettings(
    conversationId: string,
    body: { thinking?: boolean; model?: string; clearModel?: boolean },
  ) {
    return unwrap(updateAssistantConversation({ path: { conversation_id: conversationId }, body }));
  }

  releaseQueue(conversationId: string) {
    return unwrap(releaseAssistantQueue({ path: { conversation_id: conversationId } }));
  }
}
