import { Injectable, computed, inject, signal } from '@angular/core';

import type { CatalogueBlock } from '../../../../api/models';
import { t } from '../../../../core/i18n/translate';
import {
  type Place,
  blockName,
  meantInput,
  newBlockEdits,
  placeEdits,
  placesFor,
  placesForKind,
} from '../connect';
import { addingEdits } from '../flow-add';
import { FlowEditor } from '../flow-editor';
import { FlowLive } from '../flow-live';
import {
  type FlowEdit,
  type Lane,
  type RuleRole,
  applyLocally,
  blocksOf,
  kinds,
  say,
} from '../flow-model';
import { valueText } from '../value-words';
import type { MapLayout, MapNode } from './layout';

/** The name of a block above its places while something is being connected. */
export const PLACES_TOP = 30;
/** A line let go this close to a block still lands on it. */
const NEAR = 12;

/** What is being connected right now. */
export interface Job {
  /** The block that gives, or null for a new block from the list. */
  from: string | null;
  kind: CatalogueBlock | null;
  role: RuleRole;
  /** A connection that was pulled off its block. */
  pulled: { to: string; input: string } | null;
  places: Place[];
  /** A line follows the pointer, a new block does, or the places are picked one by one. */
  by: 'line' | 'block' | 'pick';
  name: string;
  /** What the block says on the day shown, carried along the line. */
  value: string;
  /** The value is a number, so it wears the figures' type. */
  figure: boolean;
}

/** What a pointer is over. */
export type Target =
  | { on: 'place'; place: Place; node: MapNode; slot: number; of: number }
  | { on: 'block'; node: MapNode }
  | { on: 'lane'; lane: Lane }
  | { on: 'ground' };

/** What is under a point of the map: a place first, then a block, then a lane. */
export function targetAt(
  map: MapLayout,
  places: ReadonlyMap<string, readonly Place[]>,
  x: number,
  y: number,
): Target {
  const node = map.nodes.find(
    (n) => x >= n.x - NEAR && x <= n.x + n.w && y >= n.y - NEAR / 2 && y <= n.y + n.h + NEAR / 2,
  );
  if (node) {
    const here = places.get(node.id);
    if (!here?.length) return { on: 'block', node };
    const tall = (node.h - PLACES_TOP) / here.length;
    const slot = Math.min(
      here.length - 1,
      Math.max(0, Math.floor((y - node.y - PLACES_TOP) / tall)),
    );
    return { on: 'place', place: here[slot], node, slot, of: here.length };
  }
  const lane = map.lanes.find(
    (l) => x >= l.x && x < l.x + l.w && y >= l.y && y < l.y + (l.h || map.height),
  );
  return lane ? { on: 'lane', lane: lane.lane } : { on: 'ground' };
}

/**
 * One connection in the making on the map, by pointer or by keyboard
 * (REQ-FLOW-MAP-3, REQ-FLOW-A11Y-2). Both ways share this state, so the same
 * places light up, the same edits are sent and the same words are said.
 */
@Injectable()
export class MapConnect {
  private readonly editor = inject(FlowEditor);
  private readonly live = inject(FlowLive, { optional: true });

  readonly job = signal<Job | null>(null);
  /** The places of the job by block. */
  readonly places = computed<ReadonlyMap<string, Place[]>>(() => {
    const out = new Map<string, Place[]>();
    for (const p of this.job()?.places ?? []) out.set(p.to, [...(out.get(p.to) ?? []), p]);
    return out;
  });
  /** The lane a new block goes into when it is let go there. */
  readonly homeLane = computed<Lane | null>(() => this.job()?.kind?.lane ?? null);
  /** Said to a screen reader: the count at the start, and how it ended. */
  readonly spoken = signal('');
  /** The words beside the map while a connection is made. */
  readonly hint = computed(() => {
    const job = this.job();
    if (!job) return '';
    const name = job.name;
    if (job.by === 'block') {
      const lane = say(this.editor.catalogue()?.lanes.find((l) => l.id === job.kind?.lane)?.name);
      return job.places.length
        ? t('Let go in {lane}, or on a lit place to connect it there.', { lane })
        : t('Let go in {lane} to add it.', { lane });
    }
    if (job.pulled) return t('Let go on a lit place to move it, or on the ground to take it off.');
    if (!job.places.length) return t('No block here takes “{name}” yet. Add one first.', { name });
    return job.by === 'line'
      ? t('Let go on a lit place to connect “{name}”.', { name })
      : t('Pick a lit place for “{name}”.', { name });
  });

