import { lastAnswerText } from './last-answer';

function transcript(html: string): HTMLElement {
  const root = document.createElement('div');
  root.innerHTML = html;
  return root;
}

const answer = (text: string, busy = false) => `
  <article class="msg" data-role="assistant">
    <app-message-answer>
      <h3 class="visually-hidden">Assistant said, 13:02</h3>
      <div class="answer" aria-busy="${busy}">
        <app-markdown class="text"><p>${text}</p></app-markdown>
        <app-tool-group><button>Looked up prices</button></app-tool-group>
      </div>
      <app-message-actions><div role="group"><button>Copy</button><button>More</button></div></app-message-actions>
      <span class="model">Local model</span>
    </app-message-answer>
  </article>`;

describe('lastAnswerText', () => {
  it('CHAT-KEY-7: copies only the words of the last answer, never its buttons or labels', () => {
    const root = transcript(
      `<article class="msg" data-role="user"><p>How is AAPL?</p></article>` +
        answer('First answer') +
        answer('AAPL is up 2%.'),
    );
    expect(lastAnswerText(root)).toBe('AAPL is up 2%.');
  });

  it('CHAT-KEY-7: an answer in several text parts is joined with blank lines', () => {
    const root = transcript(`
      <article class="msg" data-role="assistant"><div class="answer" aria-busy="false">
        <app-markdown class="text"><p>Part one.</p></app-markdown>
        <app-tool-group><button>Step</button></app-tool-group>
        <app-markdown class="text"><p>Part two.</p></app-markdown>
      </div></article>`);
    expect(lastAnswerText(root)).toBe('Part one.\n\nPart two.');
  });

  it('CHAT-KEY-7: an answer still being written is skipped for the last finished one', () => {
    const root = transcript(answer('Done answer') + answer('Half wri', true));
    expect(lastAnswerText(root)).toBe('Done answer');
  });

  it('CHAT-KEY-7: /copy N counts back from the last finished answer', () => {
    const root = transcript(answer('One') + answer('Two') + answer('Three'));
    expect(lastAnswerText(root, 2)).toBe('Two');
    expect(lastAnswerText(root, 4)).toBeNull();
  });

  it('CHAT-KEY-7: answers with no words, only steps, are skipped', () => {
    const root = transcript(
      answer('Words') +
        `<article class="msg" data-role="assistant"><div class="answer" aria-busy="false">
          <app-tool-group><button>Step</button></app-tool-group></div></article>`,
    );
    expect(lastAnswerText(root)).toBe('Words');
  });

  it('CHAT-KEY-7: no answer yet gives null', () => {
    expect(lastAnswerText(transcript(''))).toBeNull();
  });
});
