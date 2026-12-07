/// <reference lib="webworker" />
/**
 * The Order flow scene in a worker, drawing on the page's canvas through
 * an OffscreenCanvas. WebGL context creation and shader linking happen
 * here, so the page's main thread never waits on the GPU.
 */
import { GlScene } from './order-flow-gl';
import type { SceneMessage, WorkerReply } from './order-flow-protocol';

let scene: GlScene | null = null;
let poll = 0;

const reply = (m: WorkerReply) => postMessage(m);

function waitReady(): void {
  try {
    if (scene?.ready()) return reply({ t: 'ready' });
  } catch (err) {
    return reply({ t: 'failed', why: err instanceof Error ? err.message : String(err) });
  }
  poll = setTimeout(waitReady, 16) as unknown as number;
}

addEventListener('message', ({ data }: MessageEvent<SceneMessage>) => {
  switch (data.t) {
    case 'init':
      try {
        scene = new GlScene(data.canvas, data.rows, data.halt, data.colors, () =>
          reply({ t: 'lost' }),
        );
      } catch (err) {
        reply({ t: 'failed', why: err instanceof Error ? err.message : String(err) });
        return;
      }
      waitReady();
      break;
    case 'colors':
      scene?.setColors(data.colors);
      break;
    case 'layout':
      scene?.setLayout(data.layout, data.size);
      break;
    case 'frame':
      scene?.render(data.frame);
      reply({ t: 'drawn' });
      break;
    case 'dispose':
      clearTimeout(poll);
      scene?.dispose();
      scene = null;
      close();
      break;
  }
});
