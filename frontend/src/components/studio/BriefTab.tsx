'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api, ApiError } from '@/lib/api';
import { fieldErrorText } from '@/lib/fieldErrors';
import { formatDateTime } from '@/lib/format';
import { useFocusFirstInvalid, usePaginatedList } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import { describeStudioError, own, PROFILE_LABELS, profileLabel } from '@/lib/studioFormat';
import { RENDER_PROFILES, type Brief, type BriefApproval, type RenderProfile } from '@/lib/types';

import {
  buttonClass,
  Chip,
  EmptyState,
  ErrorBanner,
  FieldHint,
  inputClass,
  labelClass,
  LoadingState,
  Panel,
  SuccessBanner,
  UntrustedText,
} from '../ui';
import type { ProjectTabProps } from './ProjectView';

const MAX_KEY_MESSAGES = 5;

/** Brief-specific field codes; the rest are the shared ones. */
const BRIEF_FIELD_TEXT: Record<string, string> = {
  out_of_range: 'Durasi 5–180 detik.',
  unsupported: 'Format tidak didukung.',
  int_type: 'Isi dengan bilangan bulat.',
  int_parsing: 'Isi dengan bilangan bulat.',
};

/** The code of the field error on exactly `field` (not on its items). */
function exactError(error: unknown, field: string): string | undefined {
  return error instanceof ApiError ? error.fieldErrors.find((item) => item.field === field)?.code : undefined;
}

function fieldText(error: unknown, field: string, special: Record<string, string> = {}): string | undefined {
  const code = exactError(error, field);
  return code ? (own(special, code) ?? own(BRIEF_FIELD_TEXT, code) ?? fieldErrorText(code)) : undefined;
}

function BriefCard({ brief, current }: { brief: Brief; current: boolean }) {
  const approved = brief.status === 'APPROVED';
  return (
    <article className="space-y-4" data-testid="brief-card" data-brief-id={brief.id}>
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-base font-semibold text-white">Brief v{brief.version_number}</h3>
        <Chip tone={approved ? (current ? 'success' : 'neutral') : 'info'}>
          <span data-testid="brief-status">{approved ? (current ? 'Disetujui' : 'Pernah disetujui') : 'Draf'}</span>
        </Chip>
        {brief.created_by_run_id ? <Chip tone="violet">Draf agent</Chip> : null}
      </div>
      <p className="text-xs text-slate-400">
        Ditulis {visibleText(brief.created_by.display_name)}, {formatDateTime(brief.created_at)}
        {brief.approved_by && brief.approved_at
          ? ` · disetujui ${visibleText(brief.approved_by.display_name)}, ${formatDateTime(brief.approved_at)}`
          : ''}
      </p>
      <dl className="grid gap-4 md:grid-cols-2">
        <div className="md:col-span-2">
          <dt className="text-xs uppercase tracking-wide text-slate-400">Tujuan</dt>
          <dd>
            <UntrustedText text={brief.objective} testId="brief-objective" />
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase tracking-wide text-slate-400">Audiens</dt>
          <dd>
            <UntrustedText text={brief.audience} />
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase tracking-wide text-slate-400">Durasi target · format</dt>
          <dd className="text-sm text-slate-200">
            {brief.target_duration_seconds} detik ·{' '}
            {profileLabel(brief.profile)}
          </dd>
        </div>
        <div className="md:col-span-2">
          <dt className="text-xs uppercase tracking-wide text-slate-400">Pesan kunci</dt>
          <dd>
            <ol className="mt-1 list-decimal space-y-1 pl-5 text-sm text-slate-200" data-testid="brief-key-messages">
              {brief.key_messages.map((message, index) => (
                <li key={index} className="break-words">
                  {visibleText(message)}
                </li>
              ))}
            </ol>
          </dd>
        </div>
        {brief.style_notes ? (
          <div className="md:col-span-2">
            <dt className="text-xs uppercase tracking-wide text-slate-400">Catatan gaya</dt>
            <dd>
              <UntrustedText text={brief.style_notes} />
            </dd>
          </div>
        ) : null}
      </dl>
    </article>
  );
}

