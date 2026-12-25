<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import {
  ArrowUpRight,
  AudioLines,
  Ban,
  CircleAlert,
  CircleCheck,
  Clock,
  LoaderCircle,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  X,
} from '@lucide/vue';
import { ApiError, deleteJob, listJobs } from '../lib/api';
import {
  formatDateTime,
  formatDuration,
  formatPercent,
  formatRelative,
  languageName,
  pluralize,
} from '../lib/format';
import { normalizeText } from '../lib/search';
import type { JobSummary } from '../lib/types';

const PAGE_SIZE = 50;
const ACTIVE = ['queued', 'processing'];

type FilterKey = 'all' | 'active' | 'done' | 'failed';

const items = ref<JobSummary[]>([]);
const total = ref(0);
const loading = ref(true);
const loadingMore = ref(false);
const error = ref('');
const actionError = ref('');
const query = ref('');
const filter = ref<FilterKey>('all');
const confirmId = ref<string | null>(null);
const deletingId = ref<string | null>(null);
let pollTimer: number | undefined;

async function load(reset = true): Promise<void> {
  window.clearTimeout(pollTimer);
  if (reset) {
    loading.value = true;
    error.value = '';
  } else {
    loadingMore.value = true;
  }
  try {
    const response = await listJobs({ limit: PAGE_SIZE, offset: reset ? 0 : items.value.length });
    items.value = reset ? response.items : [...items.value, ...response.items];
    total.value = response.total;
    if (items.value.some((item) => ACTIVE.includes(item.status))) {
      pollTimer = window.setTimeout(() => {
        void load(true);
      }, 3000);
    }
  } catch (caught) {
    if (reset) {
      error.value = caught instanceof ApiError ? caught.message : 'No se pudo cargar el historial.';
    }
  } finally {
    loading.value = false;
    loadingMore.value = false;
  }
}

function isActive(item: JobSummary): boolean {
  return ACTIVE.includes(item.status);
}

const counts = computed(() => ({
  all: items.value.length,
  active: items.value.filter(isActive).length,
  done: items.value.filter((item) => item.status === 'done').length,
  failed: items.value.filter((item) => item.status === 'error' || item.status === 'cancelled').length,
}));

const filters = computed<{ key: FilterKey; label: string; count: number }[]>(() => [
  { key: 'all', label: 'Todo', count: counts.value.all },
  { key: 'active', label: 'En curso', count: counts.value.active },
  { key: 'done', label: 'Completadas', count: counts.value.done },
  { key: 'failed', label: 'Con error', count: counts.value.failed },
]);

const filtered = computed(() => {
  const needle = normalizeText(query.value.trim());
  return items.value.filter((item) => {
    if (filter.value === 'active' && !isActive(item)) return false;
    if (filter.value === 'done' && item.status !== 'done') return false;
    if (filter.value === 'failed' && item.status !== 'error' && item.status !== 'cancelled') return false;
    if (!needle) return true;
    const haystack = normalizeText(
      `${item.filename} ${item.language ?? ''} ${languageName(item.language)} ${item.model} ${item.device ?? ''}`,
    );
    return haystack.includes(needle);
  });
});

const hasFilters = computed(() => query.value.trim().length > 0 || filter.value !== 'all');

function clearFilters(): void {
  query.value = '';
  filter.value = 'all';
}

async function doDelete(item: JobSummary): Promise<void> {
  if (deletingId.value) return;
  deletingId.value = item.id;
  actionError.value = '';
  try {
    await deleteJob(item.id);
    items.value = items.value.filter((entry) => entry.id !== item.id);
    total.value = Math.max(0, total.value - 1);
    confirmId.value = null;
  } catch (caught) {
    actionError.value = caught instanceof ApiError ? caught.message : 'No se pudo eliminar la transcripción.';
  } finally {
    deletingId.value = null;
  }
}

function statusBadge(item: JobSummary): string {
  if (item.status === 'queued') return 'En cola';
  if (item.status === 'processing') return `Procesando ${formatPercent(item.progress)}`;
  if (item.status === 'error') return 'Error';
  if (item.status === 'cancelled') return 'Cancelada';
  return item.segment_count != null ? pluralize(item.segment_count, 'segmento', 'segmentos') : 'Completada';
}

function statusBadgeClass(item: JobSummary): string {
  if (isActive(item)) return 'chip chip-accent tabular-nums';
  if (item.status === 'error') return 'chip border-danger/30 bg-danger/10 text-danger';
  if (item.status === 'cancelled') return 'chip text-faint';
  return 'chip';
}

