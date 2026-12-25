<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { Pause, Play, SkipBack, SkipForward } from '@lucide/vue';
import { formatClock } from '../lib/format';

const props = defineProps<{
  src: string;
  fallbackDuration?: number | null;
}>();

const emit = defineEmits<{
  time: [seconds: number];
  playing: [value: boolean];
}>();

const RATES = [1, 1.25, 1.5, 2, 0.75];

const audioEl = ref<HTMLAudioElement | null>(null);
const playing = ref(false);
const current = ref(0);
const duration = ref(0);
const rate = ref(1);
const failed = ref(false);
const scrubbing = ref(false);

let raf = 0;

const displayDuration = computed(() => (duration.value > 0 ? duration.value : (props.fallbackDuration ?? 0)));
const progressPct = computed(() => {
  const total = displayDuration.value;
  if (total <= 0) return 0;
  return Math.min(100, Math.max(0, (current.value / total) * 100));
});
const rangeStyle = computed(() => ({
  background: `linear-gradient(to right, var(--accent) 0%, var(--accent) ${progressPct.value}%, var(--line-strong) ${progressPct.value}%, var(--line-strong) 100%)`,
}));
const rateLabel = computed(() => `${rate.value}×`);

function emitTime(value: number): void {
  current.value = value;
  emit('time', value);
}

function tick(): void {
  const audio = audioEl.value;
  if (audio && !scrubbing.value) emitTime(audio.currentTime);
  if (playing.value) raf = requestAnimationFrame(tick);
}

function onLoadedMetadata(): void {
  const audio = audioEl.value;
  if (!audio) return;
  if (Number.isFinite(audio.duration) && audio.duration > 0) duration.value = audio.duration;
  failed.value = false;
}

function onTimeUpdate(): void {
  const audio = audioEl.value;
  if (audio && !scrubbing.value && !playing.value) emitTime(audio.currentTime);
}

function onPlay(): void {
  playing.value = true;
  emit('playing', true);
  cancelAnimationFrame(raf);
  raf = requestAnimationFrame(tick);
}

function onPause(): void {
  playing.value = false;
  emit('playing', false);
  cancelAnimationFrame(raf);
  const audio = audioEl.value;
  if (audio) emitTime(audio.currentTime);
}

function onEnded(): void {
  playing.value = false;
  emit('playing', false);
  cancelAnimationFrame(raf);
  const audio = audioEl.value;
  if (audio) emitTime(audio.duration || current.value);
}

function onError(): void {
  failed.value = true;
}

function toggle(): void {
  const audio = audioEl.value;
  if (!audio || failed.value) return;
  if (audio.paused) {
    void audio.play().catch(() => {
      failed.value = true;
    });
  } else {
    audio.pause();
  }
}

function seekTo(time: number, autoplay = false): void {
  const audio = audioEl.value;
  if (!audio) return;
  const total = displayDuration.value;
  const target = Math.max(0, total > 0 ? Math.min(time, total) : time);
  try {
    audio.currentTime = target;
  } catch {
    /* metadata not ready yet */
  }
  emitTime(target);
  if (autoplay) {
    void audio.play().catch(() => {
      failed.value = true;
    });
  }
}

function seekBy(delta: number): void {
  const audio = audioEl.value;
  if (!audio) return;
  seekTo((scrubbing.value ? current.value : audio.currentTime) + delta);
}

function onSeekInput(event: Event): void {
  const value = Number((event.target as HTMLInputElement).value);
  seekTo(value);
}

function startScrub(): void {
  scrubbing.value = true;
}

function endScrub(): void {
  scrubbing.value = false;
  const audio = audioEl.value;
  if (audio) emitTime(audio.currentTime);
}

function cycleRate(): void {
  const index = RATES.indexOf(rate.value);
  const next = RATES[(index + 1) % RATES.length];
  rate.value = next;
  if (audioEl.value) audioEl.value.playbackRate = next;
}

