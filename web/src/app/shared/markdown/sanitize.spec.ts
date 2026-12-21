import { MarkedMarkdownRenderer } from './marked-renderer';
import { safeHref, safeImageSrc, sanitize } from './sanitize';

/** At least 40 vectors: script, handlers, javascript: and data: URLs, SVG, srcdoc, CSS, entities, markdown forms. */
const XSS_CORPUS: string[] = [
  '<script>alert(1)</script>',
  '<SCRIPT SRC=//evil.example/x.js></SCRIPT>',
  '<img src=x onerror=alert(1)>',
  '<img src="/ok.png" onload="alert(1)">',
  '<svg onload=alert(1)>',
  '<svg><script>alert(1)</script></svg>',
  '<math><mtext><table><mglyph><style><img src=x onerror=alert(1)>',
  '<iframe src="javascript:alert(1)"></iframe>',
  '<iframe srcdoc="<script>alert(1)</script>"></iframe>',
  '<object data="javascript:alert(1)"></object>',
  '<embed src="javascript:alert(1)">',
  '<a href="javascript:alert(1)">x</a>',
  '<a href="JaVaScRiPt:alert(1)">x</a>',
  '<a href="&#106;avascript:alert(1)">x</a>',
  '<a href="java\tscript:alert(1)">x</a>',
  '<a href="data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==">x</a>',
  '<a href="vbscript:msgbox(1)">x</a>',
  '<div style="background:url(javascript:alert(1))">x</div>',
  '<style>*{background:url(//evil.example)}</style>',
  '<link rel=stylesheet href=//evil.example/x.css>',
  '<form action="javascript:alert(1)"><button>go</button></form>',
  '<input autofocus onfocus=alert(1)>',
  '<details open ontoggle=alert(1)>',
  '<body onload=alert(1)>',
  '<meta http-equiv="refresh" content="0;url=javascript:alert(1)">',
  '<base href="javascript:alert(1)//">',
  '<video><source onerror=alert(1)></video>',
  '<marquee onstart=alert(1)>x</marquee>',
  '<p data-x="1" onclick="alert(1)">x</p>',
  '<span class="x" onmouseover="alert(1)">x</span>',
  '[click](javascript:alert(1))',
  '[click](JAVASCRIPT:alert(1))',
  '[click](data:text/html,<script>alert(1)</script>)',
  '[click](vbscript:alert(1))',
  '[click](  javascript:alert(1)  )',
  '[click](//evil.example/path)',
  '![x](javascript:alert(1))',
  '![x](https://evil.example/track.png)',
  '![x](data:image/svg+xml;base64,PHN2ZyBvbmxvYWQ9YWxlcnQoMSk+)',
  '![x" onerror="alert(1)](/ok.png)',
  '[x](/ok "a\\" onmouseover=\\"alert(1)")',
  '`<script>alert(1)</script>`',
  '```html\n<script>alert(1)</script>\n```',
  '| a |\n|---|\n| <img src=x onerror=alert(1)> |',
  '&lt;script&gt;alert(1)&lt;/script&gt;',
  '<<script>script>alert(1)<</script>/script>',
  '<a href="https://ok.example" target="_self" onclick="alert(1)">x</a>',
  '<img src="blob:https://evil.example/x" onerror=alert(1)>',
  '<svg><a xlink:href="javascript:alert(1)"><text>x</text></a></svg>',
  '<noscript><p title="</noscript><img src=x onerror=alert(1)>">',
];

const BAD_TAGS = [
  'script',
  'svg',
  'math',
  'iframe',
  'object',
  'embed',
  'style',
  'link',
  'form',
  'input',
  'meta',
  'base',
  'video',
  'source',
  'body',
  'details',
  'marquee',
  'noscript',
];

function assertInert(root: HTMLElement, vector: string): void {
  for (const tag of BAD_TAGS) {
    expect(root.querySelector(tag), `${vector} left <${tag}>`).toBeNull();
  }
  for (const el of Array.from(root.querySelectorAll('*'))) {
    for (const attr of Array.from(el.attributes)) {
      expect(attr.name.startsWith('on'), `${vector} left ${attr.name}`).toBe(false);
      expect(['style', 'srcdoc', 'action', 'formaction'].includes(attr.name)).toBe(false);
      if (attr.name === 'href') expect(safeHref(attr.value), `${vector} href`).not.toBeNull();
      if (attr.name === 'src') expect(safeImageSrc(attr.value), `${vector} src`).not.toBeNull();
    }
  }
}

