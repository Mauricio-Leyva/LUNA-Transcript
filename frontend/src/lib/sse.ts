export type StreamState = 'open' | 'reconnecting' | 'closed';

export type JobStreamEvent =
  | { type: 'snapshot'; data: unknown }
  | { type: 'job'; data: unknown }
  | { type: 'progress'; data: { job_id: string; progress: number; phase: string } }
  | { type: 'segment'; data: { job_id: string; phase: 'original' | 'translation'; segment: { index: number; start: number; end: number; text: string } } }
  | { type: 'done'; data: unknown };

/**
 * Subscribe to a job's server-sent events. Returns a cleanup function.
 * EventSource reconnects automatically; the server re-sends a full snapshot.
 */
export function subscribeJob(
  jobId: string,
  onEvent: (event: JobStreamEvent) => void,
  onState?: (state: StreamState) => void,
): () => void {
  const source = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/events`);

  const listener = <T extends JobStreamEvent['type']>(type: T) => (message: MessageEvent) => {
    try {
      const data = JSON.parse(message.data as string);
      onEvent({ type, data } as JobStreamEvent);
    } catch {
      // Ignore malformed frames; the next snapshot will resync the state.
    }
  };

  const types: JobStreamEvent['type'][] = ['snapshot', 'job', 'progress', 'segment', 'done'];
  for (const type of types) {
    source.addEventListener(type, listener(type) as EventListener);
  }
  source.onopen = () => onState?.('open');
  source.onerror = () => {
    onState?.(source.readyState === EventSource.CLOSED ? 'closed' : 'reconnecting');
  };

  return () => source.close();
}
