<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import {
  ArrowRight,
  ChevronDown,
  CircleAlert,
  FileAudio,
  Info,
  Languages,
  LoaderCircle,
  RotateCcw,
  Sparkles,
  Upload,
  X,
  Zap,
} from '@lucide/vue';
import { ApiError, cancelJob, createJob, getSystem, retryJob } from '../lib/api';
import { formatBytes, formatDuration, languageName } from '../lib/format';
import { useJobStream } from '../lib/useJobStream';
import type { LanguageInfo, SystemInfo } from '../lib/types';
import JobProgress from './JobProgress.vue';

const COMMON_LANGS = ['es', 'en', 'fr', 'de', 'pt', 'it', 'ja', 'zh', 'ru', 'ar', 'hi', 'ko'];
const DEFAULT_EXTENSIONS = ['mp3', 'm4a', 'wav', 'flac', 'ogg', 'oga', 'opus', 'webm', 'aac', 'mp4'];
const collator = new Intl.Collator('es', { sensitivity: 'base' });

const system = ref<SystemInfo | null>(null);
const systemLoading = ref(true);
const systemError = ref('');

const inputEl = ref<HTMLInputElement | null>(null);
const file = ref<File | null>(null);
const fileError = ref('');
const duration = ref<number | null>(null);
const previewUrl = ref<string | null>(null);
const dragging = ref(false);

const language = ref('auto');
const translate = ref(true);
const engine = ref('auto');
const model = ref('small');

const stage = ref<'idle' | 'uploading' | 'processing' | 'error'>('idle');
const uploadProgress = ref(0);
const actionError = ref('');
const busy = ref(false);

const { job: liveJob, connection, connect, setJob, stop: stopStream, reset: resetStream } = useJobStream();

// ---- system info -----------------------------------------------------------

async function loadSystem(): Promise<void> {
  systemLoading.value = true;
  systemError.value = '';
  try {
    const info = await getSystem();
    system.value = info;
    model.value = info.default_model;
  } catch (error) {
    system.value = null;
    systemError.value =
      error instanceof ApiError ? error.message : 'No se pudo contactar con el servidor de LUNA.';
  } finally {
    systemLoading.value = false;
  }
}

const availableEngines = computed(() => system.value?.engines.filter((item) => item.available) ?? []);
const showEnginePicker = computed(() => availableEngines.value.length > 1);
const defaultEngine = computed(
  () => availableEngines.value.find((item) => item.is_default) ?? availableEngines.value[0] ?? null,
);
const engineOptions = computed(() => {
  const options = [
    {
      id: 'auto',
      title: 'Automático',
      sub: defaultEngine.value?.device_label ?? 'Mejor motor disponible',
      kind: defaultEngine.value?.device_kind ?? 'CPU',
    },
    ...availableEngines.value.map((item) => ({
      id: item.id,
      title: item.device_kind,
      sub: item.device_label,
      kind: item.device_kind,
    })),
  ];
  return options;
});

const allowedExtensions = computed(() => system.value?.limits.allowed_extensions ?? DEFAULT_EXTENSIONS);
const extensionsLabel = computed(() => allowedExtensions.value.map((ext) => ext.toUpperCase()).join(' · '));
const acceptAttr = computed(() => allowedExtensions.value.map((ext) => `.${ext}`).join(','));
const maxMb = computed(() => system.value?.limits.max_upload_mb ?? 250);
const maxDurationMin = computed(() => system.value?.limits.max_duration_minutes ?? 240);
const models = computed(() => system.value?.models ?? []);
const selectedModelNote = computed(() => models.value.find((item) => item.id === model.value)?.note ?? '');

const languageGroups = computed(() => {
  const languages: LanguageInfo[] = system.value?.languages ?? [];
  const frequent = COMMON_LANGS.map((code) => languages.find((item) => item.code === code)).filter(
    (item): item is LanguageInfo => Boolean(item),
  );
  const rest = languages
    .filter((item) => !COMMON_LANGS.includes(item.code))
    .sort((a, b) => collator.compare(languageName(a.code), languageName(b.code)));
  return [
    { label: 'Idiomas frecuentes', items: frequent },
    { label: 'Todos los idiomas', items: rest },
  ].filter((group) => group.items.length > 0);
});

