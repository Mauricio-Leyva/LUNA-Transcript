import type {
  ExportFormat,
  ExportVariant,
  JobDetail,
  JobListResponse,
  JobSummary,
  SystemInfo,
} from './types';

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

function extractDetail(body: unknown, fallback: string): string {
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: string };
      return first?.msg ?? fallback;
    }
  }
  return fallback;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, {
      ...init,
      headers: { Accept: 'application/json', ...(init?.headers ?? {}) },
    });
  } catch {
    throw new ApiError('No se pudo conectar con el servidor de LUNA. ¿Está en marcha el backend?', 0);
  }
  if (response.status === 204) return undefined as T;
  const text = await response.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
    }
  }
  if (!response.ok) {
    throw new ApiError(extractDetail(body, `El servidor respondió con un error (${response.status}).`), response.status);
  }
  return body as T;
}

export function getSystem(): Promise<SystemInfo> {
  return request<SystemInfo>('/api/system');
}

export function getJob(id: string): Promise<JobDetail> {
  return request<JobDetail>(`/api/jobs/${encodeURIComponent(id)}`);
}

export function listJobs(params: { limit?: number; offset?: number; status?: string } = {}): Promise<JobListResponse> {
  const query = new URLSearchParams();
  if (params.limit != null) query.set('limit', String(params.limit));
  if (params.offset != null) query.set('offset', String(params.offset));
  if (params.status) query.set('status', params.status);
  const suffix = query.toString() ? `?${query.toString()}` : '';
  return request<JobListResponse>(`/api/jobs${suffix}`);
}

export function cancelJob(id: string): Promise<JobDetail> {
  return request<JobDetail>(`/api/jobs/${encodeURIComponent(id)}/cancel`, { method: 'POST' });
}

export function retryJob(id: string, engine?: string): Promise<JobDetail> {
  return request<JobDetail>(`/api/jobs/${encodeURIComponent(id)}/retry`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(engine ? { engine } : {}),
  });
}

export function deleteJob(id: string): Promise<void> {
  return request<void>(`/api/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

export function audioUrl(id: string): string {
  return `/api/jobs/${encodeURIComponent(id)}/audio`;
}

export function exportUrl(id: string, format: ExportFormat, variant: ExportVariant = 'original'): string {
  const query = new URLSearchParams({ format, variant });
  return `/api/jobs/${encodeURIComponent(id)}/export?${query.toString()}`;
}

/** Upload with progress events (fetch does not expose upload progress). */
export function createJob(
  form: FormData,
  onProgress?: (ratio: number) => void,
  signal?: AbortSignal,
): Promise<JobDetail> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/jobs');
    xhr.responseType = 'json';
    xhr.setRequestHeader('Accept', 'application/json');

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) onProgress(event.loaded / event.total);
    };
    xhr.onload = () => {
      const body = xhr.response as unknown;
      if (xhr.status >= 200 && xhr.status < 300 && body) {
        resolve(body as JobDetail);
      } else {
        reject(new ApiError(extractDetail(body, `No se pudo subir el archivo (error ${xhr.status}).`), xhr.status));
      }
    };
    xhr.onerror = () => reject(new ApiError('No se pudo conectar con el servidor de LUNA. ¿Está en marcha el backend?', 0));
    xhr.onabort = () => reject(new DOMException('Subida cancelada', 'AbortError'));
    if (signal) {
      if (signal.aborted) {
        reject(new DOMException('Subida cancelada', 'AbortError'));
        return;
      }
      signal.addEventListener('abort', () => xhr.abort(), { once: true });
    }
    xhr.send(form);
  });
}

export type { JobSummary };
