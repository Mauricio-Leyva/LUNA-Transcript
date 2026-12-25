import { onBeforeUnmount, ref } from 'vue';
import { getJob } from './api';
import { subscribeJob, type JobStreamEvent, type StreamState } from './sse';
import { isTerminal, type JobDetail, type JobSummary, type Segment } from './types';

function upsertSegment(list: Segment[], segment: Segment): void {
  const existing = list.findIndex((item) => item.index === segment.index);
  if (existing >= 0) {
    list[existing] = segment;
  } else {
    list.push(segment);
    list.sort((a, b) => a.index - b.index);
  }
}

/**
 * Reactive job state fed by server-sent events.
 * Handles snapshots, progress, streaming segments and terminal transitions.
 */
export function useJobStream() {
  const job = ref<JobDetail | null>(null);
  const connection = ref<'idle' | 'connecting' | 'open' | 'reconnecting' | 'closed'>('idle');
  let closeStream: (() => void) | null = null;
  let currentId = '';

  function stop(): void {
    if (closeStream) {
      closeStream();
      closeStream = null;
    }
    connection.value = 'closed';
  }

  function applySummary(summary: JobSummary): void {
    const current = job.value;
    if (!current) return;
    // Progress grows monotonically within a run; older queued events are ignored.
    if (!isTerminal(summary.status) && summary.progress < current.progress - 0.0005) return;
    job.value = { ...current, ...summary };
  }

  async function refresh(): Promise<void> {
    const id = currentId;
    if (!id) return;
    try {
      const detail = await getJob(id);
      if (currentId === id) job.value = detail;
    } catch {
      // Keep the last known state; the stream or the next poll will update it.
    }
  }

  function handleEvent(event: JobStreamEvent): void {
    const current = job.value;
    if (!current) return;
    switch (event.type) {
      case 'snapshot':
        job.value = event.data as JobDetail;
        break;
      case 'progress': {
        const data = event.data;
        if (data.job_id === current.id && data.progress >= current.progress) {
          job.value = { ...current, progress: data.progress };
        }
        break;
      }
      case 'segment': {
        const data = event.data;
        if (data.job_id !== current.id) break;
        if (data.phase === 'original') {
          const segments = [...current.segments];
          upsertSegment(segments, data.segment);
          job.value = { ...current, segments };
        } else {
          const translation = [...current.translation];
          upsertSegment(translation, data.segment);
          job.value = { ...current, translation };
        }
        break;
      }
      case 'job': {
        const summary = event.data as JobSummary;
        if (summary.id !== current.id) break;
        if (isTerminal(summary.status)) {
          stop();
          void refresh();
        } else {
          applySummary(summary);
        }
        break;
      }
      case 'done': {
        const detail = event.data as JobDetail;
        if (detail && detail.id === current.id) job.value = detail;
        stop();
        break;
      }
    }
  }

  function connect(id: string): () => void {
    stop();
    currentId = id;
    connection.value = 'connecting';
    closeStream = subscribeJob(id, handleEvent, (state: StreamState) => {
      connection.value = state;
    });
    return stop;
  }

  /** Load a job from the API and keep following it while it is still running. */
  async function open(id: string): Promise<JobDetail> {
    stop();
    currentId = id;
    job.value = null;
    const detail = await getJob(id);
    job.value = detail;
    if (!isTerminal(detail.status)) {
      connect(id);
    } else {
      connection.value = 'closed';
    }
    return detail;
  }

  function setJob(detail: JobDetail): void {
    currentId = detail.id;
    job.value = detail;
  }

  function reset(): void {
    stop();
    currentId = '';
    job.value = null;
    connection.value = 'idle';
  }

  onBeforeUnmount(stop);

  return { job, connection, connect, open, refresh, stop, setJob, reset };
}
