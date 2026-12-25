<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import {
  AudioLines,
  Ban,
  CircleAlert,
  CircleCheck,
  LoaderCircle,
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

function statusText(item: JobSummary): string {
  if (item.status === 'queued') return 'En cola';
  if (item.status === 'processing') return `Procesando ${formatPercent(item.progress)}`;
  if (item.status === 'error') return 'Error';
  if (item.status === 'cancelled') return 'Cancelada';
  return item.segment_count != null ? pluralize(item.segment_count, 'segmento', 'segmentos') : 'Completada';
}

function statusTextClass(item: JobSummary): string {
  if (item.status === 'error') return 'text-bad';
  if (item.status === 'done') return 'text-ink-2';
  return 'text-ink-3';
}

function iconClass(item: JobSummary): string {
  if (item.status === 'done') return 'text-ok';
  if (item.status === 'error') return 'text-bad';
  if (item.status === 'cancelled') return 'text-ink-3';
  return 'text-ink-2';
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
    <div class="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
      <div class="-mb-px flex flex-wrap items-center gap-1 border-b border-line" role="tablist" aria-label="Filtrar por estado">
        <button
          v-for="entry in filters"
          :key="entry.key"
          type="button"
          role="tab"
          class="tab"
          :aria-selected="filter === entry.key"
          @click="filter = entry.key"
        >
          {{ entry.label }}
          <span class="ml-1.5 text-[12px] font-normal text-ink-3 tabular-nums">{{ entry.count }}</span>
        </button>
      </div>

      <div class="flex items-center gap-2">
        <div class="relative min-w-0 flex-1 sm:w-64">
          <Search class="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-ink-3" aria-hidden="true" />
          <input
            v-model="query"
            type="search"
            class="field h-9 pr-8 pl-9 text-[13px]"
            placeholder="Buscar"
            aria-label="Buscar transcripciones"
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
        <button
          type="button"
          class="icon-btn border border-line"
          aria-label="Actualizar historial"
          title="Actualizar"
          :disabled="loading"
          @click="load(true)"
        >
          <RefreshCw :class="loading ? 'animate-spin' : ''" aria-hidden="true" />
        </button>
      </div>
    </div>

    <p v-if="actionError" class="rounded-[10px] border border-bad/30 bg-bad/10 px-4 py-2.5 text-[13px] text-bad" role="alert">
      {{ actionError }}
    </p>

    <!-- Loading -->
    <div v-if="loading" class="panel overflow-hidden" aria-busy="true" aria-label="Cargando historial">
      <div v-for="index in 4" :key="index" class="flex items-center gap-4 border-b border-line px-5 py-4 last:border-b-0">
        <div class="h-4 w-4 shrink-0 animate-pulse rounded bg-raised-2"></div>
        <div class="flex-1 space-y-2">
          <div class="h-4 w-1/2 animate-pulse rounded bg-raised-2"></div>
          <div class="h-3 w-1/3 animate-pulse rounded bg-raised-2"></div>
        </div>
        <div class="h-8 w-20 animate-pulse rounded bg-raised-2"></div>
      </div>
    </div>

    <!-- Error -->
    <section v-else-if="error" class="panel p-6 sm:p-8" role="alert">
      <p class="flex items-center gap-2 text-[13px] font-medium text-bad">
        <CircleAlert aria-hidden="true" />
        No se pudo cargar el historial
      </p>
      <p class="mt-2 max-w-md text-[14px] leading-[1.55] text-ink-2">{{ error }}</p>
      <button type="button" class="btn-primary btn-sm mt-5" @click="load(true)">
        <RefreshCw aria-hidden="true" />
        Reintentar
      </button>
    </section>

    <!-- Empty (no jobs at all) -->
    <section v-else-if="items.length === 0" class="panel px-6 py-14 text-center">
      <AudioLines class="mx-auto !h-5 !w-5 text-ink-3" aria-hidden="true" />
      <h2 class="mt-3 text-[18px] font-medium text-ink">Aún no hay transcripciones</h2>
      <p class="mx-auto mt-1.5 max-w-sm text-[14px] leading-[1.55] text-ink-2">
        Sube tu primer audio y aparecerá aquí, listo para reproducir, buscar y exportar
      </p>
      <a href="/" class="btn-primary btn-sm mt-6">Transcribir un audio</a>
    </section>

    <!-- Empty (filters) -->
    <section v-else-if="filtered.length === 0" class="panel px-6 py-12 text-center">
      <h2 class="text-[16px] font-medium text-ink">Sin resultados</h2>
      <p class="mt-1.5 text-[14px] text-ink-2">Ninguna transcripción coincide con el filtro o la búsqueda actual</p>
      <button v-if="hasFilters" type="button" class="btn-secondary btn-sm mt-4" @click="clearFilters">
        Limpiar filtros
      </button>
    </section>

    <!-- List -->
    <template v-else>
      <div class="panel overflow-hidden">
        <ul class="divide-y divide-line">
          <li v-for="item in filtered" :key="item.id">
            <div class="flex flex-col gap-3 px-4 py-4 transition-colors duration-150 hover:bg-raised/40 sm:flex-row sm:items-center sm:gap-4 sm:px-5">
              <div class="flex min-w-0 flex-1 items-start gap-3">
                <span class="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center" :class="iconClass(item)">
                  <CircleCheck v-if="item.status === 'done'" aria-hidden="true" />
                  <CircleAlert v-else-if="item.status === 'error'" aria-hidden="true" />
                  <Ban v-else-if="item.status === 'cancelled'" aria-hidden="true" />
                  <LoaderCircle v-else class="animate-spin" aria-hidden="true" />
                </span>
                <div class="min-w-0 flex-1">
                  <a
                    :href="`/t/?id=${encodeURIComponent(item.id)}`"
                    class="block truncate text-[14px] font-medium text-ink transition-colors duration-150 hover:text-accent"
                    :title="item.filename"
                  >
                    {{ item.filename }}
                  </a>
                  <p class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px] leading-[1.5] text-ink-3">
                    <span :title="formatDateTime(item.created_at)">{{ formatRelative(item.created_at) }}</span>
                    <template v-if="item.duration">
                      <span aria-hidden="true">·</span>
                      <span class="tabular-nums">{{ formatDuration(item.duration) }}</span>
                    </template>
                    <template v-if="item.language">
                      <span aria-hidden="true">·</span>
                      <span>{{ languageName(item.language) }} ({{ item.language }})</span>
                    </template>
                    <span aria-hidden="true">·</span>
                    <span>Modelo {{ item.model }}</span>
                    <template v-if="item.device">
                      <span aria-hidden="true">·</span>
                      <span>{{ item.device }}</span>
                    </template>
                  </p>
                  <p v-if="item.status === 'error' && item.error" class="mt-1.5 line-clamp-2 text-[13px] leading-[1.45] break-words text-bad">
                    {{ item.error }}
                  </p>
                </div>
              </div>

              <div class="flex shrink-0 flex-wrap items-center justify-end gap-2 pl-8 sm:pl-0">
                <span class="mr-1 text-[12px] whitespace-nowrap tabular-nums" :class="statusTextClass(item)">
                  {{ statusText(item) }}
                </span>
                <a :href="`/t/?id=${encodeURIComponent(item.id)}`" class="btn-secondary btn-sm">
                  {{ isActive(item) ? 'Ver progreso' : 'Abrir' }}
                </a>
                <template v-if="confirmId === item.id">
                  <button type="button" class="btn-danger btn-sm" :disabled="deletingId === item.id" @click="doDelete(item)">
                    <LoaderCircle v-if="deletingId === item.id" class="animate-spin" aria-hidden="true" />
                    <Trash2 v-else aria-hidden="true" />
                    ¿Eliminar?
                  </button>
                  <button type="button" class="btn-ghost btn-sm" :disabled="deletingId === item.id" @click="confirmId = null">
                    No
                  </button>
                </template>
                <button
                  v-else
                  type="button"
                  class="icon-btn icon-btn-sm hover:!text-bad"
                  :disabled="isActive(item)"
                  :title="isActive(item) ? 'Cancela el trabajo para poder eliminarlo' : 'Eliminar transcripción y audio'"
                  :aria-label="`Eliminar ${item.filename}`"
                  @click="confirmId = item.id"
                >
                  <Trash2 aria-hidden="true" />
                </button>
              </div>
            </div>
          </li>
        </ul>
      </div>

      <div class="flex justify-center pt-1">
        <button
          v-if="items.length < total"
          type="button"
          class="btn-secondary btn-sm"
          :disabled="loadingMore"
          @click="load(false)"
        >
          <LoaderCircle v-if="loadingMore" class="animate-spin" aria-hidden="true" />
          Cargar más ({{ items.length }} de {{ total }})
        </button>
      </div>
    </template>
  </div>
</template>
