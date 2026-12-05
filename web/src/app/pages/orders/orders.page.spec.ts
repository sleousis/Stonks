import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { tick } from '../../../testing/http';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { OrdersPage } from './orders.page';
import routes, { approvalsTab } from './orders.routes';

@Component({ template: '' })
class Blank {}

describe('OrdersPage', () => {
  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        {
          provide: PortfolioContextService,
          useValue: { state: () => 'ready', noBook: () => false },
        },
        provideRouter([
          {
            path: 'orders',
            component: OrdersPage,
            children: [
              { path: '', component: Blank, canActivate: [approvalsTab] },
              { path: 'approvals', component: Blank },
              { path: 'new', component: Blank },
              { path: 'fills', component: Blank },
              { path: 'ticks', component: Blank },
              { path: 'rebalance', component: Blank },
            ],
          },
        ]),
      ],
    });
  });

  async function at(url: string): Promise<HTMLElement> {
    const fixture = TestBed.createComponent(OrdersPage);
    await TestBed.inject(Router).navigateByUrl(url);
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  const headerLinks = (el: HTMLElement) =>
    [...el.querySelector('app-page-header')!.querySelectorAll<HTMLAnchorElement>('a.btn')].map(
      (a) => ({
        text: a.textContent?.trim(),
        href: a.getAttribute('href'),
        primary: a.classList.contains('btn-primary'),
      }),
    );

  it('has four view tabs, Approvals among them, and no Drafts tab (F36, F9)', async () => {
    const el = await at('/orders');
    const nav = el.querySelector('nav.tabs')!;
    const tabs = [...nav.querySelectorAll('a')].map((a) => [
      a.textContent?.trim(),
      a.getAttribute('href'),
    ]);
    expect(tabs).toEqual([
      ['Orders', '/orders'],
      ['Approvals', '/orders/approvals'],
      ['Fills', '/orders/fills'],
      ['Trading runs', '/orders/ticks'],
    ]);
    const drafts = routes[0].children?.find((r) => r.path === 'drafts');
    expect(drafts?.redirectTo).toBe('/orders?tab=approvals');
    // Trading runs and the rebalance planner keep their addresses.
    expect(routes[0].children?.map((r) => r.path)).toEqual(
      expect.arrayContaining(['approvals', 'new', 'rebalance', 'ticks', 'ticks/:id']),
    );
  });

  it('puts New order (primary) and Rebalance in the header, never in the tabs', async () => {
    const el = await at('/orders');
    expect(headerLinks(el)).toEqual([
      { text: 'New order', href: '/orders/new', primary: true },
      { text: 'Rebalance', href: '/orders/rebalance', primary: false },
    ]);
    expect(el.textContent).not.toContain('Run tick');
  });

  it('opens New order and Rebalance as sub-pages with a way back', async () => {
    for (const [url, title] of [
      ['/orders/new', 'New order'],
      ['/orders/rebalance', 'Rebalance'],
    ]) {
      const el = await at(url);
      expect(el.querySelector('h1')?.textContent).toContain(title);
      expect(headerLinks(el).map((l) => l.text)).toEqual([]);
      const back = el.querySelector<HTMLAnchorElement>('app-page-header a.back');
      expect(back?.getAttribute('href')).toBe('/orders');
      expect(el.querySelector('nav.tabs')).toBeNull();
    }
  });

  it('shows each CSV on its own view only (F36)', async () => {
    let el = await at('/orders');
    expect(el.textContent).toContain('Orders CSV');
    expect(el.textContent).not.toContain('Fills CSV');
    el = await at('/orders/fills');
    expect(el.textContent).not.toContain('Orders CSV');
    expect(el.textContent).toContain('Fills CSV');
    el = await at('/orders/ticks');
    expect(el.textContent).not.toContain('CSV');
    el = await at('/orders/new');
    expect(el.textContent).not.toContain('CSV');
  });

  it('marks Trading runs as the current tab on the runs list', async () => {
    const el = await at('/orders/ticks');
    const current = el.querySelector('nav.tabs a[aria-current="page"]');
    expect(current?.textContent?.trim()).toBe('Trading runs');
  });

  it('lands the old Approvals address on the Approvals tab', async () => {
    await at('/orders?tab=approvals');
    expect(TestBed.inject(Router).url).toBe('/orders/approvals');
    const el = await at('/orders/approvals');
    const current = el.querySelector('nav.tabs a[aria-current="page"]');
    expect(current?.textContent?.trim()).toBe('Approvals');
    expect(el.querySelector('h1')?.textContent).toContain('Orders');
  });
});
