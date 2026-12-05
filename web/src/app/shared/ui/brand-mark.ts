import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

/**
 * The brand: "The Ticket" (owner decision, 2026-12-05). An order-ticket stub
 * with two side notches and the rising line cut clean through it. The
 * rising line alone is the loader and the empty-state mark. Cobalt on the
 * page (`--mark`), #4f61ff on ink (`--brand`), never brass.
 *
 * Source drawings: .impeccable/mocks/decision/logo-ticket*.svg in the
 * console-polish worktree; public/favicon.svg is the 16px drawing.
 */

/** The ticket stub on a 32 grid: 28 by 18 with a notch in each side. */
export const TICKET_PATH =
  'M5 7H27A3 3 0 0 1 30 10V13A3 3 0 0 0 30 19V22A3 3 0 0 1 27 25H5A3 3 0 0 1 2 22V19A3 3 0 0 0 2 13V10A3 3 0 0 1 5 7Z';
/** The rising line, cut through the ticket and drawn alone as the loader. */
export const RISING_LINE = 'M7.5 20 12.5 15 16.5 18.5 24.5 11';
/** The broken mark: the same line, its end dropping. */
export const BROKEN_LINE = 'M7.5 20 12.5 15 16.5 18.5 20.5 14.5 24.5 21';

/**
 * "Stonks" in Archivo Expanded 800 (width 112, tracking -0.035em) as
 * outlines, so the wordmark never waits for a font. Font units, y down,
 * baseline at 0. Made by web/scripts/brand-fonts.py.
 */
