/** Shared widget styles: tabular figures, 44 px targets on touch, nothing wider than its column. */
export const WIDGET_STYLES = `
  :host {
    display: block;
    min-width: 0;
    max-width: 100%;
  }
  .num {
    font-family: var(--font-mono);
    font-size: calc(var(--mono-scale) * 1em);
    font-variant-numeric: tabular-nums;
  }
  .ghost {
    min-height: 32px;
    padding: 0 var(--space-3);
    border: 0;
    border-radius: var(--r-ctl);
    background: transparent;
    color: var(--accent);
    font: inherit;
    font-size: var(--text-sm);
    cursor: pointer;
  }
  .ghost:hover {
    background: var(--hover);
  }
  .ghost:focus-visible,
  a:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  @media (pointer: coarse) {
    .ghost {
      min-height: var(--touch-min);
    }
  }
`;
