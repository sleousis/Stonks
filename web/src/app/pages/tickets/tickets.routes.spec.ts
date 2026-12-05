import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import ticketsRoutes from './tickets.routes';

@Component({ template: '' })
class Blank {}

describe('tickets routes', () => {
  it('land the old Approvals address on the Approvals tab of Orders (F36)', async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([
          { path: 'tickets', children: ticketsRoutes },
          { path: 'orders/approvals', component: Blank },
        ]),
      ],
    });
    const router = TestBed.inject(Router);
    await router.navigateByUrl('/tickets');
    expect(router.url).toBe('/orders/approvals');
    await router.navigateByUrl('/tickets?portfolio_id=pf_1');
    expect(router.url).toBe('/orders/approvals');
  });
});
