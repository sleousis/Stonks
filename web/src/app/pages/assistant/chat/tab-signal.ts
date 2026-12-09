import { COPY } from './copy';

/**
 * The tab title says when an answer is ready or needs you while the tab is
 * hidden (spec 4.8, C-LIVE-7, C-LIVE-8). The prefix goes when the tab shows.
 */
export class TabSignal {
  private prefix: string | null = null;
  private wasRunning = false;
  private readonly onVisible = () => {
    if (document.visibilityState === 'visible') this.clear();
  };

  constructor(
    private readonly doc: Document | null = typeof document === 'undefined' ? null : document,
  ) {
    this.doc?.addEventListener('visibilitychange', this.onVisible);
  }

  /** Called on every state change with the run and waiting flags. */
  update(running: boolean, waiting: boolean): void {
    const ended = this.wasRunning && !running;
    this.wasRunning = running;
    if (!this.doc || this.doc.visibilityState !== 'hidden') return;
    if (waiting) this.set(COPY['C-LIVE-8']);
    else if (ended) this.set(COPY['C-LIVE-7']);
  }

  private set(prefix: string): void {
    if (!this.doc) return;
    const base = this.strip(this.doc.title);
    this.prefix = prefix;
    this.doc.title = `${prefix} ${base}`;
  }

  private strip(title: string): string {
    return this.prefix && title.startsWith(`${this.prefix} `)
      ? title.slice(this.prefix.length + 1)
      : title;
  }

  clear(): void {
    if (!this.doc || !this.prefix) return;
    this.doc.title = this.strip(this.doc.title);
    this.prefix = null;
  }

  dispose(): void {
    this.clear();
    this.doc?.removeEventListener('visibilitychange', this.onVisible);
  }
}
