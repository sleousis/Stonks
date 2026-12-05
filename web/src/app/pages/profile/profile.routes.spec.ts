import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import profileRoutes from './profile.routes';

@Component({ template: '' })
class Stub {}

describe('profile routes', () => {
  beforeEach(() => {
    const live = profileRoutes.find((r) => r.path === 'live/:id')!;
    TestBed.configureTestingModule({
      providers: [
        provideRouter([
          { path: 'profile', children: [{ path: '', component: Stub }, live] },
          { path: 'going-live', component: Stub },
        ]),
      ],
    });
  });

  async function land(url: string): Promise<string> {
    const router = TestBed.inject(Router);
    await router.navigateByUrl(url);
    return router.url;
  }

  it("sends the old real-money settings to that portfolio's Going live page (F3)", async () => {
    expect(await land('/profile/live/pf_b')).toBe('/going-live?portfolio=pf_b');
  });

  it('keeps the section an old link named', async () => {
    expect(await land('/profile/live/pf_b#allocation')).toBe(
      '/going-live?portfolio=pf_b#allocation',
    );
  });

  it('leaves Profile itself alone', async () => {
    expect(await land('/profile')).toBe('/profile');
  });
});
