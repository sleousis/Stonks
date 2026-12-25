/**
 * A block's chart as an SVG path. A day with no number is a gap: a company
 * figure has none before its first report, and a line through that gap would
 * show values nobody knew.
 */
export function chartPath(
  chart: readonly unknown[],
  x: (index: number) => number,
  y: (value: number) => number,
): string {
  let path = '';
  let run = 0;
  chart.forEach((value, i) => {
    if (typeof value !== 'number') {
      if (run === 1) path += 'h0.1';
      run = 0;
      return;
    }
    path += `${run ? 'L' : 'M'}${x(i).toFixed(1)},${y(value).toFixed(1)}`;
    run += 1;
  });
  return run === 1 ? `${path}h0.1` : path;
}
