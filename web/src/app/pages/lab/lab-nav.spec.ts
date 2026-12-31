import { LAB_SECTIONS } from './lab-nav';

describe('LAB_SECTIONS', () => {
  it('keeps "trial" for On trial only and names the signal check plainly', () => {
    const labels = LAB_SECTIONS.map((s) => s.label);
    expect(labels).toContain('Lab history');
    expect(labels).toContain('Signal check');
    expect(labels.join(' ')).not.toMatch(/trial|IC\b/i);
  });
});

describe('LabNav', () => {
  it('puts the advanced tools behind More tools and shows the current one as a tab (F58)', async () => {
    const { TestBed } = await import('@angular/core/testing');
    const { provideRouter, Router } = await import('@angular/router');
    const { Component } = await import('@angular/core');
    const { LabNav } = await import('./lab-nav');
    @Component({ template: '' })
    class Blank {}
    TestBed.configureTestingModule({
      providers: [provideRouter([{ path: '**', component: Blank }])],
    });
    await TestBed.inject(Router).navigateByUrl('/lab/factors/mom_12_1');
    const fixture = TestBed.createComponent(LabNav);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const tabs = [...el.querySelectorAll('.row a')].map((a) => a.textContent?.trim());
    expect(tabs).toEqual(['Test a strategy', 'Lab history', 'Factors']);
    const more = el.querySelector<HTMLButtonElement>('.more-btn')!;
    expect(more.getAttribute('aria-expanded')).toBe('false');
    expect(el.querySelector<HTMLElement>('#lab-more-tools')!.hidden).toBe(true);
    more.click();
    fixture.detectChanges();
    expect(more.getAttribute('aria-expanded')).toBe('true');
    const tools = [...el.querySelectorAll('#lab-more-tools a')].map((a) => a.textContent?.trim());
    expect(tools).toEqual([
      'Sweep',
      'Signal check',
      'Check again',
      'Rankings',
      'Forecasting models',
      'Research sessions',
    ]);
  });
});
