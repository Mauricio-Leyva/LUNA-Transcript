import type { Segment } from './types';

export interface TranscriptRow {
  key: string;
  start: number;
  end: number;
  original: Segment | null;
  translation: Segment | null;
}

function overlap(a: Segment, b: Segment): number {
  return Math.min(a.end, b.end) - Math.max(a.start, b.start);
}

/**
 * Pair original and translated segments by temporal overlap so both languages
 * can be shown side by side even when Whisper splits the translation pass
 * differently. Unpaired segments become single-language rows, sorted by time.
 */
export function alignSegments(original: Segment[], translation: Segment[]): TranscriptRow[] {
  if (translation.length === 0) {
    return original.map((segment) => ({
      key: `o-${segment.index}`,
      start: segment.start,
      end: segment.end,
      original: segment,
      translation: null,
    }));
  }

  const pairs: { oi: number; ti: number; overlap: number }[] = [];
  for (let oi = 0; oi < original.length; oi += 1) {
    for (let ti = 0; ti < translation.length; ti += 1) {
      const amount = overlap(original[oi], translation[ti]);
      if (amount > 0) pairs.push({ oi, ti, overlap: amount });
    }
  }
  pairs.sort((a, b) => b.overlap - a.overlap);

  const originalToTranslation = new Map<number, number>();
  const usedTranslations = new Set<number>();
  for (const pair of pairs) {
    if (originalToTranslation.has(pair.oi) || usedTranslations.has(pair.ti)) continue;
    originalToTranslation.set(pair.oi, pair.ti);
    usedTranslations.add(pair.ti);
  }

  const rows: TranscriptRow[] = [];
  original.forEach((segment, oi) => {
    const ti = originalToTranslation.get(oi);
    const translated = ti !== undefined ? translation[ti] : null;
    rows.push({
      key: `r-${segment.index}-${translated ? translated.index : 'x'}`,
      start: translated ? Math.min(segment.start, translated.start) : segment.start,
      end: translated ? Math.max(segment.end, translated.end) : segment.end,
      original: segment,
      translation: translated,
    });
  });
  translation.forEach((segment, ti) => {
    if (usedTranslations.has(ti)) return;
    rows.push({
      key: `t-${segment.index}`,
      start: segment.start,
      end: segment.end,
      original: null,
      translation: segment,
    });
  });
  rows.sort((a, b) => a.start - b.start || a.end - b.end);
  return rows;
}

/** Index of the row that should be highlighted at `time` (seconds). */
export function activeRowIndex(rows: TranscriptRow[], time: number): number {
  if (rows.length === 0) return -1;
  let lastStarted = -1;
  for (let index = 0; index < rows.length; index += 1) {
    const row = rows[index];
    if (row.start <= time + 0.05) {
      lastStarted = index;
      if (time + 0.05 < row.end) return index;
    } else {
      break;
    }
  }
  return lastStarted;
}
