import { defineConfig } from '@hey-api/openapi-ts';

// Generates the typed REST client from the checked-in contract (openapi.json).
// Regenerate with `npm run api:generate` after the backend refreshes the
// contract (`uv run python -m stonks.api.openapi`). Never edit the output.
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
            const tag = (symbol.meta?.['tags'] as string[] | undefined)?.[0];
            return tag ? `sdk/${tag.replace(/[^a-z0-9]+/gi, '-').toLowerCase()}` : undefined;
          },
        },
      },
    },
  ],
});
