import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { tick } from '../../../testing/http';
import { LegalPage } from './legal.page';

describe('LegalPage', () => {
  async function open() {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    const http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(LegalPage);
    fixture.componentRef.setInput('kind', 'privacy');
    const settle = async () => {
      await tick(5);
      fixture.detectChanges();
    };
    fixture.detectChanges();
    await settle();
    return { http, settle, el: fixture.nativeElement as HTMLElement };
  }
  const read = (http: HttpTestingController) =>
    http.match((r) => r.url.startsWith('/api/auth/legal/'));

  it('holds the place of the text, with the links under it, until the text is there', async () => {
    const { http, settle, el } = await open();
    expect(el.querySelector('app-loading-state.ps-hold')).not.toBeNull();
    expect(el.querySelector('app-legal-nav')).toBeNull();
    read(http).forEach((r) =>
      r.flush({ kind: 'privacy', version: '1', text: '# Privacy\n\nWhat we keep.' }),
    );
    await settle();
    expect(el.textContent).toContain('What we keep.');
    expect(el.querySelector('app-legal-nav')).not.toBeNull();
  });

  it('says the text could not be loaded, with Try again', async () => {
    const { http, settle, el } = await open();
    const down = { status: 500, statusText: 'Server Error' };
    read(http).forEach((r) => r.flush(null, down));
    await settle();
    expect(el.textContent).toContain('Could not load the text');
    el.querySelector<HTMLButtonElement>('app-error-state button')!.click();
    await settle();
    expect(read(http)).toHaveLength(1);
  });
});
