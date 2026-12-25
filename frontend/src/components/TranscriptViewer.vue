<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import {
  ArrowLeft,
  Ban,
  Check,
  ChevronDown,
  CircleAlert,
  Copy,
  Download,
  Info,
  Languages,
  LoaderCircle,
  Plus,
  RotateCcw,
  Search,
  Trash2,
  X,
} from '@lucide/vue';
import {
  ApiError,
  audioUrl,
  cancelJob,
  deleteJob,
  exportUrl,
  getSystem,
  retryJob,
} from '../lib/api';
import { activeRowIndex, alignSegments, type TranscriptRow } from '../lib/align';
import {
  engineShortName,
  formatBytes,
  formatClock,
  formatDateTime,
  formatDuration,
  formatPercent,
  formatRelative,
  languageName,
  modelLabel,
  pluralize,
} from '../lib/format';
import { highlightParts, matchesQuery, normalizeText } from '../lib/search';
import type { ExportFormat, ExportVariant, SystemInfo } from '../lib/types';
import { useJobStream } from '../lib/useJobStream';
import AudioPlayer from './AudioPlayer.vue';
import JobProgress from './JobProgress.vue';

const { job, connection, open, setJob, refresh, connect, stop } = useJobStream();

const jobId = ref('');
const loading = ref(true);
const loadError = ref('');
const notFound = ref(false);
const system = ref<SystemInfo | null>(null);

const mode = ref<'both' | 'original' | 'translation'>('both');
const query = ref('');
const showTimestamps = ref(true);
const follow = ref(true);
const currentTime = ref(0);
const isPlaying = ref(false);
const playerRef = ref<InstanceType<typeof AudioPlayer> | null>(null);
const listEl = ref<HTMLElement | null>(null);

const copied = ref(false);
let copyTimer: number | undefined;
const exportOpen = ref(false);
const exportEl = ref<HTMLElement | null>(null);
const exportMenuEl = ref<HTMLElement | null>(null);
const exportLeft = ref(0);
const confirmDelete = ref(false);
const deleting = ref(false);
const busy = ref(false);
const actionError = ref('');

// ---- data ------------------------------------------------------------------

const hasAudio = computed(() => Boolean(job.value?.has_audio));
const hasTranslation = computed(() => (job.value?.translation.length ?? 0) > 0);
const effectiveMode = computed(() => (hasTranslation.value ? mode.value : 'original'));
const rows = computed(() => alignSegments(job.value?.segments ?? [], job.value?.translation ?? []));
const normalizedQuery = computed(() => normalizeText(query.value.trim()));
const filteredRows = computed(() => {
  const needle = normalizedQuery.value;
  if (!needle) return rows.value;
  return rows.value.filter(
    (row) =>
      (row.original && matchesQuery(row.original.text, needle)) ||
      (row.translation && matchesQuery(row.translation.text, needle)),
  );
});
const activeIndex = computed(() => activeRowIndex(rows.value, currentTime.value));
const activeKey = computed(() => rows.value[activeIndex.value]?.key ?? null);
const isProcessing = computed(() => job.value?.status === 'queued' || job.value?.status === 'processing');

const matchSummary = computed(() => {
  if (normalizedQuery.value) {
    return filteredRows.value.length === 0
      ? 'Sin coincidencias'
      : pluralize(filteredRows.value.length, 'coincidencia', 'coincidencias');
  }
  return pluralize(rows.value.length, 'segmento', 'segmentos');
});

const statusText = computed(() => {
  switch (job.value?.status) {
    case 'done':
      return 'Completada';
    case 'error':
      return 'Error';
    case 'cancelled':
      return 'Cancelada';
    case 'queued':
      return 'En cola';
    default:
      return 'Procesando';
  }
});

const statusDotClass = computed(() => {
  switch (job.value?.status) {
    case 'done':
      return 'bg-ok';
    case 'error':
      return 'bg-bad';
    case 'cancelled':
      return 'bg-ink-3';
    default:
      return 'animate-pulse bg-accent';
  }
});

