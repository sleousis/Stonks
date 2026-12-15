import DOMPurify, { type Config } from 'dompurify';

/** Tags an answer may contain (spec 9.1). Everything else is dropped. */
export const ALLOWED_TAGS = [
  'p',
  'br',
  'strong',
  'em',
  'del',
  'code',
  'pre',
  'span',
  'a',
  'ul',
  'ol',
  'li',
  'blockquote',
  'h1',
  'h2',
  'h3',
  'h4',
  'h5',
  'h6',
  'hr',
  'img',
  'sup',
];
export const ALLOWED_ATTR = ['href', 'title', 'alt', 'src', 'class'];

const CLASS_OK = /^(hljs|hljs-[\w-]+|language-[\w-]+|md-[\w-]+)$/;
const SCHEMES = new Set(['https:', 'http:', 'mailto:']);

/** In-app path: one leading slash, never a protocol-relative "//host". */
export function isAppPath(href: string): boolean {
  return href.startsWith('/') && !href.startsWith('//') && !href.startsWith('/\\');
}

/** An href an answer may keep: https, http, mailto or an in-app path (CHAT-SAFE-14). */
export function safeHref(raw: string | null): string | null {
  if (raw === null) return null;
  const href = raw.trim();
  if (!href) return null;
  if (isAppPath(href)) return href;
  try {
    const url = new URL(href);
    return SCHEMES.has(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

/** The one API read an answer image may make: the person's own attachment. */
const ATTACHMENT_CONTENT = /^\/api\/assistant\/attachments\/[\w-]+\/content$/;

/**
 * An image source an answer may keep: same-origin paths and blob: only
 * (CHAT-SAFE-14). An image loads by itself, so a same-origin path that
 * reaches the API is dropped unless it reads an attachment: model output
 * never calls the API on its own (CHAT-SAFE-15).
 */
export function safeImageSrc(raw: string | null): string | null {
  if (raw === null) return null;
  const src = raw.trim();
  if (src.startsWith('blob:')) return src;
  if (!isAppPath(src)) return null;
  let path: string;
  try {
    path = new URL(src, 'http://app.invalid').pathname.toLowerCase();
  } catch {
    return null;
  }
  if (path === '/api' || path.startsWith('/api/')) {
    return ATTACHMENT_CONTENT.test(path) ? src : null;
  }
  return src;
}

function purifier(): ReturnType<typeof DOMPurify> | null {
  if (typeof window === 'undefined') return null;
  const purify = DOMPurify(window);
  purify.addHook('uponSanitizeAttribute', (_node, data) => {
    if (data.attrName === 'class') {
      const kept = data.attrValue.split(/\s+/).filter((c) => CLASS_OK.test(c));
      if (kept.length) data.attrValue = kept.join(' ');
      else data.keepAttr = false;
    }
  });
  purify.addHook('afterSanitizeAttributes', (node) => {
    const el = node as Element;
    if (el.tagName === 'A') {
      const href = safeHref(el.getAttribute('href'));
      if (href === null) {
        el.removeAttribute('href');
      } else {
        el.setAttribute('href', href);
        if (!isAppPath(href)) {
          el.setAttribute('target', '_blank');
          el.setAttribute('rel', 'noopener noreferrer');
        }
      }
    } else if (el.tagName === 'IMG') {
      const src = safeImageSrc(el.getAttribute('src'));
      if (src === null) el.remove();
    }
  });
  return purify;
}

let instance: ReturnType<typeof DOMPurify> | null | undefined;

const CONFIG: Config = {
  ALLOWED_TAGS,
  ALLOWED_ATTR,
  ALLOW_DATA_ATTR: false,
  ALLOW_ARIA_ATTR: false,
  ALLOW_UNKNOWN_PROTOCOLS: false,
  KEEP_CONTENT: true,
  RETURN_TRUSTED_TYPE: false,
};

/**
 * DOMPurify with the strict answer allowlist (CHAT-SAFE-13). The result still
 * binds through `[innerHTML]`, so Angular's sanitizer runs second. With no
 * DOM (never in the console) everything is escaped instead.
 */
export function sanitize(html: string): string {
  if (instance === undefined) instance = purifier();
  if (!instance) return escapeHtml(html);
  return instance.sanitize(html, CONFIG) as string;
}

export function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}