function BriefForm({
  projectId,
  base,
  onCreated,
  onCancel,
}: {
  projectId: string;
  base: Brief | undefined;
  onCreated: (brief: Brief) => void;
  onCancel: () => void;
}) {
  const [objective, setObjective] = useState(base?.objective ?? '');
  const [audience, setAudience] = useState(base?.audience ?? '');
  const [messages, setMessages] = useState<string[]>(base?.key_messages.length ? [...base.key_messages] : ['']);
  const [duration, setDuration] = useState(String(base?.target_duration_seconds ?? 30));
  const [profile, setProfile] = useState<RenderProfile>(
    (RENDER_PROFILES as readonly string[]).includes(base?.profile ?? '') ? (base?.profile as RenderProfile) : 'landscape_1080p',
  );
  const [styleNotes, setStyleNotes] = useState(base?.style_notes ?? '');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const formRef = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(formRef, error);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(undefined);
    // Empty message boxes are dropped from the form too, so `key_messages.N` errors name the right box.
    const kept = messages.filter((message) => message.trim());
    setMessages(kept.length > 0 ? kept : ['']);
    try {
      const seconds = Number(duration);
      const brief = await api.post<Brief>(`/api/v1/creative-projects/${projectId}/briefs`, {
        objective,
        audience,
        key_messages: kept.map((message) => message.trim()),
        // Not a whole number: sent as typed so the API names the field.
        target_duration_seconds: Number.isInteger(seconds) ? seconds : duration,
        profile,
        style_notes: styleNotes.trim() ? styleNotes : null,
      });
      onCreated(brief);
    } catch (caught) {
      setError(caught);
      setSubmitting(false);
    }
  }

  const objectiveError = fieldText(error, 'objective', { too_short: 'Wajib diisi.' });
  const audienceError = fieldText(error, 'audience');
  const messagesError = fieldText(error, 'key_messages', {
    too_short: 'Isi minimal satu pesan kunci.',
    too_long: `Maksimal ${MAX_KEY_MESSAGES} pesan kunci.`,
  });
  const durationError = fieldText(error, 'target_duration_seconds', {
    greater_than_equal: 'Durasi 5–180 detik.',
    less_than_equal: 'Durasi 5–180 detik.',
  });
  const profileError = fieldText(error, 'profile');
  const notesError = fieldText(error, 'style_notes');
  const shownAtField = Boolean(
    objectiveError ||
      audienceError ||
      messagesError ||
      durationError ||
      profileError ||
      notesError ||
      messages.some((_, index) => exactError(error, `key_messages.${index}`)),
  );

  return (
    <form ref={formRef} className="grid gap-4 md:grid-cols-2" onSubmit={submit} noValidate data-testid="brief-form">
      <div className="md:col-span-2">
        <label htmlFor="brief-objective" className={labelClass}>
          Tujuan video
        </label>
        <textarea
          id="brief-objective"
          className={`${inputClass} min-h-24`}
          value={objective}
          maxLength={1000}
          onChange={(event) => setObjective(event.target.value)}
          aria-invalid={objectiveError ? true : undefined}
          aria-describedby={objectiveError ? 'brief-objective-error' : undefined}
        />
        <FieldHint id="brief-objective-error" error={objectiveError} />
      </div>
      <div className="md:col-span-2">
        <label htmlFor="brief-audience" className={labelClass}>
          Audiens
        </label>
        <input
          id="brief-audience"
          className={inputClass}
          value={audience}
          maxLength={200}
          onChange={(event) => setAudience(event.target.value)}
          aria-invalid={audienceError ? true : undefined}
          aria-describedby={audienceError ? 'brief-audience-error' : undefined}
        />
        <FieldHint id="brief-audience-error" error={audienceError} />
      </div>
      <fieldset className="md:col-span-2" aria-describedby={messagesError ? 'brief-messages-error' : undefined}>
        <legend className={labelClass}>Pesan kunci (1–{MAX_KEY_MESSAGES})</legend>
        <div className="space-y-2">
          {messages.map((message, index) => {
            const itemError = fieldText(error, `key_messages.${index}`);
            return (
              <div key={index}>
                <div className="flex gap-2">
                  <label htmlFor={`brief-message-${index}`} className="sr-only">
                    Pesan kunci {index + 1}
                  </label>
                  <input
                    id={`brief-message-${index}`}
                    className={inputClass}
                    value={message}
                    maxLength={200}
                    onChange={(event) =>
                      setMessages((current) => current.map((item, position) => (position === index ? event.target.value : item)))
                    }
                    aria-invalid={itemError ? true : undefined}
                    aria-describedby={itemError ? `brief-message-${index}-error` : undefined}
                  />
                  {messages.length > 1 ? (
                    <button
                      type="button"
                      className={buttonClass.ghost}
                      onClick={() => setMessages((current) => current.filter((_, position) => position !== index))}
                    >
                      Hapus
                      <span className="sr-only"> pesan kunci {index + 1}</span>
                    </button>
                  ) : null}
                </div>
                <FieldHint id={`brief-message-${index}-error`} error={itemError} />
              </div>
            );
          })}
        </div>
        {messages.length < MAX_KEY_MESSAGES ? (
          <button type="button" className={`${buttonClass.secondary} mt-2`} onClick={() => setMessages((current) => [...current, ''])}>
            Tambah pesan kunci
          </button>
        ) : null}
        <FieldHint id="brief-messages-error" error={messagesError} />
      </fieldset>
      <div>
        <label htmlFor="brief-duration" className={labelClass}>
          Durasi target (detik, 5–180)
        </label>
        <input
          id="brief-duration"
          type="number"
          inputMode="numeric"
          min={5}
          max={180}
          step={1}
          className={inputClass}
          value={duration}
          onChange={(event) => setDuration(event.target.value)}
          aria-invalid={durationError ? true : undefined}
          aria-describedby={durationError ? 'brief-duration-error' : undefined}
        />
        <FieldHint id="brief-duration-error" error={durationError} />
      </div>
      <div>
        <label htmlFor="brief-profile" className={labelClass}>
          Format
        </label>
        <select
          id="brief-profile"
          className={inputClass}
          value={profile}
          onChange={(event) => setProfile(event.target.value as RenderProfile)}
          aria-invalid={profileError ? true : undefined}
          aria-describedby={profileError ? 'brief-profile-error' : undefined}
        >
          {RENDER_PROFILES.map((value) => (
            <option key={value} value={value}>
              {PROFILE_LABELS[value]}
            </option>
          ))}
        </select>
        <FieldHint id="brief-profile-error" error={profileError} />
      </div>
      <div className="md:col-span-2">
        <label htmlFor="brief-style" className={labelClass}>
          Catatan gaya (opsional)
        </label>
        <textarea
          id="brief-style"
          className={`${inputClass} min-h-20`}
          value={styleNotes}
          maxLength={1000}
          onChange={(event) => setStyleNotes(event.target.value)}
          aria-invalid={notesError ? true : undefined}
          aria-describedby={notesError ? 'brief-style-error' : undefined}
        />
        <FieldHint id="brief-style-error" error={notesError} />
      </div>
      <div className="flex flex-wrap items-center justify-end gap-2 md:col-span-2">
        <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={submitting}>
          Batal
        </button>
        <button type="submit" className={buttonClass.primary} disabled={submitting || !objective.trim()}>
          {submitting ? 'Menyimpan…' : 'Simpan sebagai draf'}
        </button>
      </div>
      {error && !shownAtField ? (
        <div className="md:col-span-2">
          <ErrorBanner message={describeStudioError(error)} />
        </div>
      ) : null}
    </form>
  );
}

