import {
  type JobProgressDoc,
  type ProgressNode,
  activePath,
  failedNode,
  indeterminateSegment,
  pathNodes,
  secondsPerUnit,
  silentFor,
  stalledFor,
} from './progress';

const T0 = Date.parse('2026-12-06T10:00:00Z');
const at = (s: number) => new Date(T0 + s * 1000).toISOString();

function node(partial: Partial<ProgressNode> & { key: string }): ProgressNode {
  return { label: partial.key, status: 'pending', done: 0, ...partial };
}

function labRun(): JobProgressDoc {
  const trial = node({
    key: 'trial-6',
    label: 'Trial 7',
    status: 'running',
    done: 3,
    total: 5,
    unit: 'fold',
    started_at: at(0),
    updated_at: at(30),
  });
  return {
    root: node({
      key: 'job',
      label: 'Lab run',
      status: 'running',
      children: [
        node({ key: 'data', label: 'Loading data', status: 'done', weight: 2 }),
        node({
          key: 'tuning',
          label: 'Tuning',
          status: 'running',
          done: 6,
          total: 20,
          unit: 'trial',
          weight: 45,
          children: [trial],
        }),
        node({ key: 'survival', label: 'Robustness tests', weight: 44 }),
      ],
    }),
    fraction: 0.2,
    updated_at: at(30),
    alive_at: at(40),
  };
}

describe('progress model reads', () => {
  it('walks the active path when the server sends none', () => {
    const path = activePath(labRun());
    expect(path.map((s) => s.label)).toEqual(['Tuning', 'Trial 7']);
    expect(path[0]).toMatchObject({ done: 6, total: 20, unit: 'trial' });
    expect(pathNodes(labRun().root, path).map((n) => n?.key)).toEqual(['tuning', 'trial-6']);
    expect(activePath(null)).toEqual([]);
  });

  it('prefers the server active path', () => {
    const doc = { ...labRun(), active_path: [{ key: 'x', label: 'X', done: 0 }] };
    expect(activePath(doc).map((s) => s.label)).toEqual(['X']);
  });

  it('finds the deepest failed step', () => {
    const doc = labRun();
    const trial = doc.root.children![1].children![0];
    trial.status = 'failed';
    doc.root.children![1].status = 'failed';
    expect(failedNode(doc.root)?.key).toBe('trial-6');
    expect(failedNode(labRun().root)).toBeNull();
  });

  it('measures the pace of a counted step', () => {
    const trial = labRun().root.children![1].children![0];
    expect(secondsPerUnit(trial, T0 + 60_000)).toBe(10);
    expect(secondsPerUnit({ ...trial, done: 0 }, T0)).toBeNull();
  });

  it('calls a job stalled after the larger of 2 min and 3 times the pace', () => {
    const doc = labRun();
    const leaf = doc.root.children![1].children![0]; // 10 s per fold
    expect(stalledFor(doc, leaf, T0 + 100_000)).toBeNull();
    expect(stalledFor(doc, leaf, T0 + 160_000)).toBeCloseTo(130);
    // A slow unit (100 s each) needs 300 s of quiet.
    const slow = { ...leaf, updated_at: at(300) };
    const slowDoc = { ...doc, updated_at: at(300) };
    expect(stalledFor(slowDoc, slow, T0 + 300_000 + 200_000)).toBeNull();
    expect(stalledFor(slowDoc, slow, T0 + 300_000 + 400_000)).toBeCloseTo(400);
    expect(stalledFor({ ...doc, updated_at: null }, leaf, T0 + 1e9)).toBeNull();
  });

  it('calls the server gone after 60 s without a heartbeat', () => {
    expect(silentFor(at(0), T0 + 59_000)).toBeNull();
    expect(silentFor(at(0), T0 + 125_000)).toBeCloseTo(125);
    expect(silentFor(null, T0 + 1e9)).toBeNull();
  });

  it('places a hatched segment for an indeterminate running step', () => {
    const doc = labRun();
    expect(indeterminateSegment(doc, 0.2)).toBeNull();
    doc.root.children![1] = node({ key: 'preflight', status: 'running', weight: 10 });
    const seg = indeterminateSegment(doc, 0.1)!;
    expect(seg.start).toBe(0.1);
    expect(seg.width).toBeCloseTo(10 / 56);
  });
});
