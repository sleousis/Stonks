import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { ContactPage } from './contact.page';
import legalRoutes from './legal.routes';

describe('ContactPage (REQ-QUAL-COMP-7)', () => {
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function render(email: string | null): Promise<HTMLElement> {
    const fixture = TestBed.createComponent(ContactPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/auth/contact')).flush({ email });
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('shows the address the server names, as a mail link', async () => {
    const el = await render('help@example.com');
    const link = el.querySelector<HTMLAnchorElement>('a[href^="mailto:"]')!;
    expect(link.getAttribute('href')).toBe('mailto:help@example.com');
    expect(link.textContent).toBe('help@example.com');
  });

  it('says so when no address is set', async () => {
    const el = await render(null);
    expect(el.querySelector('a[href^="mailto:"]')).toBeNull();
    expect(el.textContent).toContain('No contact address is set yet.');
  });

  it('links the three notices, and not itself', async () => {
    const el = await render(null);
    const links = [...el.querySelectorAll('nav a')].map((a) => a.getAttribute('href'));
    expect(links).toEqual(['/legal/terms', '/legal/privacy', '/legal/risk', '/landing']);
  });

  it('has its own route before the documents', () => {
    const paths = legalRoutes.map((r) => r.path);
    expect(paths.indexOf('contact')).toBeLessThan(paths.indexOf(':kind'));
  });
});
