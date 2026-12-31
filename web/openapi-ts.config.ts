import { defineConfig } from '@hey-api/openapi-ts';

// Generates the typed REST client from the checked-in contract (openapi.json).
// Regenerate with `npm run api:generate` after the backend refreshes the
// contract (`uv run python -m stonks.api.openapi`). Never edit the output.

/** Asked by the menu on every visit (api/features.service.ts): kept apart from
 * their tags, whose other calls belong to one page. */
const FEATURE_READS = new Set([
  'getAssistantStatus',
  'getStreamStatus',
  'listModelCandidates',
  'listOptionUnderlyings',
]);

export default defineConfig({
  input: './openapi.json',
  // Raw generator output, no formatter pass (prettier/eslint ignore this
  // folder), so `npm run api:check` is deterministic.
  output: './src/app/api/generated',
  plugins: [
    '@hey-api/client-angular',
    '@hey-api/typescript',
    {
      name: '@hey-api/sdk',
      // One file per API tag (generated/sdk/orders.gen.ts), so a page loads the
      // calls it makes and main.js holds only the shell's. The bundler keeps
      // whole files together: one file that re-exports them all, also index.ts,
      // would pull every call back into main.js, so there is none.
      includeInEntry: false,
      '~hooks': {
        symbols: {
          getFilePath: (symbol) => {
            if (FEATURE_READS.has(symbol.name)) return 'sdk/features';
            const tag = (symbol.meta?.['tags'] as string[] | undefined)?.[0];
            return tag ? `sdk/${tag.replace(/[^a-z0-9]+/gi, '-').toLowerCase()}` : undefined;
          },
        },
      },
    },
  ],
});
