<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { Check } from '@lucide/vue';
import type { JobDetail, SystemInfo } from '../lib/types';
import {
  engineKindLabel,
  estimateRemaining,
  formatClock,
  formatPercent,
  languageName,
  modelLabel,
  pluralize,
} from '../lib/format';

type StepState = 'pending' | 'active' | 'done' | 'skipped';

const props = defineProps<{
  job: JobDetail;
  connection?: string;
  system?: SystemInfo | null;
}>();

const emit = defineEmits<{ cancel: [] }>();

const now = ref(Date.now());
const feedEl = ref<HTMLElement | null>(null);
const stick = ref(true);
let timer: number | undefined;

onMounted(() => {
  timer = window.setInterval(() => {
    now.value = Date.now();
  }, 500);
});
onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer);
});

const phaseTitle = computed(() => {
  switch (props.job.phase) {
    case 'queued':
      return 'En cola';
    case 'loading':
      return 'Preparando el modelo';
    case 'transcribing':
      return 'Transcribiendo';
    case 'translating':
      return 'Traduciendo al inglés';
    default:
      return 'Procesando';
  }
});

const indeterminate = computed(
  () => (props.job.phase === 'queued' || props.job.phase === 'loading') && props.job.progress < 0.05,
);

const percent = computed(() => formatPercent(indeterminate.value ? 0 : props.job.progress));

const elapsedSeconds = computed(() => {
  const started = props.job.started_at ? new Date(props.job.started_at).getTime() : null;
  const base = started ?? new Date(props.job.created_at).getTime();
  if (!Number.isFinite(base)) return 0;
  return Math.max(0, (now.value - base) / 1000);
});

const elapsedText = computed(() => formatClock(elapsedSeconds.value));

const etaText = computed(() => {
  const remaining = estimateRemaining(props.job.progress, elapsedSeconds.value);
  return remaining == null ? null : formatClock(remaining);
});

const languageBadge = computed(() => {
  if (!props.job.language) return null;
  return languageName(props.job.language);
});

const steps = computed<{ key: string; label: string; state: StepState }[]>(() => {
  const job = props.job;
  const list: { key: string; label: string; state: StepState }[] = [
    { key: 'upload', label: 'Subida', state: 'done' },
  ];
  const transcribeDone =
    job.phase === 'translating' ||
    job.phase === 'done' ||
    job.translation_state === 'running' ||
    job.translation_state === 'done' ||
    job.translation_state === 'skipped';
  list.push({
    key: 'transcribe',
    label: 'Transcripción',
    state: transcribeDone ? 'done' : job.phase === 'transcribing' ? 'active' : 'pending',
  });
  if (job.translate) {
    const state: StepState =
      job.translation_state === 'done'
        ? 'done'
        : job.translation_state === 'skipped'
          ? 'skipped'
          : job.phase === 'translating'
            ? 'active'
            : 'pending';
    list.push({ key: 'translate', label: 'Traducción al inglés', state });
  }
  return list;
});

const isTranslatingPhase = computed(
  () => props.job.phase === 'translating' || props.job.translation_state === 'running',
);

const feedSegments = computed(() => (isTranslatingPhase.value ? props.job.translation : props.job.segments));

const feedLabel = computed(() => (isTranslatingPhase.value ? 'Traducción en vivo' : 'Transcripción en vivo'));

watch(
  () => feedSegments.value.length,
  async () => {
    if (!stick.value) return;
    await nextTick();
    if (feedEl.value) feedEl.value.scrollTop = feedEl.value.scrollHeight;
  },
);

watch(
  () => props.job.phase,
  () => {
    stick.value = true;
  },
);

function onFeedScroll(): void {
  const el = feedEl.value;
  if (!el) return;
  stick.value = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
}

function stepTextClass(state: StepState): string {
  if (state === 'active') return 'text-ink';
  if (state === 'done') return 'text-ink-2';
  return 'text-ink-3';
}
</script>