// ---- file selection --------------------------------------------------------

function clearPreview(): void {
  if (previewUrl.value) {
    URL.revokeObjectURL(previewUrl.value);
    previewUrl.value = null;
  }
}

function selectFile(candidate: File): void {
  if (stage.value !== 'idle') return;
  actionError.value = '';
  const ext = candidate.name.includes('.') ? candidate.name.split('.').pop()!.toLowerCase() : '';
  let problem = '';
  if (!allowedExtensions.value.includes(ext)) {
    problem = `Formato no admitido${ext ? ` (.${ext})` : ''}. Usa ${extensionsLabel.value}.`;
  } else if (candidate.size === 0) {
    problem = 'El archivo está vacío.';
  } else if (candidate.size > maxMb.value * 1024 * 1024) {
    problem = `El archivo pesa ${formatBytes(candidate.size)} y el límite es de ${maxMb.value} MB.`;
  }
  clearPreview();
  file.value = candidate;
  fileError.value = problem;
  duration.value = null;
  previewUrl.value = URL.createObjectURL(candidate);

  const probe = new Audio();
  probe.preload = 'metadata';
  probe.src = previewUrl.value;
  probe.onloadedmetadata = () => {
    if (!Number.isFinite(probe.duration)) return;
    duration.value = probe.duration;
    if (!fileError.value && probe.duration > maxDurationMin.value * 60) {
      fileError.value = `El audio dura ${formatDuration(probe.duration)} y el límite es de ${maxDurationMin.value} minutos.`;
    }
  };
}

function openPicker(): void {
  if (stage.value !== 'idle' || busy.value) return;
  inputEl.value?.click();
}

function onInputChange(event: Event): void {
  const target = event.target as HTMLInputElement;
  const chosen = target.files?.[0];
  if (chosen) selectFile(chosen);
  target.value = '';
}

function clearFile(): void {
  if (stage.value !== 'idle') return;
  file.value = null;
  fileError.value = '';
  actionError.value = '';
  duration.value = null;
  clearPreview();
}

function onDragOver(event: DragEvent): void {
  if (stage.value !== 'idle') return;
  event.preventDefault();
  dragging.value = true;
}

function onDragLeave(event: DragEvent): void {
  const related = event.relatedTarget as Node | null;
  if (related && (event.currentTarget as HTMLElement).contains(related)) return;
  dragging.value = false;
}

function onDrop(event: DragEvent): void {
  event.preventDefault();
  dragging.value = false;
  if (stage.value !== 'idle') return;
  const dropped = event.dataTransfer?.files?.[0];
  if (dropped) selectFile(dropped);
}

function onPaste(event: ClipboardEvent): void {
  if (stage.value !== 'idle') return;
  const pasted = Array.from(event.clipboardData?.files ?? [])[0];
  if (pasted) {
    event.preventDefault();
    selectFile(pasted);
  }
}

// ---- submit / progress -----------------------------------------------------

const displayError = computed(() => fileError.value || actionError.value || systemError.value);
const canSubmit = computed(
  () => Boolean(file.value) && !fileError.value && !systemError.value && !systemLoading.value && stage.value === 'idle',
);

async function submit(): Promise<void> {
  if (!canSubmit.value || !file.value) return;
  actionError.value = '';
  uploadProgress.value = 0;
  stage.value = 'uploading';

  const form = new FormData();
  form.append('file', file.value, file.value.name);
  form.append('language', language.value);
  form.append('translate', translate.value ? 'true' : 'false');
  form.append('engine', engine.value);
  form.append('model', model.value);

  try {
    const created = await createJob(form, (ratio) => {
      uploadProgress.value = ratio;
    });
    setJob(created);
    stage.value = 'processing';
    connect(created.id);
  } catch (error) {
    stage.value = 'idle';
    uploadProgress.value = 0;
    actionError.value = error instanceof ApiError ? error.message : 'No se pudo subir el archivo. Inténtalo de nuevo.';
  }
}