const metaItems = computed(() => {
  const current = job.value;
  if (!current) return [];
  const items: string[] = [];
  if (current.language) {
    const probability = current.language_probability != null ? ` · ${formatPercent(current.language_probability)} de confianza` : '';
    items.push(`${languageName(current.language)} (${current.language})${probability}`);
  }
  items.push(`Modelo ${modelLabel(system.value?.models, current.model)}`);
  if (current.engine) {
    items.push(`${engineShortName(current.engine)}${current.device ? ` · ${current.device}` : ''}`);
  }
  if (current.size_bytes) items.push(formatBytes(current.size_bytes));
  if (current.status === 'done' && current.processing_seconds != null) {
    items.push(`Procesado en ${formatDuration(current.processing_seconds)}`);
  }
  return items;
});

const translationNotice = computed(() => {
  const current = job.value;
  if (!current || current.status !== 'done') return null;
  if (!current.translate) return 'La traducción al inglés se desactivó para este audio.';
  if (current.translation_state === 'skipped') return 'El audio ya está en inglés, así que la traducción se omite.';
  return null;
});

const copyText = computed(() => {
  const current = job.value;
  if (!current) return '';
  if (effectiveMode.value === 'translation' && hasTranslation.value) return current.translation_text;
  if (effectiveMode.value === 'both' && hasTranslation.value) {
    return `${current.text}\n\n${current.translation_text}`;
  }
  return current.text;
});

const retryOptions = computed(() =>
  (system.value?.engines ?? [])
    .filter((item) => item.available && item.id !== job.value?.engine)
    .map((item) => ({
      id: item.id,
      label: item.device_kind === 'CPU' ? 'Reintentar en CPU' : 'Reintentar en GPU',
      hint: item.device_label,
    })),
);

// ---- loading ---------------------------------------------------------------

async function loadSystem(): Promise<void> {
  try {
    system.value = await getSystem();
  } catch {
    system.value = null;
  }
}

async function loadFromQuery(): Promise<void> {
  loading.value = true;
  loadError.value = '';
  notFound.value = false;
  const id = new URLSearchParams(window.location.search).get('id')?.trim();
  if (!id) {
    notFound.value = true;
    loading.value = false;
    return;
  }
  jobId.value = id;
  try {
    await open(id);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) notFound.value = true;
    else loadError.value = error instanceof ApiError ? error.message : 'No se pudo cargar la transcripción.';
  } finally {
    loading.value = false;
  }
}

// ---- playback / rows -------------------------------------------------------

function onTime(seconds: number): void {
  currentTime.value = seconds;
}

function onPlaying(value: boolean): void {
  isPlaying.value = value;
}

function isActive(row: TranscriptRow): boolean {
  return activeKey.value === row.key;
}

function seekToRow(row: TranscriptRow, autoplay = true): void {
  if (!hasAudio.value) return;
  playerRef.value?.seekTo(row.start, autoplay);
}

function onRowClick(row: TranscriptRow): void {
  const selection = window.getSelection()?.toString() ?? '';
  if (selection.length > 0) return;
  seekToRow(row, true);
}

function scrollToRow(key: string): void {
  const container = listEl.value;
  if (!container) return;
  const el = container.querySelector<HTMLElement>(`[data-row="${CSS.escape(key)}"]`);
  if (!el) return;
  const top = el.offsetTop - container.clientHeight / 2 + el.clientHeight / 2;
  const behavior = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';
  container.scrollTo({ top: Math.max(0, top), behavior });
}

watch(activeKey, async (key) => {
  if (!key || !follow.value || effectiveMode.value === 'original') return;
  await nextTick();
  scrollToRow(key);
});

// ---- actions ---------------------------------------------------------------

async function cancelCurrent(): Promise<void> {
  const id = job.value?.id;
  if (!id || busy.value) return;
  busy.value = true;
  try {
    await cancelJob(id);
  } catch (error) {
    actionError.value = error instanceof ApiError ? error.message : 'No se pudo cancelar el trabajo.';
  } finally {
    busy.value = false;
  }
}

async function retry(engineId?: string): Promise<void> {
  const id = job.value?.id;
  if (!id || busy.value) return;
  busy.value = true;
  actionError.value = '';
  try {
    const updated = await retryJob(id, engineId);
    setJob(updated);
    connect(id);
  } catch (error) {
    actionError.value = error instanceof ApiError ? error.message : 'No se pudo reintentar el trabajo.';
  } finally {
    busy.value = false;
  }
}

