import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type ElementRef,
  afterNextRender,
  effect,
  inject,
  input,
  output,
  viewChild,
} from '@angular/core';

import type { CaptchaProvider } from '../../api/account.service';

/** The script each provider serves; the server's CSP allows it only while it is on. */
const SCRIPTS: Record<Exclude<CaptchaProvider, 'none'>, { src: string; global: string }> = {
  turnstile: {
    src: 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit',
    global: 'turnstile',
  },
  hcaptcha: { src: 'https://js.hcaptcha.com/1/api.js?render=explicit', global: 'hcaptcha' },
};

interface CaptchaApi {
  render(el: HTMLElement, options: Record<string, unknown>): string | number;
  reset(id?: string | number): void;
}

/**
 * The person check, shown only when an admin turned a provider on
 * (`accounts.signup.captcha`, off by default). Emits the provider's token,
 * or null when it expires. Both providers take the same render options.
 */
@Component({
  selector: 'app-captcha-widget',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<div #box class="captcha"></div>`,
  styles: `
    .captcha {
      min-height: 65px;
    }
  `,
})
export class CaptchaWidget {
  readonly provider = input.required<CaptchaProvider>();
  readonly siteKey = input.required<string>();
  /** Bump to clear the widget after the server refused its token. */
  readonly reset = input(0);
  readonly token = output<string | null>();

  private readonly box = viewChild.required<ElementRef<HTMLElement>>('box');
  private widgetId: string | number | null = null;
  private api: CaptchaApi | null = null;

  constructor() {
    afterNextRender(() => void this.mount());
    effect(() => {
      if (this.reset() && this.api && this.widgetId !== null) this.api.reset(this.widgetId);
    });
    inject(DestroyRef).onDestroy(() => (this.api = null));
  }

  private async mount(): Promise<void> {
    const provider = this.provider();
    if (provider === 'none') return;
    const script = SCRIPTS[provider];
    this.api = await loadScript(script.src, script.global);
    if (!this.api) return;
    this.widgetId = this.api.render(this.box().nativeElement, {
      sitekey: this.siteKey(),
      callback: (t: string) => this.token.emit(t),
      'expired-callback': () => this.token.emit(null),
      'error-callback': () => this.token.emit(null),
    });
  }
}

function loadScript(src: string, global: string): Promise<CaptchaApi | null> {
  const w = window as unknown as Record<string, CaptchaApi | undefined>;
  if (w[global]) return Promise.resolve(w[global] ?? null);
  return new Promise((resolve) => {
    const el = document.createElement('script');
    el.src = src;
    el.async = true;
    el.onload = () => resolve(w[global] ?? null);
    el.onerror = () => resolve(null);
    document.head.appendChild(el);
  });
}