watch(
  () => liveJob.value?.status,
  (status) => {
    if (stage.value !== 'processing' || !liveJob.value) return;
    if (status === 'done') {
      const id = liveJob.value.id;
      window.setTimeout(() => {
        window.location.href = `/t/?id=${encodeURIComponent(id)}`;
      }, 500);
    } else if (status === 'error') {
      stage.value = 'error';
      actionError.value = liveJob.value.error ?? 'La transcripción falló.';
    } else if (status === 'cancelled') {
      stopStream();
      resetStream();
      stage.value = 'idle';
      uploadProgress.value = 0;
      actionError.value = '';
    }
  },
);

async function onCancel(): Promise<void> {
  const id = liveJob.value?.id;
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

const retryOptions = computed(() =>
  availableEngines.value
    .filter((item) => item.id !== liveJob.value?.engine)
    .map((item) => ({
      id: item.id,
      label: item.device_kind === 'CPU' ? 'Reintentar en CPU' : 'Reintentar en GPU',
      hint: item.device_label,
    })),
);

async function retry(engineId?: string): Promise<void> {
  const id = liveJob.value?.id;
  if (!id || busy.value) return;
  busy.value = true;
  actionError.value = '';
  try {
    const updated = await retryJob(id, engineId);
    setJob(updated);
    uploadProgress.value = 1;
    stage.value = 'processing';
    connect(id);
  } catch (error) {
    actionError.value = error instanceof ApiError ? error.message : 'No se pudo reintentar el trabajo.';
  } finally {
    busy.value = false;
  }
}

function backToForm(): void {
  resetStream();
  stage.value = 'idle';
  actionError.value = '';
  uploadProgress.value = 0;
}

onMounted(() => {
  void loadSystem();
  window.addEventListener('paste', onPaste);
});

onBeforeUnmount(() => {
  window.removeEventListener('paste', onPaste);
  clearPreview();
});
</script>

<template>
  <div class="w-full">
    <!-- Idle / uploading -->
    <section v-if="stage === 'idle' || stage === 'uploading'" class="card animate-fade-up p-5 sm:p-8">
      <input
        ref="inputEl"
        type="file"
        class="sr-only"
        :accept="acceptAttr"
        tabindex="-1"
        aria-hidden="true"
        @change="onInputChange"
      />

      <!-- Dropzone -->
      <div
        v-if="!file"
        role="button"
        tabindex="0"
        aria-label="Elegir un archivo de audio para transcribir"
        class="group flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed px-4 py-10 text-center transition-all duration-300 sm:py-14"
        :class="
          dragging
            ? 'scale-[1.01] border-accent bg-accent-soft'
            : 'border-line-strong hover:border-accent/70 hover:bg-accent-soft/60'
        "
        @click="openPicker"
        @keydown.enter.prevent="openPicker"
        @keydown.space.prevent="openPicker"
        @dragover="onDragOver"
        @dragleave="onDragLeave"
        @drop="onDrop"
      >
        <div
          class="relative flex h-16 w-16 items-center justify-center rounded-2xl bg-accent-soft text-accent-strong transition-transform duration-300 group-hover:-translate-y-1"
        >
          <Upload class="h-7 w-7" aria-hidden="true" />
          <span class="absolute -top-1.5 -right-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-moon/20 text-moon">
            <Sparkles class="h-3 w-3" aria-hidden="true" />
          </span>
        </div>
        <p class="mt-4 font-display text-lg font-semibold text-ink sm:text-xl">
          {{ dragging ? 'Suelta el audio aquí' : 'Arrastra tu audio aquí' }}
        </p>
        <p class="mt-1.5 text-sm text-muted">
          o haz clic para explorar · también puedes pegarlo con <span class="kbd">Ctrl</span> + <span class="kbd">V</span>
        </p>
        <p class="mt-4 text-xs leading-relaxed text-faint">
          {{ extensionsLabel }} · hasta {{ maxMb }} MB y {{ maxDurationMin }} min
        </p>
        <span class="btn-soft pointer-events-none mt-5">
          <FileAudio class="h-4 w-4" aria-hidden="true" />
          Elegir archivo
        </span>
      </div>

      <!-- Selected file -->
      <div v-else class="flex items-center gap-3 rounded-2xl border border-line bg-panel/60 p-3.5 sm:gap-4 sm:p-4">
        <div class="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-accent-soft text-accent-strong">
          <FileAudio class="h-6 w-6" aria-hidden="true" />
        </div>
        <div class="min-w-0 flex-1">
          <p class="truncate text-sm font-semibold text-ink sm:text-base" :title="file.name">{{ file.name }}</p>
          <p class="mt-0.5 text-xs text-faint">
            {{ formatBytes(file.size) }}
            <template v-if="duration != null"> · {{ formatDuration(duration) }}</template>
            <template v-else> · leyendo duración…</template>
            <template v-if="!fileError"> · listo para transcribir</template>
          </p>
        </div>
        <button
          type="button"
          class="icon-btn"
          aria-label="Quitar archivo"
          title="Quitar archivo"
          :disabled="stage === 'uploading'"
          @click="clearFile"
        >
          <X class="h-4.5 w-4.5" aria-hidden="true" />
        </button>
      </div>

      <!-- Options -->
      <div v-if="file" class="mt-5 grid gap-4 sm:mt-6 sm:grid-cols-2">
        <div>
          <label for="language-select" class="mb-1.5 flex items-center gap-1.5 text-xs font-semibold tracking-wide text-muted uppercase">
            <Languages class="h-3.5 w-3.5" aria-hidden="true" />
            Idioma del audio
          </label>
          <div class="relative">
            <select id="language-select" v-model="language" class="field cursor-pointer appearance-none pr-9">
              <option value="auto">Detectar automáticamente</option>
              <optgroup v-for="group in languageGroups" :key="group.label" :label="group.label">
                <option v-for="item in group.items" :key="item.code" :value="item.code">
                  {{ languageName(item.code) }}
                </option>
              </optgroup>
            </select>
            <ChevronDown class="pointer-events-none absolute top-1/2 right-3 h-4 w-4 -translate-y-1/2 text-faint" aria-hidden="true" />
          </div>
        </div>

        <div>
          <label for="model-select" class="mb-1.5 flex items-center gap-1.5 text-xs font-semibold tracking-wide text-muted uppercase">
            <Zap class="h-3.5 w-3.5" aria-hidden="true" />
            Modelo de Whisper
          </label>
          <div class="relative">
            <select id="model-select" v-model="model" class="field cursor-pointer appearance-none pr-9">
              <option v-for="item in models" :key="item.id" :value="item.id">{{ item.label }}</option>
            </select>
            <ChevronDown class="pointer-events-none absolute top-1/2 right-3 h-4 w-4 -translate-y-1/2 text-faint" aria-hidden="true" />
          </div>
          <p v-if="selectedModelNote" class="mt-1.5 text-xs text-faint">{{ selectedModelNote }}</p>
        </div>

        <div v-if="showEnginePicker" class="sm:col-span-2">
          <p id="engine-label" class="mb-1.5 text-xs font-semibold tracking-wide text-muted uppercase">Motor de transcripción</p>
          <div class="grid gap-2 sm:grid-cols-3" role="group" aria-labelledby="engine-label">
            <button
              v-for="option in engineOptions"
              :key="option.id"
              type="button"
              class="rounded-xl border px-3.5 py-2.5 text-left transition-all duration-200"
              :class="
                engine === option.id
                  ? 'border-accent/60 bg-accent-soft shadow-[0_0_0_3px_var(--accent-soft)]'
                  : 'border-line bg-panel/50 hover:border-line-strong hover:bg-surface-hover'
              "
              :aria-pressed="engine === option.id"
              @click="engine = option.id"
            >
              <span class="flex items-center gap-1.5 text-sm font-semibold text-ink">
                <span class="h-2 w-2 rounded-full" :class="option.kind === 'GPU' ? 'bg-moon' : 'bg-success'"></span>
                {{ option.title }}
              </span>
              <span class="mt-0.5 block truncate text-[11px] text-faint" :title="option.sub">{{ option.sub }}</span>
            </button>
          </div>
        </div>

        <div class="flex items-center justify-between gap-4 rounded-xl border border-line bg-panel/50 px-4 py-3 sm:col-span-2">
          <div class="min-w-0">
            <p class="flex items-center gap-1.5 text-sm font-semibold text-ink">
              <Languages class="h-4 w-4 text-accent" aria-hidden="true" />
              Traducir al inglés
            </p>
            <p class="mt-0.5 text-xs leading-relaxed text-faint">
              Una segunda pasada traduce el texto al inglés. Si el audio ya está en inglés, se omite automáticamente.
            </p>
          </div>
          <button
            type="button"
            role="switch"
            :aria-checked="translate"
            aria-label="Traducir al inglés"
            class="relative h-6 w-11 shrink-0 rounded-full transition-colors duration-200"
            :class="translate ? 'bg-gradient-to-r from-violet-500 to-indigo-500' : 'bg-line-strong'"
            @click="translate = !translate"
          >
            <span
              class="absolute top-0.5 left-0.5 h-5 w-5 rounded-full bg-white shadow-md transition-transform duration-200"
              :class="translate ? 'translate-x-5' : 'translate-x-0'"
            ></span>
          </button>
        </div>
      </div>

      <!-- Error banner -->
      <div
        v-if="displayError"
        class="mt-5 flex items-start gap-2.5 rounded-xl border border-danger/30 bg-danger/10 px-4 py-3 text-sm text-danger"
        role="alert"
      >
        <CircleAlert class="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
        <p class="min-w-0 flex-1 break-words">
          {{ displayError }}
          <button
            v-if="systemError"
            type="button"
            class="ml-1 font-semibold underline underline-offset-2"
            @click="loadSystem"
          >
            Reintentar conexión
          </button>
        </p>
      </div>

      <!-- Submit -->
      <div class="mt-6">
        <button type="button" class="btn-primary w-full py-3.5 text-base" :disabled="!canSubmit" @click="submit">
          <template v-if="stage === 'uploading'">
            <LoaderCircle class="h-5 w-5 animate-spin" aria-hidden="true" />
            Subiendo… {{ Math.round(uploadProgress * 100) }} %
          </template>
          <template v-else-if="systemLoading">
            <LoaderCircle class="h-5 w-5 animate-spin" aria-hidden="true" />
            Comprobando motores…
          </template>
          <template v-else>
            <Sparkles class="h-5 w-5" aria-hidden="true" />
            Transcribir audio
            <ArrowRight class="h-4 w-4 opacity-80" aria-hidden="true" />
          </template>
        </button>
        <div v-if="stage === 'uploading'" class="progress-track mt-3">
          <div class="progress-bar" :style="{ width: `${Math.max(4, uploadProgress * 100)}%` }"></div>
        </div>
        <p class="mt-3 flex items-center justify-center gap-1.5 text-center text-xs text-faint">
          <Info class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>
            Máx. {{ maxMb }} MB · hasta {{ maxDurationMin }} min ·
            {{ system?.keep_audio === false ? 'el audio se borra al terminar' : 'todo se guarda solo en tu servidor local' }}
          </span>
        </p>
      </div>
    </section>

    <!-- Processing -->
    <JobProgress
      v-else-if="stage === 'processing' && liveJob"
      class="animate-fade-up"
      :job="liveJob"
      :connection="connection"
      :system="system"
      @cancel="onCancel"
    />

    <!-- Error -->
    <section v-else-if="stage === 'error'" class="card animate-fade-up p-6 text-center sm:p-8" role="alert">
      <div class="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-danger/10 text-danger">
        <CircleAlert class="h-7 w-7" aria-hidden="true" />
      </div>
      <h2 class="mt-4 font-display text-xl font-bold text-ink">No se pudo completar la transcripción</h2>
      <p class="mx-auto mt-2 max-w-xl text-sm break-words text-muted">
        {{ actionError || liveJob?.error || 'Ocurrió un error desconocido.' }}
      </p>
      <p v-if="liveJob?.device" class="mt-2 text-xs text-faint">
        Motor usado: {{ liveJob.device }} · modelo {{ liveJob.model }}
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
        <button type="button" class="btn-ghost" :disabled="busy" @click="backToForm">Elegir otro audio</button>
      </div>
      <p class="mt-4 text-xs text-faint">
        El audio sigue guardado: puedes cambiar de motor (por ejemplo, de GPU a CPU) y reintentar sin volver a subirlo.
      </p>
    </section>
  </div>
</template>