async function doDelete(): Promise<void> {
  const id = job.value?.id;
  if (!id || deleting.value) return;
  deleting.value = true;
  try {
    await deleteJob(id);
    stop();
    window.location.href = '/history/';
  } catch (error) {
    actionError.value = error instanceof ApiError ? error.message : 'No se pudo eliminar la transcripción.';
    confirmDelete.value = false;
    deleting.value = false;
  }
}

async function copyTranscript(): Promise<void> {
  const text = copyText.value;
  if (!text) return;
  let ok = false;
  try {
    await navigator.clipboard.writeText(text);
    ok = true;
  } catch {
    const area = document.createElement('textarea');
    area.value = text;
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    try {
      ok = document.execCommand('copy');
    } catch {
      ok = false;
    }
    area.remove();
  }
  if (!ok) {
    actionError.value = 'No se pudo copiar al portapapeles. Selecciona el texto y cópialo manualmente.';
    return;
  }
  copied.value = true;
  window.clearTimeout(copyTimer);
  copyTimer = window.setTimeout(() => {
    copied.value = false;
  }, 1800);
}

function closeMenus(): void {
  exportOpen.value = false;
}

/** Keep the popover inside the viewport: right-aligned to the button when it
 * fits, otherwise left-aligned or clamped to the screen edges. */
function positionMenu(): void {
  const wrapper = exportEl.value;
  const menu = exportMenuEl.value;
  if (!wrapper || !menu) return;
  const wrapRect = wrapper.getBoundingClientRect();
  const menuRect = menu.getBoundingClientRect();
  const margin = 10;
  let targetLeft = wrapRect.right - menuRect.width;
  if (targetLeft < margin) targetLeft = wrapRect.left;
  targetLeft = Math.min(Math.max(margin, targetLeft), Math.max(margin, window.innerWidth - menuRect.width - margin));
  exportLeft.value = Math.round(targetLeft - wrapRect.left);
}

async function toggleExport(): Promise<void> {
  exportOpen.value = !exportOpen.value;
  if (!exportOpen.value) return;
  await nextTick();
  positionMenu();
}

function onWindowResize(): void {
  if (exportOpen.value) positionMenu();
}

function onWindowClick(event: MouseEvent): void {
  if (!exportOpen.value) return;
  const target = event.target as Node | null;
  if (exportEl.value && target && exportEl.value.contains(target)) return;
  exportOpen.value = false;
}

function onWindowKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape') return;
  if (exportOpen.value) exportOpen.value = false;
  else if (confirmDelete.value) confirmDelete.value = false;
}

const originalFormats: ExportFormat[] = ['txt', 'srt', 'vtt', 'json'];
const translationFormats: ExportFormat[] = ['txt', 'srt', 'vtt'];

function exportHref(format: ExportFormat, variant: ExportVariant): string {
  return exportUrl(job.value?.id ?? '', format, variant);
}

onMounted(() => {
  void loadSystem();
  window.addEventListener('click', onWindowClick);
  window.addEventListener('keydown', onWindowKeydown);
  window.addEventListener('resize', onWindowResize);
  void loadFromQuery();
});

onBeforeUnmount(() => {
  window.clearTimeout(copyTimer);
  window.removeEventListener('click', onWindowClick);
  window.removeEventListener('keydown', onWindowKeydown);
  window.removeEventListener('resize', onWindowResize);
});
</script>