describe('sanitize (XSS corpus)', () => {
  it('has at least 40 vectors', () => {
    expect(XSS_CORPUS.length).toBeGreaterThanOrEqual(40);
  });

  it.each(XSS_CORPUS)('CHAT-SAFE-13: renders inert through blocks(): %s', (vector) => {
    const renderer = new MarkedMarkdownRenderer();
    for (const streaming of [false, true]) {
      const root = document.createElement('div');
      for (const block of renderer.blocks(vector, { streaming })) {
        const part = document.createElement('div');
        if (block.html !== undefined) part.innerHTML = block.html;
        if (block.code) part.textContent = block.code.text; // code renders as text
        for (const cell of [...(block.table?.head ?? []), ...(block.table?.rows.flat() ?? [])]) {
          part.insertAdjacentHTML('beforeend', cell.html);
        }
        root.append(part);
      }
      assertInert(root, vector);
    }
  });

  it.each(XSS_CORPUS)('CHAT-SAFE-13: sanitize() alone leaves nothing script-capable: %s', (v) => {
    const root = document.createElement('div');
    root.innerHTML = sanitize(v);
    assertInert(root, v);
  });

  it('CHAT-SAFE-14: links keep only https, http, mailto and in-app paths', () => {
    expect(safeHref('https://a.example/x')).toBe('https://a.example/x');
    expect(safeHref('http://a.example/')).toBe('http://a.example/');
    expect(safeHref('mailto:a@b.example')).toBe('mailto:a@b.example');
    expect(safeHref('/portfolios/pf_1')).toBe('/portfolios/pf_1');
    expect(safeHref('//evil.example')).toBeNull();
    expect(safeHref('ftp://a.example')).toBeNull();
    expect(safeHref('javascript:alert(1)')).toBeNull();
    expect(safeHref('tel:123')).toBeNull();
  });

  it('CHAT-SAFE-14: images keep only same-origin paths and blob sources', () => {
    expect(safeImageSrc('/api/assistant/attachments/a/content')).not.toBeNull();
    expect(safeImageSrc('blob:http://localhost/1')).not.toBeNull();
    expect(safeImageSrc('https://evil.example/x.png')).toBeNull();
    expect(safeImageSrc('data:image/png;base64,AAAA')).toBeNull();
    const root = document.createElement('div');
    root.innerHTML = sanitize('<p><img src="https://evil.example/x.png" alt="x"></p>');
    expect(root.querySelector('img')).toBeNull();
  });

  it('CHAT-SAFE-15: an image never calls the API by itself, only an attachment is read', () => {
    expect(safeImageSrc('/api/assistant/attachments/att_1/content')).not.toBeNull();
    expect(safeImageSrc('/api/auth/logout')).toBeNull();
    expect(safeImageSrc('/api/orders/drafts/od_1/approve')).toBeNull();
    expect(safeImageSrc('/x/../api/auth/logout')).toBeNull();
    expect(safeImageSrc('/API/auth/logout')).toBeNull();
    expect(safeImageSrc('/api/assistant/attachments/a/../../../auth/logout')).toBeNull();
    expect(safeImageSrc('/assets/chart.png')).toBe('/assets/chart.png');
    const root = document.createElement('div');
    root.innerHTML = sanitize('<p><img src="/api/auth/logout" alt="x"></p>');
    expect(root.querySelector('img')).toBeNull();
  });

  it('CHAT-SAFE-13: keeps highlight classes and drops any other class', () => {
    const root = document.createElement('div');
    root.innerHTML = sanitize('<span class="hljs-keyword evil">if</span><span class="x">y</span>');
    expect(root.querySelector('span')?.getAttribute('class')).toBe('hljs-keyword');
    expect(root.querySelectorAll('span')[1].hasAttribute('class')).toBe(false);
  });
});
