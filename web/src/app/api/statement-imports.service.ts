import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { allItems, unwrap } from './api-call';
import {
  checkStatementImportUndo,
  commitStatementImport,
  deleteStatementMapping,
  listStatementImports,
  listStatementMappings,
  listStatementPresets,
  previewStatementImport,
  saveStatementMapping,
  undoStatementImport,
} from './generated/sdk/statement-imports.gen';
import type { SavedMappingRequest, StatementImportRequest } from './models';

/** CSV statements for brokers without an API: preview, import, undo (roadmap 23.17). */
@Injectable({ providedIn: 'root' })
export class StatementImportsService {
  list() {
    return allItems((query) => unwrap(listStatementImports({ query })));
  }

  /** The broker exports read without a column mapping (DEGIRO first). */
  presets() {
    return unwrap(listStatementPresets());
  }

  /** What an import would do. Silent: the page shows a bad file or mapping inline. */
  preview(body: StatementImportRequest) {
    return unwrap(previewStatementImport({ body, headers: SILENT_HEADERS }));
  }

  /** Import the new rows. Silent: the page shows a refusal inline. */
  commit(body: StatementImportRequest) {
    return unwrap(commitStatementImport({ body, headers: SILENT_HEADERS }));
  }

  /** What an undo changes besides the import's own rows (REQ-BOOKS-IMP-16). */
  undoCheck(importId: string) {
    return unwrap(
      checkStatementImportUndo({ path: { import_id: importId }, headers: SILENT_HEADERS }),
    );
  }

  /** `confirm` undoes even when the undo check named effects. Silent like the rest. */
  undo(importId: string, confirm = false) {
    return unwrap(
      undoStatementImport({
        path: { import_id: importId },
        query: confirm ? { confirm: true } : undefined,
        headers: SILENT_HEADERS,
      }),
    );
  }

  /** Your saved column mappings (REQ-BOOKS-IMP-11). */
  mappings() {
    return unwrap(listStatementMappings());
  }

  /** Keep a column mapping under a name. Silent: the page shows a taken name inline. */
  saveMapping(body: SavedMappingRequest) {
    return unwrap(saveStatementMapping({ body, headers: SILENT_HEADERS }));
  }

  deleteMapping(mappingId: string) {
    return unwrap(
      deleteStatementMapping({ path: { mapping_id: mappingId }, headers: SILENT_HEADERS }),
    );
  }
}
