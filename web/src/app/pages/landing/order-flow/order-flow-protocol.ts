import type { FlowLayout } from './layout';
import type { SceneFrame, SceneRgb, SceneSize } from './order-flow-gl';

/** Page to worker. */
export type SceneMessage =
  | {
      t: 'init';
      canvas: OffscreenCanvas;
      rows: readonly number[];
      halt: number;
      colors: SceneRgb;
    }
  | { t: 'colors'; colors: SceneRgb }
  | { t: 'layout'; layout: FlowLayout; size: SceneSize }
  | { t: 'frame'; frame: SceneFrame }
  | { t: 'dispose' };

/** Worker to page. */
export type WorkerReply =
  { t: 'ready' } | { t: 'failed'; why: string } | { t: 'lost' } | { t: 'drawn' };