function iconWrapClass(item: JobSummary): string {
  if (item.status === 'done') return 'bg-success/12 text-success';
  if (item.status === 'error') return 'bg-danger/10 text-danger';
  if (item.status === 'cancelled') return 'bg-surface-hover text-faint';
  return 'bg-accent-soft text-accent-strong';
}

onMounted(() => {
  void load(true);
});

onBeforeUnmount(() => {
  window.clearTimeout(pollTimer);
});
</script>

<template>
  <div class="space-y-4">
    <!-- Toolbar -->
    <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div class="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="Filtrar por estado">
        <button
          v-for="entry in filters"
          :key="entry.key"
          type="button"
          role="tab"
          :aria-selected="filter === entry.key"
          class="inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold transition-colors"
          :class="
            filter === entry.key
              ? 'border-accent/40 bg-accent-soft text-accent-strong'
              : 'border-line bg-surface text-muted hover:border-line-strong hover:text-ink'
          "
          @click="filter = entry.key"
        >
          {{ entry.label }}
          <span class="rounded-full bg-panel/70 px-1.5 py-0.5 font-mono text-[10px] text-faint">{{ entry.count }}</span>
        </button>
      </div>

      <div class="flex items-center gap-2">
        <div class="relative min-w-0 flex-1 sm:w-64">
          <Search class="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-faint" aria-hidden="true" />
          <input
            v-model="query"
            type="search"
            class="field py-2 pr-8 pl-9 text-sm"
            placeholder="Buscar por nombre, idioma…"
            aria-label="Buscar transcripciones"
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
        <button
          type="button"
          class="icon-btn border-line bg-surface"
          aria-label="Actualizar historial"
          title="Actualizar"
          :disabled="loading"
          @click="load(true)"
        >
          <RefreshCw class="h-4 w-4" :class="loading ? 'animate-spin' : ''" aria-hidden="true" />
        </button>
      </div>
    </div>

    <p v-if="actionError" class="rounded-xl border border-danger/30 bg-danger/10 px-4 py-2.5 text-sm text-danger" role="alert">
      {{ actionError }}
    </p>

    <!-- Loading -->
    <div v-if="loading" class="space-y-3" aria-busy="true" aria-label="Cargando historial">
      <div v-for="index in 4" :key="index" class="card flex items-center gap-4 p-5">
        <div class="skeleton h-11 w-11 rounded-2xl"></div>
        <div class="flex-1 space-y-2">
          <div class="skeleton h-4 w-1/2"></div>
          <div class="skeleton h-3 w-1/3"></div>
        </div>
        <div class="skeleton h-8 w-24"></div>
      </div>
    </div>

    <!-- Error -->
    <section v-else-if="error" class="card p-8 text-center" role="alert">
      <div class="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-danger/10 text-danger">
        <CircleAlert class="h-7 w-7" aria-hidden="true" />
      </div>
      <h2 class="mt-4 font-display text-xl font-bold text-ink">No se pudo cargar el historial</h2>
      <p class="mx-auto mt-2 max-w-md text-sm text-muted">{{ error }}</p>
      <button type="button" class="btn-primary mt-5" @click="load(true)">
        <RefreshCw class="h-4 w-4" aria-hidden="true" />
        Reintentar
      </button>
    </section>

    <!-- Empty (no jobs at all) -->
    <section v-else-if="items.length === 0" class="card animate-fade-up px-6 py-14 text-center sm:py-16">
      <div class="mx-auto flex h-16 w-16 items-center justify-center rounded-2xl bg-accent-soft text-accent-strong">
        <AudioLines class="h-8 w-8" aria-hidden="true" />
      </div>
      <h2 class="mt-4 font-display text-xl font-bold text-ink">Aún no hay transcripciones</h2>
      <p class="mx-auto mt-2 max-w-sm text-sm text-muted">
        Sube tu primer audio y aparecerá aquí, listo para reproducir, buscar y exportar.
      </p>
      <a href="/" class="btn-primary mt-6">
        <Plus class="h-4 w-4" aria-hidden="true" />
        Transcribir un audio
      </a>
    </section>

    <!-- Empty (filters) -->
    <section v-else-if="filtered.length === 0" class="card px-6 py-12 text-center">
      <div class="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-surface-hover text-faint">
        <Search class="h-6 w-6" aria-hidden="true" />
      </div>
      <h2 class="mt-3 font-display text-lg font-bold text-ink">Sin resultados</h2>
      <p class="mt-1 text-sm text-muted">Ninguna transcripción coincide con el filtro o la búsqueda actual.</p>
      <button v-if="hasFilters" type="button" class="btn-ghost btn-sm mt-4" @click="clearFilters">
        <X class="h-3.5 w-3.5" aria-hidden="true" />
        Limpiar filtros
      </button>
    </section>

    <!-- List -->
    <template v-else>
      <ul class="space-y-3">
        <li v-for="item in filtered" :key="item.id" class="animate-fade-in">
          <div class="card flex flex-col gap-3 p-4 transition-colors duration-200 hover:border-line-strong sm:flex-row sm:items-center sm:gap-4 sm:p-5">
            <div class="flex min-w-0 flex-1 items-center gap-3.5">
              <div class="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl" :class="iconWrapClass(item)">
                <CircleCheck v-if="item.status === 'done'" class="h-5 w-5" aria-hidden="true" />
                <CircleAlert v-else-if="item.status === 'error'" class="h-5 w-5" aria-hidden="true" />
                <Ban v-else-if="item.status === 'cancelled'" class="h-5 w-5" aria-hidden="true" />
                <LoaderCircle v-else class="h-5 w-5 animate-spin" aria-hidden="true" />
              </div>
              <div class="min-w-0">
                <a
                  :href="`/t/?id=${encodeURIComponent(item.id)}`"
                  class="block truncate text-sm font-semibold text-ink transition-colors hover:text-accent-strong sm:text-[15px]"
                  :title="item.filename"
                >
                  {{ item.filename }}
                </a>
                <div class="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-faint">
                  <span :title="formatDateTime(item.created_at)">{{ formatRelative(item.created_at) }}</span>
                  <span v-if="item.duration" class="inline-flex items-center gap-1">
                    <Clock class="h-3 w-3" aria-hidden="true" />
                    {{ formatDuration(item.duration) }}
                  </span>
                  <span v-if="item.language" class="font-mono text-[11px] tracking-wide uppercase">
                    {{ item.language }} · {{ languageName(item.language) }}
                  </span>
                  <span v-if="item.model" class="capitalize">Modelo {{ item.model }}</span>
                  <span v-if="item.device" class="hidden md:inline">{{ item.device }}</span>
                </div>
                <p v-if="item.status === 'error' && item.error" class="mt-1.5 line-clamp-2 text-xs break-words text-danger">
                  {{ item.error }}
                </p>
              </div>
            </div>

            <div class="flex shrink-0 flex-wrap items-center justify-between gap-2 sm:justify-end">
              <span :class="statusBadgeClass(item)">{{ statusBadge(item) }}</span>
              <a :href="`/t/?id=${encodeURIComponent(item.id)}`" class="btn-ghost btn-sm">
                <ArrowUpRight class="h-4 w-4" aria-hidden="true" />
                {{ isActive(item) ? 'Ver progreso' : 'Abrir' }}
              </a>
              <template v-if="confirmId === item.id">
                <button type="button" class="btn-danger btn-sm" :disabled="deletingId === item.id" @click="doDelete(item)">
                  <LoaderCircle v-if="deletingId === item.id" class="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  <Trash2 v-else class="h-3.5 w-3.5" aria-hidden="true" />
                  ¿Eliminar?
                </button>
                <button type="button" class="btn-ghost btn-sm" :disabled="deletingId === item.id" @click="confirmId = null">
                  No
                </button>
              </template>
              <button
                v-else
                type="button"
                class="icon-btn hover:bg-danger/10 hover:text-danger"
                :disabled="isActive(item)"
                :title="isActive(item) ? 'Cancela el trabajo para poder eliminarlo' : 'Eliminar transcripción y audio'"
                :aria-label="`Eliminar ${item.filename}`"
                @click="confirmId = item.id"
              >
                <Trash2 class="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
          </div>
        </li>
      </ul>

      <div class="flex justify-center pt-2">
        <button
          v-if="items.length < total"
          type="button"
          class="btn-ghost btn-sm"
          :disabled="loadingMore"
          @click="load(false)"
        >
          <LoaderCircle v-if="loadingMore" class="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          Cargar más ({{ items.length }} de {{ total }})
        </button>
      </div>
    </template>
  </div>
</template>
