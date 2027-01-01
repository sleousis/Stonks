import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { nextRequest, tick } from '../../../testing/http';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { CopyPage } from './copy.page';

const URL = '/api/studio/copies/tok';

describe('CopyPage (REQ-FLOW-SHARE-2)', () => {
  let fixture: ComponentFixture<CopyPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [CopyPage],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    controller = TestBed.inject(HttpTestingController);
    vi.spyOn(TestBed.inject(SessionService), 'can').mockReturnValue(true);
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    fixture = TestBed.createComponent(CopyPage);
    fixture.componentRef.setInput('token', 'tok');
    fixture.detectChanges();
    el = fixture.nativeElement;
  });

  async function settle(): Promise<void> {
    await tick(4);
    fixture.detectChanges();
  }

  it('says who built it and what it carries, and copies only on a tap', async () => {
    (await nextRequest(controller, URL)).flush({
      name: 'Trend',
      hypothesis: 'Slow money',
      notes: '',
      n_blocks: 7,
      n_checks: 4,
      checks_unknown: false,
      lockbox_opened: true,
      missing_lists: [
        { block: 'names', text: { en: 'private list, 43 names', el: '' }, n_names: 43 },
      ],
      expires_at: '2027-01-07T10:00:00Z',
    });
    await settle();
    const text = el.textContent!;
    for (const part of [
      'Built by another member.',
      'Slow money',
      '4 times. Your copy starts from there.',
      'a good final result here proves less',
      'private list, 43 names',
    ])
      expect(text).toContain(part);
    expect(text).not.toContain('Their notes');
    el.querySelector<HTMLButtonElement>('#copy-take')!.click();
    (await nextRequest(controller, URL, 'POST')).flush({
      draft_id: 'draft_x',
      name: 'Trend',
      missing_lists: [],
    });
    await settle();
    expect(TestBed.inject(Router).navigate).toHaveBeenCalledWith(['/studio', 'draft_x'], {
      replaceUrl: true,
    });
  });

  it('says a used link does not work any more', async () => {
    (await nextRequest(controller, URL)).flush(
      { title: 'Gone' },
      { status: 422, statusText: 'Unprocessable' },
    );
    await settle();
    expect(el.textContent).toContain('This link does not work any more');
  });

  it('never calls a link used when the read was refused', async () => {
    (await nextRequest(controller, URL)).flush(
      { title: 'Forbidden', status: 403, code: 'forbidden', detail: 'Your role may not.' },
      { status: 403, statusText: 'Forbidden' },
    );
    await settle();
    expect(el.querySelector('app-error-state')).not.toBeNull();
    expect(el.textContent).not.toContain('This link does not work any more');
  });
});
