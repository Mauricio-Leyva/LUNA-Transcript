export interface HighlightPart {
  text: string;
  match: boolean;
}

const DIACRITICS = /[\u0300-\u036f]/g;

/** Lowercase + strip diacritics so "transcripcion" finds "transcripción". */
export function normalizeText(value: string): string {
  return value.normalize('NFD').replace(DIACRITICS, '').toLowerCase();
}

export function matchesQuery(text: string, normalizedQuery: string): boolean {
  if (!normalizedQuery) return true;
  return normalizeText(text).includes(normalizedQuery);
}

/** Split text into plain/highlighted parts for a search query (accent-insensitive). */
export function highlightParts(text: string, query: string): HighlightPart[] {
  const needle = normalizeText(query.trim());
  if (!needle) return [{ text, match: false }];

  const chars = Array.from(text);
  let flat = '';
  const map: number[] = [];
  chars.forEach((char, index) => {
    const normalized = char.normalize('NFD').replace(DIACRITICS, '').toLowerCase();
    for (let k = 0; k < normalized.length; k += 1) {
      flat += normalized[k];
      map.push(index);
    }
  });

  const parts: HighlightPart[] = [];
  let cursor = 0;
  let lastChar = 0;
  for (;;) {
    const found = flat.indexOf(needle, cursor);
    if (found === -1) break;
    const startChar = map[found];
    const endChar = map[found + needle.length - 1] + 1;
    if (startChar > lastChar) {
      parts.push({ text: chars.slice(lastChar, startChar).join(''), match: false });
    }
    parts.push({ text: chars.slice(startChar, endChar).join(''), match: true });
    lastChar = endChar;
    cursor = found + needle.length;
  }
  if (lastChar < chars.length) {
    parts.push({ text: chars.slice(lastChar).join(''), match: false });
  }
  return parts.length > 0 ? parts : [{ text, match: false }];
}
