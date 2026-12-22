import { Component, input, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { SessionService } from '../../core/auth/session.service';
import { ImportGatePage } from './import-gate.page';
import { StatementImportPage } from './statement-import.page';

@Component({ selector: 'app-statement-import-page', template: 'the import form {{ preset() }}' })
class ImportStub {
  readonly preset = input<string>();
}

describe('ImportGatePage (REQ-BOOKS-ROLE-2)', () => {
  function render(canManage: boolean, preset?: string): HTMLElement {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        {
          provide: SessionService,
          useValue: {
            me: signal(null),
            can: () => canManage,
            whyNot: () => (canManage ? null : 'Traders only.'),
            howToGet: () => (canManage ? null : 'Needs a trader account.'),
          },
        },
      ],
    });
    TestBed.overrideComponent(ImportGatePage, {
      remove: { imports: [StatementImportPage] },
      add: { imports: [ImportStub] },
    });
    const fixture = TestBed.createComponent(ImportGatePage);
    fixture.componentRef.setInput('preset', preset);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('opens the import for someone who may import', () => {
    expect(render(true).textContent).toContain('the import form');
  });

  it('hands on the broker file the link named', () => {
    expect(render(true, 'degiro_transactions').textContent).toContain('degiro_transactions');
  });

  it('tells a viewer why, with no file field or button', () => {
    const el = render(false);
    expect(el.textContent).not.toContain('the import form');
    expect(el.textContent).toContain('Importing needs a trader account');
    expect(el.querySelector('.permission-note')?.textContent).toContain('Needs a trader account.');
    expect(el.querySelector('input, select, button')).toBeNull();
  });
});