function onKeydown(event: KeyboardEvent): void {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
  const target = event.target as HTMLElement | null;
  const tag = target?.tagName?.toLowerCase() ?? '';
  if (tag === 'input' || tag === 'textarea' || tag === 'select' || target?.isContentEditable) return;
  if (event.code === 'Space') {
    if (tag === 'button' || tag === 'a') return;
    event.preventDefault();
    toggle();
  } else if (event.code === 'ArrowLeft') {
    event.preventDefault();
    seekBy(-5);
  } else if (event.code === 'ArrowRight') {
    event.preventDefault();
    seekBy(5);
  }
}

function onWindowPointerUp(): void {
  if (scrubbing.value) endScrub();
}

onMounted(() => {
  window.addEventListener('keydown', onKeydown);
  window.addEventListener('pointerup', onWindowPointerUp);
  window.addEventListener('pointercancel', onWindowPointerUp);
});

onBeforeUnmount(() => {
  cancelAnimationFrame(raf);
  window.removeEventListener('keydown', onKeydown);
  window.removeEventListener('pointerup', onWindowPointerUp);
  window.removeEventListener('pointercancel', onWindowPointerUp);
  audioEl.value?.pause();
});

defineExpose({ seekTo, toggle, seekBy });
</script>

<template>
  <div class="flex flex-wrap items-center gap-x-4 gap-y-3" role="group" aria-label="Reproductor de audio">
    <audio
      ref="audioEl"
      :src="src"
      preload="metadata"
      @loadedmetadata="onLoadedMetadata"
      @durationchange="onLoadedMetadata"
      @timeupdate="onTimeUpdate"
      @play="onPlay"
      @pause="onPause"
      @ended="onEnded"
      @error="onError"
    ></audio>

    <div class="flex items-center gap-1.5">
      <button type="button" class="icon-btn h-10 w-10" aria-label="Retroceder 5 segundos" title="Retroceder 5 s (←)" @click="seekBy(-5)">
        <SkipBack class="h-5 w-5" aria-hidden="true" />
      </button>
      <button
        type="button"
        class="btn-primary h-12 w-12 rounded-full !p-0"
        :aria-label="playing ? 'Pausar' : 'Reproducir'"
        :title="playing ? 'Pausar (Espacio)' : 'Reproducir (Espacio)'"
        :disabled="failed"
        @click="toggle"
      >
        <Pause v-if="playing" class="h-5 w-5" aria-hidden="true" />
        <Play v-else class="ml-0.5 h-5 w-5" aria-hidden="true" />
      </button>
      <button type="button" class="icon-btn h-10 w-10" aria-label="Avanzar 5 segundos" title="Avanzar 5 s (→)" @click="seekBy(5)">
        <SkipForward class="h-5 w-5" aria-hidden="true" />
      </button>
    </div>

    <div class="order-3 w-full min-w-0 sm:order-2 sm:flex-1">
      <input
        type="range"
        class="range block w-full"
        min="0"
        :max="Math.max(displayDuration, 0.1)"
        step="0.05"
        :value="current"
        :style="rangeStyle"
        aria-label="Posición de reproducción"
        :aria-valuetext="`${formatClock(current)} de ${formatClock(displayDuration)}`"
        @pointerdown="startScrub"
        @input="onSeekInput"
        @change="endScrub"
      />
      <div class="mt-1.5 flex items-center justify-between gap-3 font-mono text-[11px] text-faint tabular-nums">
        <span>{{ formatClock(current) }}</span>
        <span v-if="failed" class="font-sans text-danger">No se pudo cargar el audio</span>
        <span>{{ formatClock(displayDuration) }}</span>
      </div>
    </div>

    <div class="order-2 ml-auto flex items-center gap-1 sm:order-3">
      <button
        type="button"
        class="btn-ghost btn-sm h-9 min-w-12 px-2.5 font-mono"
        :aria-label="`Velocidad de reproducción ${rateLabel}. Pulsa para cambiar`"
        title="Velocidad de reproducción"
        @click="cycleRate"
      >
        {{ rateLabel }}
      </button>
    </div>
  </div>
</template>