export const WORDMARK_PATH =
  'M403.8 12Q329.9 12 265.2 1.2Q200.5 -9.5 151.5 -35Q102.6 -60.5 74.8 -104.3Q47 -148 47 -213.5Q47 -216.4 47.1 -220.4Q47.2 -224.4 48 -227.7H233.9Q233.1 -224.2 232.9 -219.8Q232.7 -215.4 232.7 -211.3Q232.7 -180.3 252.3 -161.8Q271.9 -143.2 308 -135.3Q344.1 -127.4 391.7 -127.4Q414.2 -127.4 435.9 -129.1Q457.6 -130.9 476.5 -135.1Q495.4 -139.4 510 -146.6Q524.6 -153.7 532.8 -164.4Q541 -175.1 541 -189.6Q541 -212.3 520.9 -225.9Q500.8 -239.5 466.6 -248.5Q432.3 -257.5 389.7 -264.8Q347 -272.1 301.3 -281.4Q255.7 -290.6 213 -305.5Q170.4 -320.4 136.1 -343.8Q101.9 -367.2 81.8 -403.4Q61.7 -439.5 61.7 -491Q61.7 -545.6 86.9 -585Q112.1 -624.5 157.2 -649.8Q202.3 -675.1 262.5 -687.2Q322.7 -699.3 392.4 -699.3Q462.1 -699.3 521 -687Q579.8 -674.6 623.3 -649.3Q666.9 -623.9 691 -585.1Q715 -546.3 715.3 -493.5V-480.6H531.4V-488Q531.4 -510 516.1 -527Q500.7 -544.1 471.2 -554.2Q441.7 -564.3 399 -564.3Q351.5 -564.3 319.9 -557Q288.3 -549.8 272.8 -536.8Q257.3 -523.7 257.3 -507.4Q257.3 -486.3 277.4 -473.2Q297.5 -460.1 331.7 -451.7Q366 -443.3 408.7 -436.1Q451.3 -428.9 497 -419.9Q542.6 -410.8 585.3 -396.7Q628 -382.6 662.2 -359.5Q696.5 -336.4 716.5 -301.8Q736.6 -267.2 736.6 -217.2Q736.6 -135.2 693.6 -84.6Q650.5 -34 575.3 -11Q500.2 12 403.8 12Z' +
  'M1030.5 12Q972.1 12 932.3 -3.3Q892.5 -18.6 872.3 -52.4Q852.2 -86.1 852.2 -140.7V-405.2H766.8V-527.3H858.4L893.4 -682.9H1026.1V-527.3H1150V-405.2H1026.1V-177.6Q1026.1 -144.8 1039.4 -127.4Q1052.8 -110.1 1091.5 -110.1H1150V-5.6Q1136.4 -0.8 1114.6 3.3Q1092.8 7.5 1070.2 9.8Q1047.6 12 1030.5 12Z' +
  'M1502.5 12Q1406.1 12 1336 -18.4Q1265.9 -48.7 1227.8 -110Q1189.8 -171.2 1189.8 -263.8Q1189.8 -357 1227.8 -418Q1265.9 -479 1336 -509.2Q1406.1 -539.3 1502.5 -539.3Q1599.1 -539.3 1669.3 -509.2Q1739.4 -479 1777.4 -418Q1815.5 -357 1815.5 -263.8Q1815.5 -171.2 1777.4 -110Q1739.4 -48.7 1669.3 -18.4Q1599.1 12 1502.5 12Z' +
  'M1502.5 -110.1Q1548.8 -110.1 1578.9 -126.8Q1608.9 -143.5 1623.3 -174.7Q1637.7 -205.9 1637.7 -249.1V-278.1Q1637.7 -321.6 1623.3 -352.8Q1608.9 -384 1578.9 -400.6Q1548.8 -417.2 1502.5 -417.2Q1456.1 -417.2 1426.2 -400.6Q1396.3 -384 1381.9 -352.8Q1367.5 -321.6 1367.5 -278.1V-249.1Q1367.5 -205.9 1381.9 -174.7Q1396.3 -143.5 1426.2 -126.8Q1456.1 -110.1 1502.5 -110.1Z' +
  'M1883.6 0V-527.3H2025.7L2037.8 -445.9H2045.8Q2069.4 -478.1 2100.8 -498.7Q2132.1 -519.3 2169.1 -529.3Q2206.1 -539.3 2245.1 -539.3Q2311.6 -539.3 2356.7 -516.7Q2401.8 -494.1 2425.1 -448.6Q2448.4 -403 2448.4 -333.8V0H2274.3V-309.4Q2274.3 -333.8 2267.8 -352Q2261.3 -370.2 2249.1 -382.2Q2236.9 -394.2 2218.9 -400.2Q2200.9 -406.2 2177.6 -406.2Q2143.6 -406.2 2116.5 -391.5Q2089.4 -376.7 2073.4 -351.2Q2057.5 -325.6 2057.5 -292.3V0Z' +
  'M2538.6 0V-724.6H2712.5V-313.8L2920.5 -527.3H3129L2925.4 -317.6L3135.8 0H2934.4L2801 -209.6L2712.5 -136.7V0Z' +
  'M3398.6 12Q3343.1 12 3292.4 1.8Q3241.6 -8.4 3201.8 -28.7Q3161.9 -49 3138.7 -79.9Q3115.5 -110.9 3115.5 -153.1Q3115.5 -157 3115.7 -160.7Q3116 -164.5 3116.7 -168H3288.7Q3288.1 -165.4 3288 -162.8Q3287.9 -160.1 3287.9 -158.1Q3288.7 -136.7 3304.2 -123.3Q3319.8 -109.8 3345.1 -103.6Q3370.5 -97.4 3400 -97.4Q3423.9 -97.4 3450.1 -100.8Q3476.2 -104.1 3494.4 -114.2Q3512.7 -124.2 3512.7 -144.8Q3512.7 -166.4 3489.4 -176.6Q3466.1 -186.8 3427.3 -193Q3388.5 -199.1 3341.5 -207Q3301.7 -213.9 3264.1 -224.4Q3226.5 -234.8 3196.3 -252.5Q3166.1 -270.1 3148.1 -298.4Q3130.1 -326.8 3130.1 -369.3Q3130.1 -416.2 3151.5 -448.7Q3172.9 -481.1 3210.8 -501.2Q3248.6 -521.2 3298.7 -530.3Q3348.8 -539.4 3406 -539.4Q3457.2 -539.4 3504.2 -530.4Q3551.1 -521.5 3588.3 -503Q3625.4 -484.5 3646.9 -456Q3668.5 -427.6 3668.5 -389Q3668.5 -384.8 3668.4 -379.9Q3668.2 -375.1 3667.5 -372.9H3496.9V-379.7Q3496.9 -396.7 3483.7 -407.7Q3470.6 -418.6 3449.3 -424.3Q3428.1 -429.9 3402.8 -429.9Q3390.4 -429.9 3373 -428.5Q3355.6 -427 3339.3 -422.8Q3323 -418.5 3312.2 -410.5Q3301.4 -402.4 3301.4 -388.8Q3301.4 -371.9 3320 -363.1Q3338.7 -354.3 3369.6 -349.1Q3400.5 -343.9 3436.9 -337.8Q3479.4 -330.9 3523.1 -322.4Q3566.8 -313.8 3603.3 -297.1Q3639.8 -280.4 3662 -249.8Q3684.2 -219.2 3684.2 -167.9Q3684.2 -116.9 3662.4 -82Q3640.6 -47.1 3601.7 -26.5Q3562.9 -6 3510.9 3Q3458.8 12 3398.6 12Z';
/** The t crossbar's two ends, notched like the ticket's sides (font units). */
export const WORDMARK_NOTCHES: readonly (readonly [number, number])[] = [
  [767, -466],
  [1150, -466],
];

let nextId = 0;

export type BrandMarkMode = 'still' | 'line' | 'loading' | 'broken';

/**
 * The Ticket mark. `still` is the full ticket; `line` is the rising line
 * alone (the empty-state mark); `loading` draws the line over and over;
 * `broken` drops the line's end, in the loss colour, for an error.
 * Decorative: the state around it carries the words.
 *
 *   <app-brand-mark mode="loading" />
 */
