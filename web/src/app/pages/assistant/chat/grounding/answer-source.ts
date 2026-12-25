import type { ChatMessage, ToolRow } from '../chat-state';
import { dayMonth } from '../message-time';
import { fallbackLabel } from '../tools/tool-row';
import { msg, t } from '../../../../core/i18n/translate';

const NOT_ADVICE = msg('Not financial advice.');

/**
 * The line under an answer that names a security or a strategy action
 * (REQ-UX-XAREA-6, console side): where its data came from and the day it
 * is as of, then that it is not advice. An answer on market or portfolio
 * data (its figures carry an as-of time) and an answer that suggested an
 * order get it. The tools read by the name on their row, never the key the
 * model calls. Small talk, a running answer and a failed one do not. When
 * the server already sent the not-advice notice, it is said once.
 */
export function answerSource(
  m: ChatMessage,
  tools: Record<string, ToolRow>,
  timeZone: string,
): string | null {
  if (m.streaming || m.error || m.ending === 'stopped') return null;
  const asOf = m.grounding?.asOf?.newest ?? null;
  const ordered =
    (m.outcome?.suggestedOrders ?? 0) > 0 ||
    m.parts.some((p) => p.kind === 'tools' && p.ids.some((id) => tools[id]?.orderIds.length));
  if (asOf === null && !ordered) return null;
  const said = m.notices.some((n) => n.kind === 'disclaimer');
  const parts: string[] = [];
  if (asOf !== null) {
    const names = new Set<string>();
    for (const f of m.grounding?.figures ?? []) if (f.source?.tool) names.add(f.source.tool);
    if (!names.size) for (const name of m.info?.tools ?? []) names.add(name);
    const rows = Object.values(tools);
    const words = [...names].map(
      (name) => rows.find((r) => r.name === name)?.meta?.label || fallbackLabel(name),
    );
    const day = dayMonth(asOf, timeZone);
    parts.push(
      names.size
        ? t('Source: Stonks data ({tools}), as of {day}.', { tools: words.join(', '), day })
        : t('Source: Stonks data, as of {day}.', { day }),
    );
  }
  if (!said) parts.push(t(NOT_ADVICE));
  return parts.length ? parts.join(' ') : null;
}
