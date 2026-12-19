'use client';

import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react';

import { api, ApiError, describeApiError, fieldErrorFor } from '@/lib/api';
import { ASSET_SOURCE_LABELS, formatBytes, SOURCE_HINTS, UPLOAD_SOURCES } from '@/lib/assetFormat';
import { useBusinessUnit } from '@/lib/businessUnit';
import { fieldErrorText } from '@/lib/fieldErrors';
import { useFocusFirstInvalid } from '@/lib/hooks';
import { PERMISSIONS } from '@/lib/permissions';
import { useSession } from '@/lib/session';
import type { Asset, AssetSource, UploadIntent } from '@/lib/types';
import {
  ACCEPTED_FILE_TYPES,
  defaultTitle,
  formatOf,
  MAX_UPLOAD_BYTES,
  sha256File,
  UploadFailed,
  uploadFile,
} from '@/lib/upload';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass, Panel, SuccessBanner } from '../ui';

type UploadSourceOption = (typeof UPLOAD_SOURCES)[number];

/** The creative project client material is uploaded for: it is bound to that project (DESIGN §5.5). */
export interface UploadProject {
  id: string;
  businessUnitId: string;
}
type Stage = 'idle' | 'hashing' | 'declaring' | 'uploading' | 'completing';

const STAGE_LABELS: Record<Exclude<Stage, 'idle'>, string> = {
  hashing: 'Menghitung sidik file (SHA-256)…',
  declaring: 'Mendaftarkan upload…',
  uploading: 'Mengirim file ke penyimpanan…',
  completing: 'Menyelesaikan upload…',
};

const KIND_LIMITS = `Video maksimal ${formatBytes(MAX_UPLOAD_BYTES.VIDEO)}, gambar ${formatBytes(
  MAX_UPLOAD_BYTES.IMAGE,
)}, audio ${formatBytes(MAX_UPLOAD_BYTES.AUDIO)}.`;

function newKey(): string {
  return crypto.randomUUID();
}

/**
 * The steps of one declared upload already done, so a retry (after a failed or cancelled step) only does
 * what is left: the file is hashed once, and once storage has the bytes only the completion is repeated.
 * A new file or a changed form (a new Idempotency-Key) starts a new job.
 */
interface UploadJob {
  file: File;
  key: string;
  sha256?: string;
  /** Set once storage accepted the bytes for this intent. */
  sentIntentId?: string;
}

function isAbort(error: unknown): boolean {
  return (
    (error instanceof UploadFailed && error.reason === 'aborted') ||
    (error instanceof DOMException && error.name === 'AbortError')
  );
}

/** The banner text for a failed upload; null when the form shows the problem next to a field. */
function describeUploadError(error: unknown, shownAtField: boolean): string | null {
  if (!error || shownAtField) {
    return null;
  }
  if (error instanceof UploadFailed) {
    return error.message;
  }
  if (error instanceof DOMException) {
    return 'File tidak dapat dibaca. Pilih ulang file lalu coba lagi.';
  }
  return describeApiError(error);
}

/** A problem the API would refuse anyway, found before anything is read or sent. */
function localProblem(file: File): string | null {
  const format = formatOf(file.name);
  if (!format) {
    return 'Jenis file tidak didukung. Gunakan MP4, MOV, PNG, JPG, MP3, WAV atau M4A.';
  }
  if (file.size === 0) {
    return 'File kosong.';
  }
  if (file.size > MAX_UPLOAD_BYTES[format.kind]) {
    return `File terlalu besar. ${KIND_LIMITS}`;
  }
  return null;
}

/**
 * Upload form (docs/phase-2/DESIGN.md §4): hash the file in slices, declare it (one Idempotency-Key per
 * declared upload, so a retry reuses the same intent), PUT it to the signed URL, then complete it. The new
 * asset appears as "Diproses" until the media worker has scanned it.
 *
 * With `project`, the form uploads client material for that creative project: the unit is the project's
 * and the source is CLIENT_PROVIDED, so the asset can only be used in that project.
 */
