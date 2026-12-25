export type JobStatus = 'queued' | 'processing' | 'done' | 'error' | 'cancelled';
export type Phase = 'queued' | 'loading' | 'transcribing' | 'translating' | 'done' | 'error' | 'cancelled';
export type TranslationState = 'off' | 'pending' | 'running' | 'done' | 'skipped';

export interface Segment {
  index: number;
  start: number;
  end: number;
  text: string;
}

export interface JobSummary {
  id: string;
  filename: string;
  status: JobStatus;
  phase: Phase;
  progress: number;
  language: string | null;
  language_probability: number | null;
  requested_language: string;
  translate: boolean;
  translation_state: TranslationState;
  engine: string | null;
  engine_preference: string;
  device: string | null;
  model: string;
  duration: number | null;
  size_bytes: number;
  has_audio: boolean;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  processing_seconds: number | null;
  segment_count?: number;
}

export interface JobDetail extends JobSummary {
  segments: Segment[];
  translation: Segment[];
  text: string;
  translation_text: string;
  segment_count: number;
}

export interface EngineStatus {
  id: string;
  name: string;
  available: boolean;
  device_kind: 'GPU' | 'CPU';
  device_label: string;
  detail: string;
  error: string | null;
  is_default: boolean;
}

export interface ModelInfo {
  id: string;
  label: string;
  note: string;
}

export interface LanguageInfo {
  code: string;
  name: string;
}

export interface SystemInfo {
  name: string;
  version: string;
  engines: EngineStatus[];
  default_engine: string | null;
  default_model: string;
  models: ModelInfo[];
  languages: LanguageInfo[];
  limits: {
    max_upload_mb: number;
    max_duration_minutes: number;
    allowed_extensions: string[];
    max_queue: number;
  };
  keep_audio: boolean;
}

export interface JobListResponse {
  items: JobSummary[];
  total: number;
  limit: number;
  offset: number;
}

export type ExportFormat = 'txt' | 'srt' | 'vtt' | 'json';
export type ExportVariant = 'original' | 'translation' | 'both';

export function isTerminal(status: JobStatus): boolean {
  return status === 'done' || status === 'error' || status === 'cancelled';
}
