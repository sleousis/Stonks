import { Generator } from '@angular/service-worker/config';

import OPENAPI from '../../../../openapi.json';
import CONFIG from '../../../../ngsw-config.json';

interface DataGroup {
  patterns: string[];
  strategy: string;
  timeoutMs?: number;
}

/** What the worker itself reads: the config as the build writes it to ngsw.json. */
async function dataGroups(): Promise<DataGroup[]> {
  const noFiles = {
    list: async () => [],
    read: async () => '',
    hash: async () => '',
    write: async () => undefined,
  };
  const built = await new Generator(noFiles, '/').process(
    CONFIG as unknown as Parameters<Generator['process']>[0],
  );
  return (built as { dataGroups: DataGroup[] }).dataGroups;
}

const LIST = '/api/assistant/conversations';

describe('what the service worker keeps', () => {
  it('is the chat list and one chat, never what hangs below a chat', async () => {
    const patterns = (await dataGroups()).flatMap((g) => g.patterns.map((p) => new RegExp(p)));
    const kept = (url: string) => patterns.some((p) => p.test(url));
    expect(kept(LIST)).toBe(true);
    expect(kept(`${LIST}?limit=50&archived=false`)).toBe(true);
    expect(kept(`${LIST}/cnv_1`)).toBe(true);
    expect(kept(`${LIST}/cnv_1?limit=50`)).toBe(true);

    const others = Object.keys(OPENAPI.paths)
      .filter((path) => path !== LIST && path !== `${LIST}/{conversation_id}`)
      .map((path) => path.replace(/\{\w+\}/g, 'x1'));
    expect(others).toContain(`${LIST}/x1/suggested-orders`);
    expect(others.filter((url) => kept(url) || kept(`${url}?limit=5`))).toEqual([]);
  });

  it('answers only when the network fails, never because the server is slow', async () => {
    for (const group of await dataGroups()) {
      expect(group.strategy).toBe('freshness');
      expect(group.timeoutMs).toBeUndefined();
    }
  });
});