export function UploadPanel({
  onUploaded,
  onAlreadyCompleted,
  project,
}: {
  onUploaded: (asset: Asset) => void;
  /** A retried declaration found the upload already completed (its response was lost): reload the list. */
  onAlreadyCompleted: () => void;
  project?: UploadProject;
}) {
  const { busWith } = useSession();
  const { selected } = useBusinessUnit();
  const uploadUnits = busWith(PERMISSIONS.assetsUpload);
  const units = project ? uploadUnits.filter((unit) => unit.id === project.businessUnitId) : uploadUnits;
  const preferred = units.find((unit) => unit.id === selected)?.id ?? units[0]?.id ?? '';
  const initialSource: AssetSource = project ? 'CLIENT_PROVIDED' : 'OWN';
  const [unitId, setUnitId] = useState(preferred);
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState('');
  const [source, setSource] = useState<AssetSource>(initialSource);
  const [licenseNote, setLicenseNote] = useState('');
  const [stage, setStage] = useState<Stage>('idle');
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState<unknown>(undefined);
  const [uploaded, setUploaded] = useState(false);
  const [idempotencyKey, setIdempotencyKey] = useState(newKey);
  const controller = useRef<AbortController | null>(null);
  const job = useRef<UploadJob | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const formRef = useRef<HTMLFormElement>(null);
  // The callbacks of the latest render: the list's filters may change while a file is being sent.
  const callbacks = useRef({ onUploaded, onAlreadyCompleted });
  useEffect(() => {
    callbacks.current = { onUploaded, onAlreadyCompleted };
  });
  // Leaving the page stops a transfer in progress.
  useEffect(() => () => controller.current?.abort(), []);
  useFocusFirstInvalid(formRef, error);

  if (units.length === 0) {
    return null;
  }

  const busy = stage !== 'idle';
  const problem = file ? localProblem(file) : null;
  // Every declared field is part of the request: a changed form is a new upload with a new key.
  const changed = <T,>(set: (value: T) => void) => (value: T) => {
    set(value);
    setIdempotencyKey(newKey());
    setUploaded(false);
  };

  function chooseFile(event: ChangeEvent<HTMLInputElement>) {
    const chosen = event.target.files?.[0] ?? null;
    setFile(chosen);
    setError(undefined);
    setUploaded(false);
    setIdempotencyKey(newKey());
    if (chosen && (!title.trim() || (file && title === defaultTitle(file.name)))) {
      setTitle(defaultTitle(chosen.name));
    }
  }

  function reset() {
    setFile(null);
    setTitle('');
    setLicenseNote('');
    setSource(initialSource);
    setIdempotencyKey(newKey());
    if (fileInput.current) {
      fileInput.current.value = '';
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const format = file ? formatOf(file.name) : null;
    if (!file || !format || problem || busy) {
      return;
    }
    if (job.current?.file !== file || job.current.key !== idempotencyKey) {
      job.current = { file, key: idempotencyKey };
    }
    const current = job.current;
    const abort = new AbortController();
    controller.current = abort;
    setError(undefined);
    setUploaded(false);
    try {
      let intentId = current.sentIntentId;
      if (!intentId) {
        if (!current.sha256) {
          setStage('hashing');
          setProgress(0);
          current.sha256 = await sha256File(file, (hashed) => setProgress(hashed / file.size), {
            signal: abort.signal,
          });
        }
        // Declared again on a retry: the same key returns the same intent, with a freshly signed URL.
        setStage('declaring');
        const intent = await api.post<UploadIntent>(
          '/api/v1/assets/upload-intents',
          {
            business_unit_id: unitId,
            kind: format.kind,
            filename: file.name,
            mime_type: format.mime,
            size_bytes: file.size,
            sha256: current.sha256,
            title: title.trim(),
            source,
            license_note: licenseNote.trim() ? licenseNote : undefined,
            project_id: project?.id,
          },
          { idempotencyKey: current.key, signal: abort.signal },
        );
        setStage('uploading');
        setProgress(0);
        await uploadFile(intent, file, { onProgress: (sent) => setProgress(sent / file.size), signal: abort.signal });
        current.sentIntentId = intentId = intent.id;
      }
      setStage('completing');
      const asset = await api.post<Asset>(`/api/v1/assets/upload-intents/${intentId}/complete`, undefined, {
        signal: abort.signal,
      });
      job.current = null;
      callbacks.current.onUploaded(asset);
      setUploaded(true);
      reset();
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === 'UPLOAD_ALREADY_COMPLETED') {
        // An earlier try completed it but its answer was lost: the asset exists, so the list is reloaded.
        job.current = null;
        callbacks.current.onAlreadyCompleted();
        setUploaded(true);
        reset();
        return;
      }
      if (caught instanceof ApiError && caught.code === 'UPLOAD_INTENT_EXPIRED') {
        setIdempotencyKey(newKey()); // the old intent is gone: the next try declares a new one
      }
      setError(isAbort(caught) ? new UploadFailed('aborted') : caught);
    } finally {
      controller.current = null;
      setStage('idle');
    }
  }

  const titleError = fieldErrorText(fieldErrorFor(error, 'title'));
  const licenseError = fieldErrorText(fieldErrorFor(error, 'license_note'));
  const fileError =
    problem ??
    fieldErrorText(
      fieldErrorFor(error, 'filename') ??
        fieldErrorFor(error, 'size_bytes') ??
        fieldErrorFor(error, 'mime_type') ??
        fieldErrorFor(error, 'kind'),
    );
  const message = describeUploadError(error, Boolean(titleError || licenseError || fileError));

  return (
    <Panel
      title={project ? 'Upload materi klien' : 'Upload aset'}
      titleId="upload-heading"
      data-testid={project ? 'client-upload-panel' : 'upload-panel'}
    >
      <form ref={formRef} className="grid gap-4 md:grid-cols-2" onSubmit={submit} noValidate>
        <div className="md:col-span-2">
          <label htmlFor="upload-file" className={labelClass}>
            File
          </label>
          <input
            ref={fileInput}
            id="upload-file"
            name="file"
            type="file"
            accept={ACCEPTED_FILE_TYPES}
            className={inputClass}
            onChange={chooseFile}
            disabled={busy}
            aria-invalid={fileError ? true : undefined}
            aria-describedby={fileError ? 'upload-file-error' : 'upload-file-hint'}
          />
          {fileError ? (
            <FieldHint id="upload-file-error" error={fileError} />
          ) : (
            <p id="upload-file-hint" className="mt-1 text-xs text-slate-500">
              MP4, MOV, PNG, JPG, MP3, WAV atau M4A. {KIND_LIMITS} File dipindai antivirus sebelum dapat dipakai.
            </p>
          )}
        </div>
        <div>
          <label htmlFor="upload-bu" className={labelClass}>
            Unit bisnis
          </label>
          <select
            id="upload-bu"
            className={inputClass}
            value={unitId}
            disabled={busy || Boolean(project)}
            onChange={(event) => changed(setUnitId)(event.target.value)}
          >
            {units.map((unit) => (
              <option key={unit.id} value={unit.id}>
                {unit.name}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="upload-source" className={labelClass}>
            Asal &amp; hak pakai
          </label>
          <select
            id="upload-source"
            className={inputClass}
            value={source}
            disabled={busy || Boolean(project)}
            onChange={(event) => changed(setSource)(event.target.value as UploadSourceOption)}
            aria-describedby="upload-source-hint"
          >
            {(project ? (['CLIENT_PROVIDED'] as const) : UPLOAD_SOURCES).map((value) => (
              <option key={value} value={value}>
                {ASSET_SOURCE_LABELS[value]}
              </option>
            ))}
          </select>
          <p id="upload-source-hint" className="mt-1 text-xs text-slate-500">
            {project
              ? 'Materi dari klien hanya dapat dipakai di proyek ini. Hak pakainya tetap perlu dikonfirmasi sebelum delivery.'
              : `${SOURCE_HINTS[source] ?? ''} Materi dari klien diunggah melalui proyek kreatifnya.`}
          </p>
        </div>
        <div className="md:col-span-2">
          <label htmlFor="upload-title" className={labelClass}>
            Judul
          </label>
          <input
            id="upload-title"
            className={inputClass}
            value={title}
            maxLength={200}
            disabled={busy}
            onChange={(event) => changed(setTitle)(event.target.value)}
            aria-invalid={titleError ? true : undefined}
            aria-describedby={titleError ? 'upload-title-error' : undefined}
          />
          <FieldHint id="upload-title-error" error={titleError} />
        </div>
        <div className="md:col-span-2">
          <label htmlFor="upload-license" className={labelClass}>
            Catatan lisensi {source === 'OWN' ? '(opsional)' : '(disarankan)'}
          </label>
          <textarea
            id="upload-license"
            className={`${inputClass} min-h-20`}
            value={licenseNote}
            maxLength={1000}
            disabled={busy}
            onChange={(event) => changed(setLicenseNote)(event.target.value)}
            aria-invalid={licenseError ? true : undefined}
            aria-describedby={licenseError ? 'upload-license-error' : undefined}
          />
          <FieldHint id="upload-license-error" error={licenseError} />
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2 md:col-span-2">
          {busy && stage !== 'completing' ? (
            <button type="button" className={buttonClass.secondary} onClick={() => controller.current?.abort()}>
              Batalkan
            </button>
          ) : null}
          <button type="submit" className={buttonClass.primary} disabled={busy || !file || Boolean(problem) || !title.trim()}>
            {busy ? 'Mengupload…' : 'Upload'}
          </button>
        </div>
        <div className="space-y-2 md:col-span-2" aria-live="polite">
          {busy ? (
            <div data-testid="upload-progress">
              <p id="upload-stage" className="text-sm text-slate-300">
                {STAGE_LABELS[stage]}
              </p>
              {stage === 'hashing' || stage === 'uploading' ? (
                <progress
                  className="mt-2 w-full"
                  max={100}
                  value={Math.round(progress * 100)}
                  aria-labelledby="upload-stage"
                >
                  {Math.round(progress * 100)}%
                </progress>
              ) : null}
            </div>
          ) : null}
          {message ? <ErrorBanner message={message} /> : null}
          {uploaded ? (
            <SuccessBanner
              message={
                project
                  ? 'File terkirim. Materi sedang dipindai dan diproses; pilih dari Asset Library di atas setelah siap (tekan Muat ulang).'
                  : 'File terkirim. Aset sedang dipindai dan diproses; statusnya diperbarui otomatis.'
              }
            />
          ) : null}
        </div>
      </form>
    </Panel>
  );
}