<template>
  <section class="panel overflow-hidden" aria-live="polite">
    <div class="p-5">
      <div class="flex items-start justify-between gap-4">
        <div class="min-w-0">
          <p class="truncate text-[15px] font-medium text-ink" :title="job.filename">{{ job.filename }}</p>
          <p class="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] leading-[1.4] text-ink-2">
            <span class="inline-flex items-center gap-1.5">
              <span class="dot animate-pulse bg-accent" aria-hidden="true"></span>
              {{ phaseTitle }}
            </span>
            <span v-if="job.device || job.engine" class="text-ink-3">· {{ job.device || engineKindLabel(system, job.engine) }}</span>
            <span class="text-ink-3">· {{ modelLabel(system?.models, job.model) }}</span>
            <span v-if="languageBadge" class="text-ink-3">· {{ languageBadge }}</span>
          </p>
        </div>
        <div class="shrink-0 text-right">
          <p class="text-[28px] leading-none font-medium text-ink tabular-nums">{{ percent }}</p>
          <p class="mt-2 text-[12px] whitespace-nowrap text-ink-3 tabular-nums">
            {{ elapsedText }}<template v-if="etaText"> · quedan ≈ {{ etaText }}</template>
          </p>
        </div>
      </div>

      <div
        class="progress-track mt-4"
        role="progressbar"
        :aria-valuenow="Math.round(job.progress * 100)"
        aria-valuemin="0"
        aria-valuemax="100"
        :aria-label="phaseTitle"
      >
        <div v-if="!indeterminate" class="progress-fill" :style="{ width: `${Math.max(3, job.progress * 100)}%` }"></div>
        <div v-else class="progress-indeterminate"></div>
      </div>

      <ol class="mt-3 flex flex-wrap items-center gap-x-2 gap-y-1.5 text-[12px] leading-none">
        <template v-for="(step, index) in steps" :key="step.key">
          <li v-if="index > 0" class="h-px w-4 bg-line" aria-hidden="true"></li>
          <li class="inline-flex items-center gap-1.5" :class="stepTextClass(step.state)">
            <Check v-if="step.state === 'done'" aria-hidden="true" />
            <span v-else-if="step.state === 'active'" class="dot bg-accent" aria-hidden="true"></span>
            <span v-else class="h-1.5 w-1.5 rounded-full border border-line-strong" aria-hidden="true"></span>
            <span class="font-medium">
              {{ step.label }}<span v-if="step.state === 'skipped'" class="font-normal text-ink-3"> · omitida</span>
            </span>
          </li>
        </template>
      </ol>
    </div>

    <div v-if="feedSegments.length > 0" class="border-t border-line">
      <div class="flex items-center justify-between gap-3 px-5 pt-3 text-[12px] text-ink-3">
        <span>{{ feedLabel }}</span>
        <span class="tabular-nums">{{ pluralize(feedSegments.length, 'segmento', 'segmentos') }}</span>
      </div>
      <div ref="feedEl" class="max-h-56 overflow-y-auto px-5 pt-2 pb-4" @scroll="onFeedScroll">
        <TransitionGroup name="feed" tag="div" class="space-y-1.5">
          <p v-for="segment in feedSegments" :key="segment.index" class="grid grid-cols-[40px_1fr] gap-2 text-[14px] leading-[1.55] text-ink">
            <span class="pt-px text-[12px] text-ink-3 tabular-nums">{{ formatClock(segment.start) }}</span>
            <span>{{ segment.text }}</span>
          </p>
        </TransitionGroup>
      </div>
    </div>

    <div class="flex flex-wrap items-center justify-between gap-3 border-t border-line px-5 py-3">
      <p class="text-[12px] leading-[1.5] text-ink-3">
        <template v-if="connection === 'reconnecting'">Reconectando con el servidor…</template>
        <template v-else>Puedes cerrar esta pestaña: el trabajo sigue en segundo plano y quedará en el historial.</template>
      </p>
      <button type="button" class="btn-ghost btn-sm" @click="emit('cancel')">Cancelar</button>
    </div>
  </section>
</template>

<style scoped>
.feed-enter-active {
  transition:
    opacity 0.2s ease,
    transform 0.2s cubic-bezier(0.22, 1, 0.36, 1);
}
.feed-enter-from {
  opacity: 0;
  transform: translateY(4px);
}
</style>