  /** Starts from a block that is on the map. */
  start(
    from: string,
    by: 'line' | 'pick',
    pulled: { to: string; input: string } | null = null,
  ): Job {
    const doc = this.editor.document();
    const catalogue = this.editor.catalogue();
    let places = placesFor(doc, catalogue, from);
    if (pulled) {
      // Where it came from takes it back. A condition never goes into its own rule twice.
      places = places
        .filter((p) => !(p.to === pulled.to && p.what === 'new'))
        .map((p) =>
          p.to === pulled.to && p.what === 'off' && [pulled.input, from].includes(p.input)
            ? { ...p, what: 'back' }
            : p,
        );
    }
    // A line is taken off by pulling it. One by one, the same place offers that.
    if (by === 'line') places = places.filter((p) => p.what !== 'off');
    const name = blockName(doc, catalogue, from);
    const job: Job = {
      from,
      kind: null,
      role: null,
      pulled,
      places,
      by,
      name,
      ...this.today(from),
    };
    this.job.set(job);
    if (by === 'pick') {
      const n = places.length;
      this.spoken.set(
        n === 0
          ? t('No block here takes “{name}” yet. Add one first.', { name })
          : n === 1
            ? t('1 place fits “{name}”. Enter connects it, Escape cancels.', { name })
            : t(
                '{n} places fit “{name}”. The arrow keys move between them, Enter connects, Escape cancels.',
                { n, name },
              ),
      );
    }
    return job;
  }

  /** What a block says on the day shown. Nothing when it has no value. */
  private today(id: string): { value: string; figure: boolean } {
    const v = this.live?.byId().get(id);
    if (!v || v.not_used || v.reason) return { value: '', figure: false };
    return { value: valueText(v), figure: v.kind === 'number' };
  }

  /** Starts from a block of the Add list. */
  carry(kind: CatalogueBlock, role: RuleRole): Job {
    const places = placesForKind(this.editor.document(), this.editor.catalogue(), kind).filter(
      (p) => !role || p.input === role,
    );
    const job: Job = {
      from: null,
      kind,
      role,
      pulled: null,
      places,
      by: 'block',
      name: role === 'buy' ? t('Buy when') : role === 'sell' ? t('Sell when') : say(kind.name),
      value: '',
      figure: false,
    };
    this.job.set(job);
    return job;
  }

  /** Ends without a change. */
  cancel(): void {
    if (!this.job()) return;
    this.job.set(null);
    this.spoken.set(t('Nothing was connected.'));
  }

  /** Connects at a place. Resolves to the block whose settings come next, or null. */
  async take(place: Place): Promise<{ saved: boolean; open: string | null }> {
    if (place.what === 'back') {
      this.cancel();
      return { saved: false, open: null };
    }
    const job = this.job();
    this.job.set(null);
    this.spoken.set('');
    if (!job) return { saved: false, open: null };
    const doc = this.editor.document();
    const to = blockName(doc, this.editor.catalogue(), place.to);
    if (job.kind) {
      const { id, edits } = newBlockEdits(job.kind, place, doc, this.editor.catalogue());
      const saved = await this.editor.apply(edits, {
        label: t('add {name}', { name: job.name }),
      });
      return { saved, open: saved ? id : null };
    }
    const from = job.from as string;
    const label =
      place.what === 'off'
        ? t('take “{from}” off {to}', { from: job.name, to })
        : t('connect “{from}” to {to}', { from: job.name, to });
    let edits: FlowEdit[] = placeEdits(place, from, doc);
    if (job.pulled && doc) {
      const off: FlowEdit = { op: 'disconnect', to: job.pulled.to, input: job.pulled.input };
      edits = [off, ...placeEdits(place, from, applyLocally(doc, [off]))];
    }
    const saved = await this.editor.apply(edits, { label });
    // A new condition starts at "over 0": its settings come next.
    return { saved, open: saved && place.what === 'new' ? place.to : null };
  }

  /** A new block was let go in its own lane: added as a tap adds it. */
  async addInLane(): Promise<string | null> {
    const job = this.job();
    this.job.set(null);
    if (!job?.kind) return null;
    const { id, edits, label } = addingEdits(
      job.kind,
      this.editor.document(),
      this.editor.catalogue(),
      job.role,
    );
    return (await this.editor.apply(edits, { label })) ? id : null;
  }

  /** A pulled connection was let go on the ground: it comes off. */
  async takeOff(): Promise<void> {
    const job = this.job();
    this.job.set(null);
    if (!job?.pulled) return;
    const to = blockName(this.editor.document(), this.editor.catalogue(), job.pulled.to);
    await this.editor.apply([{ op: 'disconnect', to: job.pulled.to, input: job.pulled.input }], {
      label: t('take “{from}” off {to}', { from: job.name, to }),
    });
  }

  /**
   * A line was let go on a block where it does not fit. The server is asked
   * all the same: it says why in one sentence and offers the block that goes
   * between (REQ-FLOW-WIRE-2), so there is one set of reasons and not two.
   */
  async refuse(on: string): Promise<void> {
    const job = this.job();
    this.job.set(null);
    const doc = this.editor.document();
    const block = blocksOf(doc).find((b) => b.id === on);
    const kind = block && kinds(this.editor.catalogue()).get(block.kind);
    if (!job?.from || job.pulled || !block || !kind || on === job.from) return;
    const input = meantInput(block, kind, job.from);
    if (!input) {
      this.spoken.set(t('Nothing was connected.'));
      return;
    }
    await this.editor.apply([{ op: 'connect', to: on, input, from: job.from }], {
      label: t('connect “{from}” to {to}', {
        from: job.name,
        to: blockName(doc, this.editor.catalogue(), on),
      }),
    });
  }
}
