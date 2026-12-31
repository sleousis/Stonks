import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { nextRequest, tick } from '../../../testing/http';
import { provideApi } from '../../api/provide-api';
import { DescribeLink } from './describe-link';

describe('DescribeLink (REQ-LEAD-AI-1)', () => {
  async function draw(status: object, draftId: string | null = null): Promise<HTMLElement> {
    TestBed.configureTestingModule({
      imports: [DescribeLink],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    const fixture = TestBed.createComponent(DescribeLink);
    fixture.componentRef.setInput('draftId', draftId);
    fixture.componentRef.setInput('name', 'Dip');
    fixture.detectChanges();
    const http = TestBed.inject(HttpTestingController);
    (await nextRequest(http, '/api/assistant/status')).flush(status);
    await tick(3);
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  it('says Trying out until the model was measured', async () => {
    const el = await draw({ configured: true, building: 'trying_out' });
    expect(el.textContent).toContain('Describe an idea');
    expect(el.textContent).toContain('Trying out');
  });

  it('names the strategy to change, and types the message without sending it', async () => {
    const el = await draw({ configured: true, building: 'on' }, 'draft_1');
    expect(el.textContent).not.toContain('Trying out');
    const href = decodeURIComponent(el.querySelector('a')!.getAttribute('href')!);
    expect(href).toContain('/assistant?share_text=Change my strategy “Dip” (draft_1): ');
  });

  it('draws nothing without a model', async () => {
    const el = await draw({ configured: false });
    expect(el.textContent!.trim()).toBe('');
  });
});
