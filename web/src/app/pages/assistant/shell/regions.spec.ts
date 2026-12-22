import { REGIONS, nextRegion } from './regions';

function page(): HTMLElement {
  const root = document.createElement('div');
  root.innerHTML = `
    <aside data-region="list"><input id="search" /></aside>
    <header data-region="header"><h2>Title</h2></header>
    <div data-region="transcript"><article class="msg" tabindex="-1">Hi</article></div>
    <div data-region="model-switch"><button>Switch</button></div>
    <div data-region="composer"><textarea id="box"></textarea></div>
  `;
  document.body.appendChild(root);
  return root;
}

describe('nextRegion', () => {
  const shown = () => true;

  it('CHAT-KEY-9: F6 walks the list, the header, the transcript and the composer, then wraps', () => {
    const root = page();
    const order: string[] = [];
    let active: Element | null = root.querySelector('#search');
    for (let i = 0; i < 4; i++) {
      const target = nextRegion(root, active, 1, shown)!;
      order.push(target.closest('[data-region]')!.getAttribute('data-region')!);
      active = target;
    }
    expect(order).toEqual(['header', 'transcript', 'composer', 'list']);
    expect(REGIONS).toEqual(['list', 'header', 'transcript', 'composer']);
    root.remove();
  });

  it('CHAT-KEY-9: Shift+F6 walks back, and the composer region focuses its text box', () => {
    const root = page();
    const back = nextRegion(root, root.querySelector('#search'), -1, shown)!;
    expect(back.id).toBe('box');
    const fromBox = nextRegion(root, back, -1, shown)!;
    expect(fromBox.getAttribute('data-region')).toBe('transcript');
    expect(fromBox.getAttribute('tabindex')).toBe('-1');
    root.remove();
  });

  it('CHAT-KEY-9: other marked parts such as the model switch strip are never a stop', () => {
    const root = page();
    const from = root.querySelector<HTMLElement>('[data-region="transcript"] article')!;
    expect(nextRegion(root, from, 1, shown)!.id).toBe('box');
    root.remove();
  });

  it('CHAT-KEY-9: hidden regions are skipped, as the list is on a phone chat screen', () => {
    const root = page();
    const visible = (el: HTMLElement) => el.getAttribute('data-region') !== 'list';
    const box = root.querySelector('#box');
    expect(nextRegion(root, box, 1, visible)!.getAttribute('data-region')).toBe('header');
    root.remove();
  });

  it('CHAT-KEY-9: with focus outside every region F6 starts at the first one', () => {
    const root = page();
    expect(nextRegion(root, document.body, 1, shown)!.getAttribute('data-region')).toBe('list');
    expect(nextRegion(root, document.body, -1, shown)!.id).toBe('box');
    root.remove();
  });
});
