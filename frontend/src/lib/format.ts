import type { ModelInfo, SystemInfo } from './types';

/** Clock display for players and time chips: m:ss, or h:mm:ss above one hour. */
export function formatClock(seconds: number | null | undefined): string {
  const total = Math.max(0, Math.floor((seconds ?? 0) + 1e-6));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
  }
  return `${minutes}:${String(secs).padStart(2, '0')}`;
}

/** Human readable duration: "45 s", "3 min 05 s", "1 h 12 min". */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return '—';
  const total = Math.round(seconds);
  if (total < 60) return `${total} s`;
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) return `${hours} h ${String(minutes).padStart(2, '0')} min`;
  return `${minutes} min ${String(secs).padStart(2, '0')} s`;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  const index = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  const value = bytes / 1024 ** index;
  const digits = index === 0 || value >= 10 ? 0 : 1;
  return `${value.toFixed(digits)} ${units[index]}`;
}

export function formatPercent(ratio: number | null | undefined, digits = 0): string {
  const value = Math.min(1, Math.max(0, ratio ?? 0)) * 100;
  return `${value.toFixed(digits)} %`;
}

const dateTimeFormatter = new Intl.DateTimeFormat('es', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
});

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  return dateTimeFormatter.format(date);
}

const relativeFormatter = new Intl.RelativeTimeFormat('es', { numeric: 'auto' });

export function formatRelative(iso: string | null | undefined): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  const diff = date.getTime() - Date.now();
  const abs = Math.abs(diff);
  const minute = 60_000;
  const hour = 3_600_000;
  const day = 86_400_000;
  if (abs < minute) return 'hace un momento';
  if (abs < hour) return relativeFormatter.format(Math.round(diff / minute), 'minute');
  if (abs < day) return relativeFormatter.format(Math.round(diff / hour), 'hour');
  if (abs < 7 * day) return relativeFormatter.format(Math.round(diff / day), 'day');
  return formatDateTime(iso);
}

let languageNames: Intl.DisplayNames | null = null;
try {
  languageNames = new Intl.DisplayNames(['es'], { type: 'language' });
} catch {
  languageNames = null;
}

export function languageName(code: string | null | undefined): string {
  if (!code) return '';
  let name: string;
  try {
    name = languageNames?.of(code) ?? code;
  } catch {
    name = code;
  }
  return name.charAt(0).toUpperCase() + name.slice(1);
}

export function engineShortName(engineId: string | null | undefined): string {
  if (!engineId) return '—';
  if (engineId === 'whisper-cpp') return 'whisper.cpp';
  return engineId;
}

export function modelLabel(models: ModelInfo[] | undefined, modelId: string | null | undefined): string {
  if (!modelId) return '—';
  return models?.find((model) => model.id === modelId)?.label ?? modelId;
}

export function engineKindLabel(system: SystemInfo | null, engineId: string | null | undefined): string {
  if (!engineId) return '';
  const engine = system?.engines.find((item) => item.id === engineId);
  if (!engine) return engineShortName(engineId);
  return `${engine.device_kind} · ${engineShortName(engine.id)}`;
}

export function pluralize(count: number, singular: string, plural: string): string {
  return `${count} ${count === 1 ? singular : plural}`;
}

/** Rough remaining-time estimate shown next to the elapsed timer. */
export function estimateRemaining(progress: number, elapsedSeconds: number): number | null {
  if (progress <= 0.06 || progress >= 0.995 || elapsedSeconds < 2) return null;
  return Math.max(1, (elapsedSeconds / progress) * (1 - progress));
}
