/** Bucket extrema preserve short peaks that a fixed sample stride would miss. */
export function signalPoints(samples: number[], start = 0, end = samples.length - 1, buckets = 600) {
  const points: { sample: number; value: number }[] = [];
  const stride = Math.max(1, Math.ceil((end - start + 1) / buckets));
  for (let offset = start; offset <= end; offset += stride) {
    let low = offset;
    let high = offset;
    for (let index = offset + 1; index <= Math.min(end, offset + stride - 1); index += 1) {
      if (samples[index] < samples[low]) low = index;
      if (samples[index] > samples[high]) high = index;
    }
    for (const index of low === high ? [low] : [low, high].sort((a, b) => a - b)) {
      points.push({ sample: index, value: samples[index] });
    }
  }
  if (points[0]?.sample !== start && samples.length) points.unshift({ sample: start, value: samples[start] });
  if (points.at(-1)?.sample !== end && samples.length) points.push({ sample: end, value: samples[end] });
  return points;
}