<template>
  <div class="space-y-5 sm:space-y-6">
    <!-- Top navigation -->
    <div class="flex flex-wrap items-center justify-between gap-3">
      <a href="/history/" class="inline-flex items-center gap-1.5 rounded-[6px] text-[13px] font-medium text-ink-2 transition-colors duration-150 hover:text-ink">
        <ArrowLeft aria-hidden="true" />
        Historial
      </a>
      <a href="/" class="inline-flex items-center gap-1.5 rounded-[6px] text-[13px] font-medium text-ink-2 transition-colors duration-150 hover:text-ink">
        <Plus aria-hidden="true" />
        Nueva transcripción
      </a>
    </div>

    <!-- Loading skeleton -->
    <div v-if="loading" class="space-y-5" aria-busy="true" aria-label="Cargando transcripción">
      <div class="panel p-5 sm:p-6">
        <div class="h-3 w-40 animate-pulse rounded bg-raised-2"></div>
        <div class="mt-4 h-7 w-2/3 animate-pulse rounded bg-raised-2"></div>
        <div class="mt-4 h-4 w-1/2 animate-pulse rounded bg-raised-2"></div>
      </div>
      <div class="panel p-5 sm:p-6">
        <div class="h-10 w-full animate-pulse rounded bg-raised-2"></div>
        <div class="mt-6 space-y-3">
          <div class="h-4 w-full animate-pulse rounded bg-raised-2"></div>
          <div class="h-4 w-11/12 animate-pulse rounded bg-raised-2"></div>
          <div class="h-4 w-4/5 animate-pulse rounded bg-raised-2"></div>
          <div class="h-4 w-full animate-pulse rounded bg-raised-2"></div>
        </div>
      </div>
    </div>

    <!-- Not found / load error -->
    <section v-else-if="notFound || loadError" class="panel p-6 sm:p-8">
      <p class="flex items-center gap-2 text-[13px] font-medium text-bad">
        <CircleAlert aria-hidden="true" />
        {{ notFound ? 'Transcripción no encontrada' : 'No se pudo cargar la transcripción' }}
      </p>
      <h1 class="mt-3 font-serif text-[28px] leading-tight font-normal tracking-[-0.01em] text-ink">
        {{ notFound ? 'Este enlace no es válido o la transcripción fue eliminada' : 'Revisa la conexión con el servidor' }}
      </h1>
      <p v-if="loadError" class="mt-2 max-w-md text-[14px] leading-[1.55] text-ink-2">{{ loadError }}</p>
      <div class="mt-6 flex flex-wrap gap-2">
        <button v-if="!notFound" type="button" class="btn-primary btn-sm" @click="loadFromQuery">
          <RotateCcw aria-hidden="true" />
          Reintentar
        </button>
        <a href="/history/" :class="notFound ? 'btn-primary btn-sm' : 'btn-secondary btn-sm'">
          <ArrowLeft aria-hidden="true" />
          Ir al historial
        </a>
        <a href="/" class="btn-secondary btn-sm">Nueva transcripción</a>
      </div>
    </section>

    <template v-else-if="job">
      <!-- Header -->
      <section class="panel relative z-40 p-5 sm:p-6">
        <div class="flex flex-col gap-5 lg:flex-row lg:items-start lg:justify-between">
          <div class="min-w-0">
            <p class="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] text-ink-3">
              <span class="inline-flex items-center gap-1.5 font-medium text-ink-2">
                <span class="dot" :class="statusDotClass"></span>
                {{ statusText }}
              </span>
              <span aria-hidden="true">·</span>
              <span :title="formatDateTime(job.created_at)">{{ formatRelative(job.created_at) }}</span>
              <template v-if="job.duration">
                <span aria-hidden="true">·</span>
                <span class="tabular-nums">{{ formatDuration(job.duration) }}</span>
              </template>
            </p>
            <h1 class="mt-2 text-[24px] leading-[1.2] font-medium tracking-[-0.01em] break-words text-ink sm:text-[28px]">
              {{ job.filename }}
            </h1>
            <p class="mt-2.5 flex flex-wrap items-baseline gap-x-2 gap-y-1 text-[13px] leading-[1.5] text-ink-3">
              <span v-for="(item, index) in metaItems" :key="item" class="inline-flex max-w-full items-baseline gap-2">
                <span v-if="index > 0" aria-hidden="true">·</span>
                <span class="break-words">{{ item }}</span>
              </span>
            </p>
          </div>

          <!-- Actions -->
          <div class="flex shrink-0 flex-wrap items-center gap-2">
            <button v-if="job.status === 'done'" type="button" class="btn-secondary btn-sm" @click="copyTranscript">
              <Check v-if="copied" class="text-ok" aria-hidden="true" />
              <Copy v-else aria-hidden="true" />
              {{ copied ? 'Copiado' : 'Copiar' }}
            </button>

            <div v-if="job.status === 'done'" ref="exportEl" class="relative">
              <button
                type="button"
                class="btn-primary btn-sm"
                :aria-expanded="exportOpen"
                aria-haspopup="menu"
                @click="toggleExport"
              >
                <Download aria-hidden="true" />
                Exportar
                <ChevronDown class="transition-transform duration-200" :class="exportOpen ? 'rotate-180' : ''" aria-hidden="true" />
              </button>
              <Transition name="pop">
                <div
                  v-if="exportOpen"
                  ref="exportMenuEl"
                  class="panel-float absolute top-full z-50 mt-2 w-72 max-w-[calc(100vw-1.25rem)] p-2"
                  :style="{ left: `${exportLeft}px` }"
                  role="menu"
                  aria-label="Exportar transcripción"
                >
                  <template v-if="hasTranslation">
                    <div class="grid grid-cols-2 gap-1">
                      <div>
                        <p class="px-2 pt-1 pb-1 text-[12px] font-medium text-ink-3">Original</p>
                        <a
                          v-for="format in originalFormats"
                          :key="format"
                          :href="exportHref(format, 'original')"
                          class="flex items-center rounded-[6px] px-2 py-1.5 text-[14px] text-ink transition-colors duration-150 hover:bg-raised"
                          role="menuitem"
                          @click="closeMenus"
                        >
                          {{ format.toUpperCase() }}
                        </a>
                      </div>
                      <div class="border-l border-line pl-1">
                        <p class="px-2 pt-1 pb-1 text-[12px] font-medium text-ink-3">Traducción</p>
                        <a
                          v-for="format in translationFormats"
                          :key="format"
                          :href="exportHref(format, 'translation')"
                          class="flex items-center rounded-[6px] px-2 py-1.5 text-[14px] text-ink transition-colors duration-150 hover:bg-raised"
                          role="menuitem"
                          @click="closeMenus"
                        >
                          {{ format.toUpperCase() }}
                        </a>
                      </div>
                    </div>
                    <a
                      :href="exportHref('txt', 'both')"
                      class="mt-1 flex items-center gap-2 rounded-[6px] px-2 py-2 text-[13px] text-ink-2 transition-colors duration-150 hover:bg-raised hover:text-ink"
                      role="menuitem"
                      @click="closeMenus"
                    >
                      <Languages aria-hidden="true" />
                      TXT bilingüe (original y traducción)
                    </a>
                  </template>
                  <template v-else>
                    <p class="px-2 pt-1 pb-1 text-[12px] font-medium text-ink-3">Transcripción</p>
                    <a
                      v-for="format in originalFormats"
                      :key="format"
                      :href="exportHref(format, 'original')"
                      class="flex items-center rounded-[6px] px-2 py-1.5 text-[14px] text-ink transition-colors duration-150 hover:bg-raised"
                      role="menuitem"
                      @click="closeMenus"
                    >
                      {{ format.toUpperCase() }}
                    </a>
                  </template>
                  <p class="mt-1 border-t border-line px-2 pt-2 pb-1 text-[11px] leading-[1.45] text-ink-3">
                    JSON incluye ambos idiomas, metadatos y segmentos con tiempos
                  </p>
                </div>
              </Transition>
            </div>

            <template v-if="confirmDelete">
              <span class="ml-1 text-[13px] font-medium text-bad">¿Eliminar?</span>
              <button type="button" class="btn-danger btn-sm" :disabled="deleting" @click="doDelete">
                <LoaderCircle v-if="deleting" class="animate-spin" aria-hidden="true" />
                <Trash2 v-else aria-hidden="true" />
                Sí, eliminar
              </button>
              <button type="button" class="btn-ghost btn-sm" :disabled="deleting" @click="confirmDelete = false">No</button>
            </template>
            <button
              v-else
              type="button"
              class="btn-ghost btn-sm hover:text-bad"
              :disabled="isProcessing"
              :title="isProcessing ? 'Cancela el trabajo antes de eliminarlo' : 'Eliminar transcripción y audio'"
              @click="confirmDelete = true"
            >
              <Trash2 aria-hidden="true" />
              Eliminar
            </button>
          </div>
        </div>

        <p
          v-if="actionError"
          class="mt-4 rounded-[10px] border border-bad/30 bg-bad/10 px-3.5 py-2.5 text-[13px] text-bad"
          role="alert"
        >
          {{ actionError }}
        </p>
      </section>

      <!-- Processing -->
      <template v-if="isProcessing">
        <JobProgress :job="job" :connection="connection" :system="system" @cancel="cancelCurrent" />
        <p v-if="connection === 'closed'" class="text-center text-[12px] text-ink-3">
          La conexión en vivo se cerró.
          <button type="button" class="font-medium text-ink-2 underline underline-offset-2" @click="refresh()">Actualizar estado</button>
        </p>
      </template>

      <!-- Error -->
      <section v-else-if="job.status === 'error'" class="panel p-5 sm:p-6" role="alert">
        <div class="flex items-start gap-3">
          <CircleAlert class="mt-0.5 text-bad" aria-hidden="true" />
          <div class="min-w-0 flex-1">
            <h2 class="text-[16px] font-medium text-ink">La transcripción falló</h2>
            <p class="mt-1.5 text-[14px] leading-[1.5] break-words text-ink-2">{{ job.error || 'Error desconocido' }}</p>
            <p v-if="job.device" class="mt-1.5 text-[12px] text-ink-3">{{ job.device }} · modelo {{ job.model }}</p>
          </div>
        </div>
        <div class="mt-4 flex flex-wrap items-center gap-2 border-t border-line pt-4">
          <button
            v-for="option in retryOptions"
            :key="option.id"
            type="button"
            class="btn-primary btn-sm"
            :disabled="busy"
            :title="option.hint"
            @click="retry(option.id)"
          >
            <RotateCcw aria-hidden="true" />
            {{ option.label }}
          </button>
          <button
            type="button"
            :class="retryOptions.length === 0 ? 'btn-primary btn-sm' : 'btn-secondary btn-sm'"
            :disabled="busy"
            @click="retry()"
          >
            {{ retryOptions.length === 0 ? 'Reintentar' : 'Reintentar igual' }}
          </button>
        </div>
        <p class="mt-3 text-[12px] leading-[1.5] text-ink-3">
          El audio sigue guardado: puedes cambiar de motor (por ejemplo, de GPU a CPU) y reintentar sin volver a subirlo.
        </p>
      </section>

      <!-- Cancelled -->
      <section v-else-if="job.status === 'cancelled'" class="panel p-5 sm:p-6">
        <div class="flex items-start gap-3">
          <Ban class="mt-0.5 text-ink-3" aria-hidden="true" />
          <div class="min-w-0 flex-1">
            <h2 class="text-[16px] font-medium text-ink">Transcripción cancelada</h2>
            <p class="mt-1.5 text-[14px] leading-[1.5] text-ink-2">
              No se guardó ningún texto parcial. Puedes reintentarla con el mismo audio sin volver a subirlo.
            </p>
          </div>
        </div>
        <div class="mt-4 flex flex-wrap items-center gap-2 border-t border-line pt-4">
          <button
            v-for="option in retryOptions"
            :key="option.id"
            type="button"
            class="btn-primary btn-sm"
            :disabled="busy"
            :title="option.hint"
            @click="retry(option.id)"
          >
            <RotateCcw aria-hidden="true" />
            {{ option.label }}
          </button>
          <button
            type="button"
            :class="retryOptions.length === 0 ? 'btn-primary btn-sm' : 'btn-secondary btn-sm'"
            :disabled="busy"
            @click="retry()"
          >
            {{ retryOptions.length === 0 ? 'Reintentar' : 'Reintentar igual' }}
          </button>
        </div>
      </section>

      <!-- Done -->
      <template v-else-if="job.status === 'done'">
        <section v-if="hasAudio" class="panel px-4 py-3 sm:sticky sm:top-[4.5rem] sm:z-30 sm:px-5">
          <AudioPlayer
            ref="playerRef"
            :src="audioUrl(job.id)"
            :fallback-duration="job.duration"
            @time="onTime"
            @playing="onPlaying"
          />
        </section>
        <section v-else class="panel flex items-center gap-2.5 px-4 py-3 text-[13px] text-ink-2">
          <Info class="text-ink-3" aria-hidden="true" />
          El audio ya no está disponible para reproducción (se borró al terminar o la retención está desactivada)
        </section>

        <div v-if="translationNotice" class="flex items-start gap-2.5 rounded-[10px] border border-line px-4 py-3 text-[13px] leading-[1.5] text-ink-2">
          <Info class="mt-0.5 text-ink-3" aria-hidden="true" />
          <p>{{ translationNotice }}</p>
        </div>

        <section class="panel overflow-hidden">
          <!-- Toolbar row 1: tabs + search -->
          <div class="flex flex-wrap items-end justify-between gap-x-4 gap-y-2 border-b border-line px-4 pt-1 sm:px-5">
            <div v-if="hasTranslation" class="-mb-px flex items-center gap-1" role="tablist" aria-label="Contenido a mostrar">
              <button type="button" role="tab" class="tab" :aria-selected="effectiveMode === 'both'" @click="mode = 'both'">Bilingüe</button>
              <button type="button" role="tab" class="tab" :aria-selected="effectiveMode === 'original'" @click="mode = 'original'">Original</button>
              <button type="button" role="tab" class="tab" :aria-selected="effectiveMode === 'translation'" @click="mode = 'translation'">Traducción</button>
            </div>
            <p v-else class="py-2.5 text-[13px] font-medium text-ink-2">Transcripción</p>

            <div class="relative w-full pb-2 sm:w-64">
              <Search class="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-ink-3" aria-hidden="true" />
              <input
                v-model="query"
                type="search"
                class="field h-9 pr-8 pl-9 text-[13px]"
                placeholder="Buscar"
                aria-label="Buscar en la transcripción"
              />
              <button
                v-if="query"
                type="button"
                class="absolute top-1/2 right-2 -translate-y-1/2 rounded-[4px] p-1 text-ink-3 transition-colors duration-150 hover:text-ink"
                aria-label="Limpiar búsqueda"
                @click="query = ''"
              >
                <X aria-hidden="true" />
              </button>
            </div>
          </div>

          <!-- Toolbar row 2: view options -->
          <div class="flex flex-wrap items-center gap-x-5 gap-y-2 px-4 py-3 sm:px-5">
            <div class="flex items-center gap-2">
              <button
                type="button"
                role="switch"
                class="switch"
                :aria-checked="showTimestamps"
                aria-labelledby="ts-label"
                @click="showTimestamps = !showTimestamps"
              ></button>
              <span id="ts-label" class="cursor-pointer text-[13px] text-ink-2" @click="showTimestamps = !showTimestamps">Marcas de tiempo</span>
            </div>
            <div v-if="hasAudio" class="flex items-center gap-2">
              <button
                type="button"
                role="switch"
                class="switch"
                :aria-checked="follow"
                aria-labelledby="follow-label"
                @click="follow = !follow"
              ></button>
              <span id="follow-label" class="cursor-pointer text-[13px] text-ink-2" @click="follow = !follow">Seguir reproducción</span>
            </div>
            <span class="ml-auto text-[12px] text-ink-3 tabular-nums">{{ matchSummary }}</span>
          </div>

          <!-- Column headers (desktop, bilingual) -->
          <div
            v-if="effectiveMode === 'both' && hasTranslation"
            class="hidden border-b border-line px-4 py-2 text-[12px] text-ink-3 sm:px-5 md:grid md:gap-3"
            :class="showTimestamps ? 'md:grid-cols-[44px_1fr]' : 'md:grid-cols-1'"
          >
            <span v-if="showTimestamps" aria-hidden="true"></span>
            <span class="grid grid-cols-2 gap-6">
              <span>Original</span>
              <span class="pl-5">Traducción al inglés</span>
            </span>
          </div>

          <!-- Rows -->
          <div ref="listEl" class="relative max-h-[64vh] overflow-y-auto">
            <div v-if="filteredRows.length === 0" class="px-6 py-14 text-center">
              <p class="text-[15px] font-medium text-ink">
                {{ rows.length === 0 ? 'No se detectó voz en este audio' : 'Sin coincidencias' }}
              </p>
              <p class="mx-auto mt-1 max-w-sm text-[13px] leading-[1.5] text-ink-3">
                {{
                  rows.length === 0
                    ? 'Prueba con otro modelo, por ejemplo Large v3 Turbo, o revisa que el audio tenga voz audible'
                    : 'Prueba con otras palabras o limpia la búsqueda'
                }}
              </p>
              <button v-if="rows.length > 0" type="button" class="btn-secondary btn-sm mt-4" @click="query = ''">
                Limpiar búsqueda
              </button>
            </div>

            <div
              v-for="row in filteredRows"
              :key="row.key"
              :data-row="row.key"
              class="border-l-2 px-4 py-3 transition-colors duration-150 sm:px-5"
              :class="[
                isActive(row)
                  ? 'border-accent bg-raised'
                  : 'border-transparent ' + (hasAudio ? 'cursor-pointer hover:bg-raised/60' : ''),
              ]"
              @click="onRowClick(row)"
            >
              <div class="flex items-start gap-3">
                <button
                  v-if="showTimestamps"
                  type="button"
                  class="time-btn -mt-0.5 w-11 shrink-0 text-left"
                  :class="isActive(row) ? '!text-accent' : ''"
                  :aria-label="`Ir a ${formatClock(row.start)}`"
                  :title="hasAudio ? `Reproducir desde ${formatClock(row.start)}` : `Empieza en ${formatClock(row.start)}`"
                  @click.stop="seekToRow(row, true)"
                >
                  {{ formatClock(row.start) }}
                </button>

                <div
                  class="grid min-w-0 flex-1 gap-x-6 gap-y-2"
                  :class="effectiveMode === 'both' && hasTranslation ? 'grid-cols-1 md:grid-cols-2' : 'grid-cols-1'"
                >
                  <!-- Original column -->
                  <div v-if="effectiveMode !== 'translation'" class="min-w-0">
                    <p v-if="row.original" class="text-[15px] leading-[1.65] break-words text-ink">
                      <template v-for="(part, partIndex) in highlightParts(row.original.text, query)" :key="partIndex">
                        <mark v-if="part.match">{{ part.text }}</mark>
                        <template v-else>{{ part.text }}</template>
                      </template>
                    </p>
                  </div>

                  <!-- Translation column -->
                  <div v-if="effectiveMode !== 'original'" class="min-w-0">
                    <template v-if="row.translation">
                      <span class="mb-1 block text-[11px] text-ink-3 md:hidden">Inglés</span>
                      <p
                        class="text-[15px] leading-[1.65] break-words"
                        :class="
                          effectiveMode === 'both' && hasTranslation
                            ? 'text-ink-2 md:border-l md:border-line md:pl-5'
                            : 'text-ink'
                        "
                      >
                        <template v-for="(part, partIndex) in highlightParts(row.translation.text, query)" :key="partIndex">
                          <mark v-if="part.match">{{ part.text }}</mark>
                          <template v-else>{{ part.text }}</template>
                        </template>
                      </p>
                    </template>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- Footer hints -->
          <div class="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-line px-4 py-3 text-[12px] text-ink-3 sm:px-5">
            <template v-if="hasAudio">
              <span class="flex items-center gap-1.5"><span class="kbd">Espacio</span> reproducir o pausar</span>
              <span class="flex items-center gap-1.5"><span class="kbd">←</span><span class="kbd">→</span> ±5 s</span>
              <span>Haz clic en un párrafo o en su tiempo para escuchar desde ahí</span>
            </template>
            <span v-else>Vista de solo lectura · el audio ya no está disponible</span>
          </div>
        </section>
      </template>
    </template>
  </div>
</template>

<style scoped>
.pop-enter-active,
.pop-leave-active {
  transition:
    opacity 0.16s cubic-bezier(0.22, 1, 0.36, 1),
    transform 0.16s cubic-bezier(0.22, 1, 0.36, 1);
}
.pop-enter-from,
.pop-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
</style>
