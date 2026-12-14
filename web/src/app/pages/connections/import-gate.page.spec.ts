import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { SessionService } from '../../core/auth/session.service';
import { ImportGatePage } from './import-gate.page';
import { StatementImportPage } from './statement-import.page';

@Component({ selector: 'app-statement-import-page', template: 'the import form' })
class ImportStub {}

describe('ImportGatePage (REQ-BOOKS-ROLE-2)', () => {
  function render(canManage: boolean): HTMLElement {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: SessionService, useValue: { can: () => canManage } },
      ],
    });
    TestBed.overrideComponent(ImportGatePage, {
      remove: { imports: [StatementImportPage] },
      add: { imports: [ImportStub] },
    });
    const fixture = TestBed.createComponent(ImportGatePage);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('opens the import for someone who may import', () => {
    expect(render(true).textContent).toContain('the import form');
  });

  it('tells a viewer why, with no file field or button', () => {
    const el = render(false);
    expect(el.textContent).not.toContain('the import form');
    expect(el.textContent).toContain('Importing needs a trader account');
    expect(el.querySelector('input, select, button')).toBeNull();
  });
});