@Component({
  selector: 'app-brand-mark',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[attr.data-mode]': 'mode()', 'aria-hidden': 'true' },
  template: `
    <svg viewBox="0 0 32 32" [attr.width]="size()" [attr.height]="size()" focusable="false">
      @if (mode() === 'still') {
        <mask [attr.id]="maskId" maskUnits="userSpaceOnUse" x="0" y="0" width="32" height="32">
          <rect width="32" height="32" fill="#fff" />
          <path class="cut" [attr.d]="rising" />
        </mask>
        <path class="ticket" [attr.d]="ticket" [attr.mask]="'url(#' + maskId + ')'" />
      } @else {
        @if (mode() === 'loading') {
          <path class="base" [attr.d]="rising" pathLength="100" />
        }
        <path class="line" [attr.d]="mode() === 'broken' ? broken : rising" pathLength="100" />
      }
    </svg>
  `,
  styles: `
    :host {
      display: inline-flex;
      flex: none;
      color: var(--mark);
    }
    :host([data-mode='broken']) {
      color: var(--down);
    }
    svg {
      overflow: visible;
    }
    .ticket {
      fill: currentColor;
    }
    .cut,
    .line,
    .base {
      fill: none;
      stroke-width: 3;
      stroke-linecap: round;
      stroke-linejoin: round;
    }
    .cut {
      stroke: #000;
    }
    .line,
    .base {
      stroke: currentColor;
    }
    .base {
      opacity: 0.18;
    }
    :host([data-mode='loading']) .line {
      stroke-dasharray: 100;
      animation: draw 1.6s var(--ease-out) infinite;
    }
    @keyframes draw {
      0% {
        stroke-dashoffset: 100;
      }
      55%,
      80% {
        stroke-dashoffset: 0;
        opacity: 1;
      }
      100% {
        stroke-dashoffset: 0;
        opacity: 0;
      }
    }
    @media (prefers-reduced-motion: reduce) {
      :host([data-mode='loading']) .line {
        animation: none;
        stroke-dasharray: none;
        opacity: 0.6;
      }
    }
  `,
})
export class BrandMark {
  readonly mode = input<BrandMarkMode>('still');
  readonly size = input(28);

  protected readonly maskId = `brand-mark-${++nextId}`;
  protected readonly ticket = TICKET_PATH;
  protected readonly rising = RISING_LINE;
  protected readonly broken = BROKEN_LINE;
}

/**
 * The lockup: the Ticket and the outlined wordmark, for the chrome bar, the
 * sign-in page and the landing page. The mark takes `--lockup-mark`
 * (default `--mark`), the word `--lockup-word` (default `--ink`). Give it a
 * `label` when nothing around it names the brand; it is decorative otherwise.
 *
 *   <app-brand-lockup [height]="20" />
 */
@Component({
  selector: 'app-brand-lockup',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    '[attr.role]': "label() ? 'img' : null",
    '[attr.aria-label]': 'label() || null',
    '[attr.aria-hidden]': "label() ? null : 'true'",
  },
  template: `
    <svg
      viewBox="2 8 144 24"
      [attr.height]="height()"
      [attr.width]="width()"
      focusable="false"
      aria-hidden="true"
    >
      <g transform="scale(1.25)">
        <mask [attr.id]="markId" maskUnits="userSpaceOnUse" x="0" y="0" width="32" height="32">
          <rect width="32" height="32" fill="#fff" />
          <path class="cut" [attr.d]="rising" />
        </mask>
        <path class="ticket" [attr.d]="ticket" [attr.mask]="'url(#' + markId + ')'" />
      </g>
      <g transform="translate(48 29.5) scale(0.0268) translate(-47 0)">
        <mask
          [attr.id]="wordId"
          maskUnits="userSpaceOnUse"
          x="0"
          y="-800"
          width="3800"
          height="900"
        >
          <rect x="0" y="-800" width="3800" height="900" fill="#fff" />
          @for (n of notches; track $index) {
            <circle [attr.cx]="n[0]" [attr.cy]="n[1]" r="38" fill="#000" />
          }
        </mask>
        <path class="word" [attr.d]="word" [attr.mask]="'url(#' + wordId + ')'" />
      </g>
    </svg>
  `,
  styles: `
    :host {
      display: inline-flex;
      flex: none;
    }
    .ticket {
      fill: var(--lockup-mark, var(--mark));
    }
    .word {
      fill: var(--lockup-word, var(--ink));
    }
    .cut {
      fill: none;
      stroke: #000;
      stroke-width: 3;
      stroke-linecap: round;
      stroke-linejoin: round;
    }
  `,
})
export class BrandLockup {
  /** Rendered height in px; the width follows (6 to 1). */
  readonly height = input(20);
  /** The accessible name, when nothing around the lockup gives one. */
  readonly label = input('');

  protected readonly width = computed(() => this.height() * 6);
  protected readonly markId = `brand-lockup-mark-${++nextId}`;
  protected readonly wordId = `brand-lockup-word-${nextId}`;
  protected readonly ticket = TICKET_PATH;
  protected readonly rising = RISING_LINE;
  protected readonly word = WORDMARK_PATH;
  protected readonly notches = WORDMARK_NOTCHES;
}
