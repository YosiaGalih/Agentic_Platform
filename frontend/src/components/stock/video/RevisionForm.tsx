'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { useFocusFirstInvalid } from '@/lib/hooks';
import type { StockVideo, StockVideoVersion } from '@/lib/types';
import { describeVideoError, pageIsBehind, videoFieldErrorText } from '@/lib/videoFormat';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../../ui';
import { VideoEstimate } from './VideoEstimate';

/** What the form starts with, when a note asks for it. */
export interface RevisionDraft {
  text: string;
  scene: number | null;
}

/**
 * One sentence makes the next version from the version on screen. Scenes it does not touch are copied, so they
 * cost nothing and look the same. One Idempotency-Key per request as it stands, like a new video.
 */
export function RevisionForm({
  video,
  base,
  draft,
  onStarted,
  onBehind,
}: {
  video: StockVideo;
  base: StockVideoVersion;
  draft: RevisionDraft;
  onStarted: (video: StockVideo) => void;
  /** The refusal says that the page shows an older state. */
  onBehind: () => void;
}) {
  const [text, setText] = useState(draft.text);
  const [scene, setScene] = useState<number | null>(draft.scene);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const request = useRef<{ body: string; key: string } | null>(null);
  const formRef = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(formRef, error);
  const fieldErrors = fieldErrorsByName(error);
  const next = Math.max(...video.versions.map((version) => version.number)) + 1;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = { base_version_id: base.id, text, scene };
    const body = JSON.stringify(fields);
    if (request.current?.body !== body) {
      request.current = { body, key: crypto.randomUUID() };
    }
    setSubmitting(true);
    setError(undefined);
    try {
      onStarted(
        await api.post<StockVideo>(`/api/v1/stock/videos/${video.id}/versions`, fields, { idempotencyKey: request.current.key }),
      );
    } catch (caught) {
      setError(caught);
      setSubmitting(false);
      if (pageIsBehind(caught)) {
        onBehind();
      }
    }
  }

  return (
    <form ref={formRef} className="space-y-3" onSubmit={submit} noValidate>
      <div>
        <label htmlFor="revision-text" className={labelClass}>
          Apa yang perlu diperbaiki?
        </label>
        <textarea
          id="revision-text"
          className={`${inputClass} min-h-24`}
          value={text}
          maxLength={2000}
          placeholder="Contoh: gelasnya lebih besar, dan susunya dituang pelan-pelan."
          onChange={(event) => setText(event.target.value)}
          aria-invalid={fieldErrors.text ? true : undefined}
          aria-describedby={fieldErrors.text ? 'revision-text-error' : undefined}
        />
        <FieldHint id="revision-text-error" error={videoFieldErrorText(fieldErrors.text)} />
      </div>
      <div className="sm:w-64">
        <label htmlFor="revision-scene" className={labelClass}>
          Tentang adegan
        </label>
        <select
          id="revision-scene"
          className={inputClass}
          value={scene ?? ''}
          onChange={(event) => setScene(event.target.value ? Number(event.target.value) : null)}
          aria-invalid={fieldErrors.scene ? true : undefined}
          aria-describedby={fieldErrors.scene ? 'revision-scene-error' : undefined}
        >
          <option value="">Seluruh video</option>
          {base.scenes.map((one) => (
            <option key={one.position} value={one.position}>
              Adegan {one.position}
            </option>
          ))}
        </select>
        <FieldHint id="revision-scene-error" error={videoFieldErrorText(fieldErrors.scene)} />
      </div>
      {error && Object.keys(fieldErrors).length === 0 ? <ErrorBanner message={describeVideoError(error)} /> : null}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <VideoEstimate businessUnitId={video.business_unit_id} seconds={null} baseVersionId={base.id} />
        <button type="submit" className={buttonClass.primary} disabled={submitting || text.trim() === ''}>
          {submitting ? 'Memulai…' : `Buat versi ${next} dari versi ${base.number}`}
        </button>
      </div>
    </form>
  );
}
