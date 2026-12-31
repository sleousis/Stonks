import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { ExportPreview } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { DraftExport, fileName } from './draft-export';

const URL = '/api/studio/drafts/draft_abc123/export';

const PREVIEW: ExportPreview = {
  name: 'Buy the dip',
  typed_names: ['AAPL.US', 'MSFT.US'],
  private_lists: [{ block: 'names', text: { en: 'private list, 43 names', el: '' }, n_names: 43 }],
  notes: 'my own thoughts',
  hypothesis: 'Panic sellers pay the patient ones',
  n_checks: 3,
  signed: true,
};

describe('DraftExport (REQ-FLOW-SHARE-1, -3)', () => {
  let fixture: ComponentFixture<DraftExport>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let saved: { name: string; blob: Blob }[];

  async function create(preview: ExportPreview): Promise<void> {
    TestBed.configureTestingModule({
      imports: [DraftExport],
      providers: [...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    saved = [];
    let blob: Blob;
    URL_API.createObjectURL = (b: Blob) => ((blob = b), 'blob:x');
    URL_API.revokeObjectURL = () => undefined;
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      saved.push({ name: this.download, blob });
    });
    fixture = TestBed.createComponent(DraftExport);
    fixture.componentRef.setInput('draftId', 'draft_abc123');
    fixture.detectChanges();
    el = fixture.nativeElement;
    (await nextRequest(controller, URL)).flush(preview);
    await tick(2);
    fixture.detectChanges();
  }

  afterEach(() => controller.verify());

  it('lists what goes along, with the notes left out', async () => {
    await create(PREVIEW);
    const text = el.textContent!;
    for (const part of ['AAPL.US, MSFT.US', 'private list, 43 names', PREVIEW.hypothesis])
      expect(text).toContain(part);
    expect(text).toContain('3 checks, signed by this server');
    expect(el.querySelector<HTMLInputElement>('#export-notes')!.checked).toBe(false);
  });

  it('saves the file the server made, notes only after a yes', async () => {
    await create(PREVIEW);
    const closed = vi.fn();
    fixture.componentInstance.closed.subscribe(closed);
    el.querySelector<HTMLInputElement>('#export-notes')!.click();
    el.querySelector<HTMLButtonElement>('#export-save')!.click();
    const post = await nextRequest(controller, URL, 'POST');
    expect(post.request.body).toEqual({ notes: true });
    post.flush({ format: 'stonks.strategy', version: 1, document: {}, private_lists: [] });
    await tick(5);
    expect(saved.map((s) => s.name)).toEqual(['Buy-the-dip.stonks.json']);
    expect(JSON.parse(await saved[0].blob.text()).format).toBe('stonks.strategy');
    expect(closed).toHaveBeenCalled();
  });

  it('makes a link for another member once, and stops it (REQ-FLOW-SHARE-2)', async () => {
    await create(PREVIEW);
    el.querySelector<HTMLButtonElement>('#copy-send')!.click();
    const copies = '/api/studio/drafts/draft_abc123/copies';
    const post = await nextRequest(controller, copies, 'POST');
    expect(post.request.body).toEqual({ notes: false });
    post.flush({ path: '/studio/copy/tok', expires_at: '2027-01-07T10:00:00Z' });
    await tick(4);
    fixture.detectChanges();
    expect(el.querySelector('code')!.textContent).toBe(`${location.origin}/studio/copy/tok`);
    el.querySelector<HTMLButtonElement>('#copy-stop')!.click();
    (await nextRequest(controller, copies, 'DELETE')).flush(null);
    await tick(4);
    fixture.detectChanges();
    expect(el.querySelector('code')).toBeNull();
  });

  it('makes no file while an edit could not be saved', async () => {
    await create(PREVIEW);
    fixture.componentRef.setInput('ensureSaved', () => Promise.resolve(false));
    fixture.detectChanges();
    el.querySelector<HTMLButtonElement>('#export-save')!.click();
    await tick(5);
    controller.expectNone({ url: URL, method: 'POST' });
    expect(saved).toEqual([]);
  });

  it('says so when the server cannot sign the count', async () => {
    await create({ ...PREVIEW, signed: false, notes: '' });
    expect(el.textContent).toContain('Earlier checks unknown');
    expect(el.querySelector('#export-notes')).toBeNull();
  });

  it('names a file in any alphabet', () => {
    expect(fileName('Αγορά στην πτώση / 2')).toBe('Αγορά-στην-πτώση-2.stonks.json');
    expect(fileName('///')).toBe('strategy.stonks.json');
  });
});

const URL_API = globalThis.URL as unknown as {
  createObjectURL: (b: Blob) => string;
  revokeObjectURL: (u: string) => void;
};
