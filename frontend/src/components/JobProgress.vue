<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { AudioLines, Ban, Check, LoaderCircle, Sparkles } from '@lucide/vue';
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
      return 'En cola…';
    case 'loading':
      return 'Preparando el modelo…';
    case 'transcribing':
      return 'Transcribiendo…';
    case 'translating':
      return 'Traduciendo al inglés…';
    default:
      return 'Procesando…';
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
  if (state === 'done') return 'text-muted';
  return 'text-faint';
}

function stepDotClass(state: StepState): string {
  switch (state) {
    case 'active':
      return 'border-accent bg-accent-soft text-accent-strong';
    case 'done':
      return 'border-success/40 bg-success/10 text-success';
    case 'skipped':
      return 'border-line-strong bg-surface text-faint';
    default:
      return 'border-line-strong bg-surface text-faint';
  }
}
</script>

<template>
  <section class="card overflow-hidden" aria-live="polite">
    <div class="flex flex-col gap-4 p-5 sm:p-6">
      <div class="flex items-start gap-4">
        <div class="relative flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-accent-soft text-accent-strong">
          <AudioLines class="h-6 w-6" />
          <span class="absolute inset-0 animate-pulse-soft rounded-2xl ring-1 ring-accent/30"></span>
        </div>
        <div class="min-w-0 flex-1">
          <p class="truncate text-sm font-semibold text-ink sm:text-base" :title="job.filename">{{ job.filename }}</p>
          <div class="mt-2 flex flex-wrap items-center gap-1.5">
            <span class="chip chip-accent">
              <LoaderCircle class="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              {{ phaseTitle }}
            </span>
            <span v-if="job.device || job.engine" class="chip">{{ job.device || engineKindLabel(system, job.engine) }}</span>
            <span class="chip">Modelo {{ modelLabel(system?.models, job.model) }}</span>
            <span v-if="languageBadge" class="chip">{{ languageBadge }}</span>
          </div>
        </div>
        <div class="shrink-0 text-right">
          <p class="font-display text-3xl font-bold tracking-tight text-ink tabular-nums">{{ percent }}</p>
          <p class="mt-0.5 text-[11px] whitespace-nowrap text-faint tabular-nums">
            {{ elapsedText }}<template v-if="etaText"> · ≈ {{ etaText }} restantes</template>
          </p>
        </div>
      </div>

      <div class="progress-track" role="progressbar" :aria-valuenow="Math.round(job.progress * 100)" aria-valuemin="0" aria-valuemax="100" :aria-label="phaseTitle">
        <div v-if="!indeterminate" class="progress-bar" :style="{ width: `${Math.max(3, job.progress * 100)}%` }"></div>
        <div v-else class="progress-indeterminate"></div>
      </div>

      <ol class="flex flex-wrap items-center gap-x-2 gap-y-2 text-xs">
        <template v-for="(step, index) in steps" :key="step.key">
          <li v-if="index > 0" class="hidden h-px w-6 bg-line-strong sm:block" aria-hidden="true"></li>
          <li class="flex items-center gap-1.5" :class="stepTextClass(step.state)">
            <span class="flex h-5 w-5 items-center justify-center rounded-full border text-[10px] font-bold" :class="stepDotClass(step.state)">
              <Check v-if="step.state === 'done'" class="h-3 w-3" aria-hidden="true" />
              <Ban v-else-if="step.state === 'skipped'" class="h-3 w-3" aria-hidden="true" />
              <span v-else-if="step.state === 'active'" class="h-1.5 w-1.5 animate-ping rounded-full bg-current"></span>
              <template v-else>{{ index + 1 }}</template>
            </span>
            <span class="font-medium">
              {{ step.label }}<span v-if="step.state === 'skipped'" class="text-faint"> · omitida</span>
            </span>
          </li>
        </template>
      </ol>
    </div>

    <div v-if="feedSegments.length > 0" class="border-t border-line bg-panel/40">
      <div class="flex items-center justify-between gap-3 px-5 pt-3 text-[11px] font-semibold tracking-wider text-faint uppercase sm:px-6">
        <span class="flex items-center gap-1.5"><Sparkles class="h-3.5 w-3.5 text-accent" aria-hidden="true" /> {{ feedLabel }}</span>
        <span class="tracking-normal normal-case">{{ pluralize(feedSegments.length, 'segmento', 'segmentos') }}</span>
      </div>
      <div ref="feedEl" class="max-h-56 overflow-y-auto px-5 py-3 sm:px-6" @scroll="onFeedScroll">
        <TransitionGroup name="feed" tag="div" class="space-y-1.5">
          <p v-for="segment in feedSegments" :key="segment.index" class="text-sm leading-relaxed text-ink/90">
            <span class="mr-2 inline-block min-w-11 rounded-md bg-surface px-1.5 py-0.5 text-center align-middle font-mono text-[10px] text-faint">{{ formatClock(segment.start) }}</span>{{ segment.text }}
          </p>
        </TransitionGroup>
      </div>
    </div>

    <div class="flex flex-wrap items-center justify-between gap-3 border-t border-line px-5 py-3.5 sm:px-6">
      <p class="text-xs text-faint">
        <template v-if="connection === 'reconnecting'">Reconectando con el servidor…</template>
        <template v-else>Puedes cerrar esta pestaña: el trabajo sigue en segundo plano y quedará en el historial.</template>
      </p>
      <button type="button" class="btn-ghost btn-sm" @click="emit('cancel')">
        <Ban class="h-3.5 w-3.5" aria-hidden="true" />
        Cancelar
      </button>
    </div>
  </section>
</template>

<style scoped>
.feed-enter-active {
  transition:
    opacity 0.35s ease,
    transform 0.35s ease;
}
.feed-enter-from {
  opacity: 0;
  transform: translateY(6px);
}
</style>
