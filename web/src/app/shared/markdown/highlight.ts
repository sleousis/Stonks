import hljs from 'highlight.js/lib/core';
import bash from 'highlight.js/lib/languages/bash';
import javascript from 'highlight.js/lib/languages/javascript';
import json from 'highlight.js/lib/languages/json';
import markdown from 'highlight.js/lib/languages/markdown';
import python from 'highlight.js/lib/languages/python';
import sql from 'highlight.js/lib/languages/sql';
import typescript from 'highlight.js/lib/languages/typescript';
import yaml from 'highlight.js/lib/languages/yaml';
import ini from 'highlight.js/lib/languages/ini';

hljs.registerLanguage('python', python);
hljs.registerLanguage('typescript', typescript);
hljs.registerLanguage('javascript', javascript);
hljs.registerLanguage('json', json);
hljs.registerLanguage('sql', sql);
hljs.registerLanguage('bash', bash);
hljs.registerLanguage('yaml', yaml);
// highlight.js has no separate TOML grammar: its ini grammar reads TOML.
hljs.registerLanguage('toml', ini);
hljs.registerLanguage('markdown', markdown);

const ALIASES: Record<string, string> = {
  py: 'python',
  ts: 'typescript',
  js: 'javascript',
  sh: 'bash',
  shell: 'bash',
  zsh: 'bash',
  console: 'bash',
  yml: 'yaml',
  md: 'markdown',
  ini: 'toml',
};

/** The registered grammar for a fence label, or null. */
export function languageOf(label: string): string | null {
  const key = label.trim().toLowerCase();
  const name = ALIASES[key] ?? key;
  return name && hljs.getLanguage(name) ? name : null;
}

/**
 * Highlighted HTML (class spans only) for a closed code block, or null when
 * the language is unknown or highlighting fails. Callers sanitize the result.
 */
export function highlight(code: string, label: string): string | null {
  const language = languageOf(label);
  if (!language) return null;
  try {
    return hljs.highlight(code, { language, ignoreIllegals: true }).value;
  } catch {
    return null;
  }
}