export function BriefTab({ project, can, onProjectChanged }: ProjectTabProps) {
  const list = usePaginatedList<Brief>(`/api/v1/creative-projects/${project.id}/briefs`, { limit: 20 });
  const { prepend, update } = list;
  const [writing, setWriting] = useState(false);
  const [approving, setApproving] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [notice, setNotice] = useState<string | null>(null);
  const latest = list.items[0];
  const older = list.items.slice(1);
  const canWrite = can.edit && !can.finalized;
  const canApprove = can.approve && !can.finalized && latest?.status === 'DRAFT';

  async function approve(brief: Brief) {
    setApproving(true);
    setError(undefined);
    setNotice(null);
    try {
      const result = await api.post<BriefApproval>(`/api/v1/creative-projects/${project.id}/briefs/${brief.id}/approve`);
      update((item) => (item.id === result.brief.id ? result.brief : item));
      onProjectChanged(result.project);
      setNotice(`Brief v${result.brief.version_number} disetujui.`);
    } catch (caught) {
      setError(caught);
    } finally {
      setApproving(false);
    }
  }

  return (
    <div className="space-y-6">
      <Panel
        title="Brief"
        titleId="brief-heading"
        actions={
          canWrite && !writing ? (
            <button
              type="button"
              className={buttonClass.secondary}
              onClick={() => {
                setWriting(true);
                setNotice(null);
              }}
            >
              {latest ? 'Tulis versi baru' : 'Tulis brief'}
            </button>
          ) : null
        }
      >
        {writing ? (
          <BriefForm
            projectId={project.id}
            base={latest}
            onCancel={() => setWriting(false)}
            onCreated={(brief) => {
              prepend(brief, (loaded) => loaded.id === brief.id);
              setWriting(false);
              setNotice(`Brief v${brief.version_number} tersimpan sebagai draf.${can.approve ? '' : ' Minta pemegang izin approval kreatif untuk menyetujuinya.'}`);
            }}
          />
        ) : list.loading ? (
          <LoadingState label="Memuat brief…" />
        ) : list.error ? (
          <ErrorBanner message={describeStudioError(list.error)} />
        ) : !latest ? (
          <EmptyState>Belum ada brief. Brief berisi tujuan, audiens, pesan kunci, durasi, dan format video.</EmptyState>
        ) : (
          <div className="space-y-4">
            <BriefCard brief={latest} current={latest.id === project.approved_brief_id} />
            {canApprove ? (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-white/10 bg-white/5 px-4 py-3">
                <p className="text-sm text-slate-300">
                  Brief ini belum disetujui. Storyboard baru dapat disusun setelah brief disetujui.
                </p>
                <button type="button" className={buttonClass.primary} onClick={() => void approve(latest)} disabled={approving}>
                  {approving ? 'Menyetujui…' : `Setujui brief v${latest.version_number}`}
                </button>
              </div>
            ) : latest.status === 'DRAFT' && !can.approve ? (
              <p className="text-sm text-slate-400">Menunggu persetujuan pemegang izin approval kreatif.</p>
            ) : null}
          </div>
        )}
        <div className="mt-4 space-y-2" aria-live="polite">
          {error ? <ErrorBanner message={describeStudioError(error)} /> : null}
          {notice ? <SuccessBanner message={notice} /> : null}
        </div>
      </Panel>

      {older.length > 0 ? (
        <Panel title="Versi sebelumnya" titleId="brief-history-heading">
          <ul className="space-y-6 divide-y divide-white/10" data-testid="brief-history">
            {older.map((brief) => (
              <li key={brief.id} className="pt-6 first:pt-0">
                <BriefCard brief={brief} current={brief.id === project.approved_brief_id} />
              </li>
            ))}
          </ul>
          {list.nextCursor ? (
            <div className="mt-4 flex justify-center">
              <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
                {list.loadingMore ? 'Memuat…' : 'Muat lagi'}
              </button>
            </div>
          ) : null}
        </Panel>
      ) : null}
    </div>
  );
}
