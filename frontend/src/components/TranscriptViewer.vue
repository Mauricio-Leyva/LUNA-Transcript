<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import {
  ArrowLeft,
  Ban,
  Check,
  ChevronDown,
  CircleAlert,
  Clock,
  Copy,
  Download,
  FileText,
  Info,
  Languages,
  LoaderCircle,
  Play,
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
  engineKindLabel,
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

const translationNotice = computed(() => {
  const current = job.value;
  if (!current || current.status !== 'done') return null;
  if (!current.translate) return 'La traducción al inglés se desactivó para este audio.';
  if (current.translation_state === 'skipped') return 'El audio ya está en inglés, así que la traducción al inglés se omite.';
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
      <a href="/history/" class="btn-ghost btn-sm">
        <ArrowLeft class="h-4 w-4" aria-hidden="true" />
        Historial
      </a>
      <a href="/" class="btn-soft btn-sm">
        <Plus class="h-4 w-4" aria-hidden="true" />
        Nueva transcripción
      </a>
    </div>

    <!-- Loading skeleton -->
    <div v-if="loading" class="space-y-5" aria-busy="true" aria-label="Cargando transcripción">
      <div class="card p-6">
        <div class="skeleton h-6 w-28"></div>
        <div class="skeleton mt-4 h-9 w-2/3"></div>
        <div class="mt-4 flex flex-wrap gap-2">
          <div class="skeleton h-6 w-24"></div>
          <div class="skeleton h-6 w-32"></div>
          <div class="skeleton h-6 w-28"></div>
        </div>
      </div>
      <div class="card p-6">
        <div class="skeleton h-12 w-full"></div>
        <div class="mt-6 space-y-3">
          <div class="skeleton h-5 w-full"></div>
          <div class="skeleton h-5 w-11/12"></div>
          <div class="skeleton h-5 w-4/5"></div>
          <div class="skeleton h-5 w-full"></div>
          <div class="skeleton h-5 w-2/3"></div>
        </div>
      </div>
    </div>

    <!-- Not found / load error -->
    <section v-else-if="notFound || loadError" class="card animate-fade-up p-8 text-center sm:p-12">
      <div class="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-danger/10 text-danger">
        <CircleAlert class="h-7 w-7" aria-hidden="true" />
      </div>
      <h1 class="mt-4 font-display text-2xl font-bold text-ink">
        {{ notFound ? 'Transcripción no encontrada' : 'No se pudo cargar la transcripción' }}
      </h1>
      <p class="mx-auto mt-2 max-w-md text-sm text-muted">
        {{ notFound ? 'El enlace no es válido o la transcripción fue eliminada.' : loadError }}
      </p>
      <div class="mt-6 flex flex-wrap justify-center gap-2">
        <button v-if="!notFound" type="button" class="btn-primary" @click="loadFromQuery">
          <RotateCcw class="h-4 w-4" aria-hidden="true" />
          Reintentar
        </button>
        <a href="/history/" class="btn-ghost">
          <ArrowLeft class="h-4 w-4" aria-hidden="true" />
          Ir al historial
        </a>
        <a href="/" class="btn-soft">Nueva transcripción</a>
      </div>
    </section>

    <template v-else-if="job">
      <!-- Header -->
      <section class="card relative z-40 animate-fade-up p-5 sm:p-7">
        <div class="flex flex-col gap-5 lg:flex-row lg:items-start lg:justify-between">
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <span
                class="chip"
                :class="
                  job.status === 'done'
                    ? 'border-success/30 bg-success/10 text-success'
                    : job.status === 'error'
                      ? 'border-danger/30 bg-danger/10 text-danger'
                      : job.status === 'cancelled'
                        ? 'border-line-strong bg-surface text-muted'
                        : 'chip-accent'
                "
              >
                <span
                  class="h-1.5 w-1.5 rounded-full"
                  :class="
                    job.status === 'done'
                      ? 'bg-success'
                      : job.status === 'error'
                        ? 'bg-danger'
                        : job.status === 'cancelled'
                          ? 'bg-faint'
                          : 'animate-pulse bg-accent'
                  "
                ></span>
                {{
                  job.status === 'done'
                    ? 'Completada'
                    : job.status === 'error'
                      ? 'Error'
                      : job.status === 'cancelled'
                        ? 'Cancelada'
                        : job.status === 'queued'
                          ? 'En cola'
                          : 'Procesando'
                }}
              </span>
              <span class="chip">{{ formatRelative(job.created_at) }}</span>
              <span v-if="job.duration" class="chip">
                <Clock class="h-3.5 w-3.5" aria-hidden="true" />
                {{ formatDuration(job.duration) }}
              </span>
            </div>
            <h1 class="mt-3 font-display text-2xl font-bold tracking-tight break-words text-ink sm:text-[1.75rem] sm:leading-tight">
              {{ job.filename }}
            </h1>
            <div class="mt-3 flex flex-wrap items-center gap-1.5 text-xs">
              <span v-if="job.language" class="chip chip-accent">
                {{ languageName(job.language) }}
                <span class="font-mono text-[10px] tracking-wide uppercase opacity-80">{{ job.language }}</span>
                <span v-if="job.language_probability != null" class="opacity-80">· {{ formatPercent(job.language_probability) }}</span>
              </span>
              <span v-if="job.device || job.engine" class="chip">{{ job.device || engineKindLabel(system, job.engine) }}</span>
              <span v-if="job.engine" class="chip">{{ engineShortName(job.engine) }}</span>
              <span class="chip">Modelo {{ modelLabel(system?.models, job.model) }}</span>
              <span class="chip">{{ formatBytes(job.size_bytes) }}</span>
              <span v-if="job.processing_seconds != null && job.status === 'done'" class="chip">
                Procesado en {{ formatDuration(job.processing_seconds) }}
              </span>
            </div>
            <p class="mt-2 text-xs text-faint">{{ formatDateTime(job.created_at) }}</p>
          </div>

          <!-- Actions -->
          <div class="flex shrink-0 flex-wrap items-center gap-2">
            <button v-if="job.status === 'done'" type="button" class="btn-ghost btn-sm" @click="copyTranscript">
              <Check v-if="copied" class="h-4 w-4 text-success" aria-hidden="true" />
              <Copy v-else class="h-4 w-4" aria-hidden="true" />
              {{ copied ? '¡Copiado!' : 'Copiar' }}
            </button>

            <div v-if="job.status === 'done'" ref="exportEl" class="relative">
              <button
                type="button"
                class="btn-primary btn-sm"
                :aria-expanded="exportOpen"
                aria-haspopup="menu"
                @click="toggleExport"
              >
                <Download class="h-4 w-4" aria-hidden="true" />
                Exportar
                <ChevronDown class="h-3.5 w-3.5 transition-transform duration-200" :class="exportOpen ? 'rotate-180' : ''" aria-hidden="true" />
              </button>
              <Transition name="pop">
                <div
                  v-if="exportOpen"
                  ref="exportMenuEl"
                  class="card-solid absolute top-full z-50 mt-2 w-72 max-w-[calc(100vw-1.25rem)] p-3"
                  :style="{ left: `${exportLeft}px` }"
                  role="menu"
                  aria-label="Exportar transcripción"
                >
                  <template v-if="hasTranslation">
                    <div class="grid grid-cols-2 gap-3">
                      <div>
                        <p class="px-2 pb-1.5 text-[10px] font-semibold tracking-wider text-faint uppercase">Original</p>
                        <a
                          v-for="format in originalFormats"
                          :key="format"
                          :href="exportHref(format, 'original')"
                          class="flex items-center justify-between rounded-lg px-2 py-1.5 text-sm font-medium text-ink transition-colors hover:bg-surface-hover"
                          role="menuitem"
                          @click="closeMenus"
                        >
                          {{ format.toUpperCase() }}
                          <span class="text-[10px] text-faint" aria-hidden="true">↓</span>
                        </a>
                      </div>
                      <div class="border-l border-line pl-3">
                        <p class="px-2 pb-1.5 text-[10px] font-semibold tracking-wider text-faint uppercase">Traducción</p>
                        <a
                          v-for="format in translationFormats"
                          :key="format"
                          :href="exportHref(format, 'translation')"
                          class="flex items-center justify-between rounded-lg px-2 py-1.5 text-sm font-medium text-ink transition-colors hover:bg-surface-hover"
                          role="menuitem"
                          @click="closeMenus"
                        >
                          {{ format.toUpperCase() }}
                          <span class="text-[10px] text-faint" aria-hidden="true">↓</span>
                        </a>
                      </div>
                    </div>
                    <a
                      :href="exportHref('txt', 'both')"
                      class="mt-2 flex items-center gap-2 rounded-lg border-t border-line px-2 pt-2.5 pb-1 text-xs font-medium text-muted transition-colors hover:text-ink"
                      role="menuitem"
                      @click="closeMenus"
                    >
                      <Languages class="h-3.5 w-3.5" aria-hidden="true" />
                      TXT bilingüe (original + traducción)
                    </a>
                  </template>
                  <template v-else>
                    <p class="px-2 pb-1.5 text-[10px] font-semibold tracking-wider text-faint uppercase">Transcripción</p>
                    <a
                      v-for="format in originalFormats"
                      :key="format"
                      :href="exportHref(format, 'original')"
                      class="flex items-center justify-between rounded-lg px-2 py-1.5 text-sm font-medium text-ink transition-colors hover:bg-surface-hover"
                      role="menuitem"
                      @click="closeMenus"
                    >
                      {{ format.toUpperCase() }}
                      <span class="text-[10px] text-faint" aria-hidden="true">↓</span>
                    </a>
                  </template>
                  <p class="mt-2 border-t border-line px-2 pt-2 text-[10px] leading-relaxed text-faint">
                    JSON incluye ambos idiomas, metadatos y segmentos con tiempos.
                  </p>
                </div>
              </Transition>
            </div>

            <template v-if="confirmDelete">
              <span class="ml-1 text-xs font-semibold text-danger">¿Eliminar?</span>
              <button type="button" class="btn-danger btn-sm" :disabled="deleting" @click="doDelete">
                <LoaderCircle v-if="deleting" class="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                <Trash2 v-else class="h-3.5 w-3.5" aria-hidden="true" />
                Sí, eliminar
              </button>
              <button type="button" class="btn-ghost btn-sm" :disabled="deleting" @click="confirmDelete = false">No</button>
            </template>
            <button
              v-else
              type="button"
              class="btn-ghost btn-sm hover:border-danger/40 hover:bg-danger/10 hover:text-danger"
              :disabled="isProcessing"
              :title="isProcessing ? 'Cancela el trabajo antes de eliminarlo' : 'Eliminar transcripción y audio'"
              @click="confirmDelete = true"
            >
              <Trash2 class="h-4 w-4" aria-hidden="true" />
              Eliminar
            </button>
          </div>
        </div>

        <p
          v-if="actionError"
          class="mt-4 rounded-xl border border-danger/30 bg-danger/10 px-3.5 py-2.5 text-sm text-danger"
          role="alert"
        >
          {{ actionError }}
        </p>
      </section>

      <!-- Processing -->
      <template v-if="isProcessing">
        <JobProgress :job="job" :connection="connection" :system="system" @cancel="cancelCurrent" />
        <p v-if="connection === 'closed'" class="text-center text-xs text-faint">
          La conexión en vivo se cerró.
          <button type="button" class="font-medium underline underline-offset-2" @click="refresh()">Actualizar estado</button>
        </p>
      </template>

      <!-- Error -->
      <section v-else-if="job.status === 'error'" class="card animate-fade-up p-6 text-center sm:p-8" role="alert">
        <div class="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-danger/10 text-danger">
          <CircleAlert class="h-7 w-7" aria-hidden="true" />
        </div>
        <h2 class="mt-4 font-display text-xl font-bold text-ink">La transcripción falló</h2>
        <p class="mx-auto mt-2 max-w-xl text-sm break-words text-muted">{{ job.error || 'Error desconocido.' }}</p>
        <p v-if="job.device" class="mt-2 text-xs text-faint">Motor usado: {{ job.device }} · modelo {{ job.model }}</p>
        <div class="mt-6 flex flex-wrap items-center justify-center gap-2">
          <button
            v-for="option in retryOptions"
            :key="option.id"
            type="button"
            class="btn-primary"
            :disabled="busy"
            :title="option.hint"
            @click="retry(option.id)"
          >
            <RotateCcw class="h-4 w-4" aria-hidden="true" />
            {{ option.label }}
          </button>
          <button
            type="button"
            :class="retryOptions.length === 0 ? 'btn-primary' : 'btn-ghost'"
            :disabled="busy"
            @click="retry()"
          >
            <RotateCcw v-if="retryOptions.length === 0" class="h-4 w-4" aria-hidden="true" />
            {{ retryOptions.length === 0 ? 'Reintentar' : 'Reintentar igual' }}
          </button>
        </div>
        <p class="mt-4 text-xs text-faint">
          El audio sigue guardado: puedes cambiar de motor (por ejemplo, de GPU a CPU) y reintentar sin volver a subirlo.
        </p>
      </section>

      <!-- Cancelled -->
      <section v-else-if="job.status === 'cancelled'" class="card animate-fade-up p-6 text-center sm:p-8">
        <div class="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-surface-hover text-muted">
          <Ban class="h-7 w-7" aria-hidden="true" />
        </div>
        <h2 class="mt-4 font-display text-xl font-bold text-ink">Transcripción cancelada</h2>
        <p class="mx-auto mt-2 max-w-md text-sm text-muted">
          No se guardó ningún texto parcial. Puedes reintentarla con el mismo audio sin volver a subirlo.
        </p>
        <div class="mt-6 flex flex-wrap items-center justify-center gap-2">
          <button
            v-for="option in retryOptions"
            :key="option.id"
            type="button"
            class="btn-primary"
            :disabled="busy"
            :title="option.hint"
            @click="retry(option.id)"
          >
            <RotateCcw class="h-4 w-4" aria-hidden="true" />
            {{ option.label }}
          </button>
          <button
            type="button"
            :class="retryOptions.length === 0 ? 'btn-primary' : 'btn-ghost'"
            :disabled="busy"
            @click="retry()"
          >
            <RotateCcw v-if="retryOptions.length === 0" class="h-4 w-4" aria-hidden="true" />
            {{ retryOptions.length === 0 ? 'Reintentar' : 'Reintentar igual' }}
          </button>
        </div>
      </section>

      <!-- Done -->
      <template v-else-if="job.status === 'done'">
        <section v-if="hasAudio" class="card sticky top-[4.25rem] z-30 p-4 sm:px-5">
          <AudioPlayer
            ref="playerRef"
            :src="audioUrl(job.id)"
            :fallback-duration="job.duration"
            @time="onTime"
            @playing="onPlaying"
          />
        </section>
        <section v-else class="card flex items-center gap-2.5 p-4 text-sm text-muted">
          <Info class="h-4 w-4 shrink-0 text-accent" aria-hidden="true" />
          El audio ya no está disponible para reproducción (se borró al terminar o la retención está desactivada).
        </section>

        <div
          v-if="translationNotice"
          class="flex items-start gap-2.5 rounded-xl border border-line bg-surface px-4 py-3 text-sm text-muted"
        >
          <Info class="mt-0.5 h-4 w-4 shrink-0 text-accent" aria-hidden="true" />
          <p>{{ translationNotice }}</p>
        </div>

        <section class="card overflow-hidden">
          <!-- Toolbar -->
          <div class="flex flex-col gap-3 border-b border-line p-4 sm:p-5">
            <div class="flex flex-wrap items-center justify-between gap-3">
              <div v-if="hasTranslation" class="inline-flex rounded-xl border border-line bg-panel/60 p-1" role="tablist" aria-label="Contenido a mostrar">
                <button
                  type="button"
                  role="tab"
                  :aria-selected="effectiveMode === 'both'"
                  class="rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors"
                  :class="effectiveMode === 'both' ? 'bg-accent-soft text-accent-strong shadow-sm' : 'text-muted hover:text-ink'"
                  @click="mode = 'both'"
                >
                  Bilingüe
                </button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="effectiveMode === 'original'"
                  class="rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors"
                  :class="effectiveMode === 'original' ? 'bg-accent-soft text-accent-strong shadow-sm' : 'text-muted hover:text-ink'"
                  @click="mode = 'original'"
                >
                  Original
                </button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="effectiveMode === 'translation'"
                  class="rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors"
                  :class="effectiveMode === 'translation' ? 'bg-accent-soft text-accent-strong shadow-sm' : 'text-muted hover:text-ink'"
                  @click="mode = 'translation'"
                >
                  Traducción
                </button>
              </div>
              <p v-else class="text-xs font-semibold tracking-wider text-faint uppercase">Transcripción</p>

              <div class="relative min-w-0 flex-1 sm:max-w-xs">
                <Search class="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-faint" aria-hidden="true" />
                <input
                  v-model="query"
                  type="search"
                  class="field py-2 pr-8 pl-9 text-sm"
                  placeholder="Buscar en la transcripción…"
                  aria-label="Buscar en la transcripción"
                />
                <button
                  v-if="query"
                  type="button"
                  class="absolute top-1/2 right-2 -translate-y-1/2 rounded-md p-1 text-faint transition-colors hover:text-ink"
                  aria-label="Limpiar búsqueda"
                  @click="query = ''"
                >
                  <X class="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            </div>

            <div class="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs text-muted">
              <button type="button" role="switch" :aria-checked="showTimestamps" class="flex items-center gap-2" @click="showTimestamps = !showTimestamps">
                <span class="relative h-5 w-9 rounded-full transition-colors" :class="showTimestamps ? 'bg-accent' : 'bg-line-strong'">
                  <span class="absolute top-0.5 left-0.5 h-4 w-4 rounded-full bg-white shadow transition-transform" :class="showTimestamps ? 'translate-x-4' : ''"></span>
                </span>
                Marcas de tiempo
              </button>
              <button v-if="hasAudio" type="button" role="switch" :aria-checked="follow" class="flex items-center gap-2" @click="follow = !follow">
                <span class="relative h-5 w-9 rounded-full transition-colors" :class="follow ? 'bg-accent' : 'bg-line-strong'">
                  <span class="absolute top-0.5 left-0.5 h-4 w-4 rounded-full bg-white shadow transition-transform" :class="follow ? 'translate-x-4' : ''"></span>
                </span>
                Seguir reproducción
              </button>
              <span class="ml-auto text-faint">{{ matchSummary }}</span>
            </div>
          </div>

          <!-- Column headers (desktop, bilingual) -->
          <div
            v-if="effectiveMode === 'both' && hasTranslation"
            class="hidden border-b border-line bg-panel/40 px-4 py-2 text-[10px] font-semibold tracking-wider text-faint uppercase sm:px-5 md:grid md:grid-cols-[auto_1fr] md:gap-4"
          >
            <span v-if="showTimestamps" class="w-[4.6rem] text-center">Tiempo</span>
            <span v-else></span>
            <span class="grid grid-cols-2 gap-6">
              <span>Original</span>
              <span class="md:pl-5">Traducción al inglés</span>
            </span>
          </div>

          <!-- Rows -->
          <div ref="listEl" class="relative max-h-[64vh] overflow-y-auto">
            <div v-if="filteredRows.length === 0" class="px-6 py-14 text-center">
              <div class="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-surface-hover text-faint">
                <FileText v-if="rows.length === 0" class="h-6 w-6" aria-hidden="true" />
                <Search v-else class="h-6 w-6" aria-hidden="true" />
              </div>
              <p class="mt-3 text-sm font-semibold text-ink">
                {{ rows.length === 0 ? 'No se detectó voz en este audio.' : 'Sin coincidencias para tu búsqueda.' }}
              </p>
              <p class="mx-auto mt-1 max-w-sm text-xs text-faint">
                {{
                  rows.length === 0
                    ? 'Prueba con otro modelo (por ejemplo, Large v3 Turbo) o revisa que el audio tenga voz audible.'
                    : 'Prueba con otras palabras o limpia la búsqueda.'
                }}
              </p>
              <button v-if="rows.length > 0" type="button" class="btn-ghost btn-sm mt-4" @click="query = ''">
                Limpiar búsqueda
              </button>
            </div>

            <div
              v-for="row in filteredRows"
              :key="row.key"
              :data-row="row.key"
              class="group border-l-2 px-4 py-3.5 transition-colors duration-200 sm:px-5"
              :class="[
                isActive(row)
                  ? 'border-accent bg-accent-soft'
                  : 'border-transparent ' + (hasAudio ? 'cursor-pointer hover:bg-surface-hover/60' : ''),
              ]"
              @click="onRowClick(row)"
            >
              <div class="flex items-start gap-3 sm:gap-4">
                <button
                  v-if="showTimestamps"
                  type="button"
                  class="mt-0.5 inline-flex w-[4.6rem] shrink-0 items-center justify-center gap-1 rounded-lg border px-1.5 py-1 font-mono text-[11px] tabular-nums transition-colors"
                  :class="
                    isActive(row)
                      ? 'border-accent/40 bg-accent/15 text-accent-strong'
                      : 'border-line bg-surface text-muted hover:border-accent/40 hover:text-accent-strong'
                  "
                  :aria-label="`Ir a ${formatClock(row.start)}`"
                  :title="hasAudio ? `Reproducir desde ${formatClock(row.start)}` : `Empieza en ${formatClock(row.start)}`"
                  @click.stop="seekToRow(row, true)"
                >
                  <Play v-if="isActive(row) && isPlaying" class="h-3 w-3" aria-hidden="true" />
                  <Clock v-else class="h-3 w-3" aria-hidden="true" />
                  {{ formatClock(row.start) }}
                </button>

                <div
                  class="grid min-w-0 flex-1 gap-x-6 gap-y-2"
                  :class="effectiveMode === 'both' && hasTranslation ? 'grid-cols-1 md:grid-cols-2' : 'grid-cols-1'"
                >
                  <!-- Original column -->
                  <div v-if="effectiveMode !== 'translation'" class="min-w-0">
                    <p v-if="row.original" class="text-[15px] leading-relaxed break-words text-ink/95">
                      <template v-for="(part, partIndex) in highlightParts(row.original.text, query)" :key="partIndex">
                        <mark v-if="part.match">{{ part.text }}</mark>
                        <template v-else>{{ part.text }}</template>
                      </template>
                    </p>
                  </div>

                  <!-- Translation column -->
                  <div v-if="effectiveMode !== 'original'" class="min-w-0">
                    <template v-if="row.translation">
                      <span class="mb-1 inline-flex items-center rounded-md bg-accent-soft px-1.5 py-0.5 font-mono text-[9px] font-bold tracking-wider text-accent-strong uppercase md:hidden">
                        EN
                      </span>
                      <p
                        class="text-[15px] leading-relaxed break-words text-ink/85"
                        :class="effectiveMode === 'both' && hasTranslation ? 'md:border-l md:border-line md:pl-5' : 'text-ink/95'"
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
          <div class="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-line px-4 py-3 text-[11px] text-faint sm:px-5">
            <template v-if="hasAudio">
              <span class="flex items-center gap-1.5"><span class="kbd">Espacio</span> reproducir / pausar</span>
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
    opacity 0.16s ease,
    transform 0.16s ease;
}
.pop-enter-from,
.pop-leave-to {
  opacity: 0;
  transform: translateY(-4px) scale(0.98);
}
</style>
