/**
 * The words of the Nth finished answer from the end, as plain text, for
 * Ctrl/Cmd+Shift+C and /copy N (CHAT-KEY-7). Only the answer's text parts
 * count: tool steps, buttons, the hidden heading and the model label are left
 * out. An answer still being written is skipped. Null when there is none.
 */
export function lastAnswerText(root: ParentNode, nth = 1): string | null {
  const answers = [...root.querySelectorAll<HTMLElement>('.msg[data-role="assistant"]')]
    .filter((a) => !a.querySelector('.answer[aria-busy="true"]'))
    .map(wordsOf)
    .filter((text) => text.length > 0);
  return answers[answers.length - nth] ?? null;
}

function wordsOf(answer: HTMLElement): string {
  return [...answer.querySelectorAll<HTMLElement>('app-markdown.text')]
    .map((part) => (part.innerText ?? part.textContent ?? '').trim())
    .filter((text) => text.length > 0)
    .join('\n\n');
}
