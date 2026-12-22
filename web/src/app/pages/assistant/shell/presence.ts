/**
 * Tells the server when this tab comes into sight or leaves it, so a turn
 * that ends while no tab is in sight can send the answer-ready notice the
 * person turned on (CHAT-PHONE-10). Nothing is sent about what is on
 * screen, only "visible" or "hidden" for a random id of this tab. A send
 * that fails is dropped: the server then treats an open chat as watched,
 * so the worst case is a missing notice, never an unwanted one.
 */
export class PresenceReporter {
  readonly clientId = newClientId();
  private last: boolean | null = null;
  private readonly onChange = () => this.report(this.doc?.visibilityState === 'visible');
  private readonly onHide = () => this.report(false);

  constructor(
    private readonly send: (clientId: string, visible: boolean) => Promise<unknown>,
    private readonly doc: Document | null = typeof document === 'undefined' ? null : document,
    private readonly win: Window | null = typeof window === 'undefined' ? null : window,
  ) {}

  attach(): void {
    this.doc?.addEventListener('visibilitychange', this.onChange);
    this.win?.addEventListener('pagehide', this.onHide);
    this.onChange();
  }

  detach(): void {
    this.doc?.removeEventListener('visibilitychange', this.onChange);
    this.win?.removeEventListener('pagehide', this.onHide);
    if (this.last) this.report(false);
  }

  private report(visible: boolean): void {
    if (this.last === visible) return;
    this.last = visible;
    try {
      void this.send(this.clientId, visible).catch(() => undefined);
    } catch {
      // A missing notice is the worst case; the page carries on.
    }
  }
}

function newClientId(): string {
  const c = globalThis.crypto;
  if (c?.randomUUID) return c.randomUUID().replace(/-/g, '');
  return `t${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
}
