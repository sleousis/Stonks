import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import {
  ChartViewButtons,
  type ChartMove,
  type ChartViewState,
  MIN_BARS,
  moveRange,
  viewState,
} from './chart-view';

describe('moveRange (REQ-UX-A11Y-7)', () => {
  it('zooms in on the latest bar and back out to everything', () => {
    const closer = moveRange({ from: 0, to: 100 }, 101, 'in');
    expect(closer).toEqual({ from: 50, to: 100 });
    expect(moveRange(closer, 101, 'out')).toEqual({ from: 0, to: 100 });
  });

  it('zooms on the middle once the latest bar is off screen', () => {
    expect(moveRange({ from: 20, to: 60 }, 101, 'in')).toEqual({ from: 30, to: 50 });
  });

  it('never shows fewer bars than say something', () => {
    const r = moveRange({ from: 90, to: 100 }, 101, 'in');
    expect(r.to - r.from).toBe(MIN_BARS);
  });

  it('steps half a screen and stops at the edges of the data', () => {
    expect(moveRange({ from: 50, to: 100 }, 101, 'earlier')).toEqual({ from: 25, to: 75 });
    expect(moveRange({ from: 10, to: 60 }, 101, 'earlier')).toEqual({ from: 0, to: 50 });
    expect(moveRange({ from: 40, to: 90 }, 101, 'later')).toEqual({ from: 50, to: 100 });
  });

  it('shows all from anywhere', () => {
    expect(moveRange({ from: 40, to: 60 }, 101, 'all')).toEqual({ from: 0, to: 100 });
  });
});

describe('viewState', () => {
  it('offers only zoom in while everything shows', () => {
    expect(viewState({ from: -0.5, to: 100.5 }, 101)).toEqual({
      canZoomIn: true,
      canZoomOut: false,
      canGoEarlier: false,
      canGoLater: false,
    });
  });

  it('is null for a chart too short to zoom', () => {
    expect(viewState({ from: 0, to: 12 }, 13)).toBeNull();
    expect(viewState(null, 500)).toBeNull();
  });
});

@Component({
  imports: [ChartViewButtons],
  template: `<app-chart-view-buttons [state]="state()" (moved)="moves.push($event)" />`,
})
class Host {
  readonly state = signal<ChartViewState | null>(null);
  readonly moves: ChartMove[] = [];
}

describe('ChartViewButtons', () => {
  it('names every button and presses only the ones with somewhere to go', async () => {
    const fixture = TestBed.createComponent(Host);
    const root = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
    expect(root.querySelector('button')).toBeNull();

    fixture.componentInstance.state.set({
      canZoomIn: true,
      canZoomOut: true,
      canGoEarlier: true,
      canGoLater: false,
    });
    await fixture.whenStable();
    const buttons = [...root.querySelectorAll('button')];
    const name = (b: Element) => b.getAttribute('aria-label') ?? b.textContent?.trim();
    expect(buttons.map(name)).toEqual(['Earlier', 'Later', 'Zoom out', 'Zoom in', 'Show all']);
    expect(buttons[1].getAttribute('aria-disabled')).toBe('true');
    for (const b of buttons) b.click();
    expect(fixture.componentInstance.moves).toEqual(['earlier', 'out', 'in', 'all']);
  });
});
