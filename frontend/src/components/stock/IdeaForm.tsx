'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { fieldErrorText } from '@/lib/fieldErrors';
import { useFocusFirstInvalid } from '@/lib/hooks';
import { describeStockError, PLATFORM_LABELS, PRIORITY_LABELS, splitList, stockFieldErrorText } from '@/lib/stockFormat';
import { IDEA_PRIORITIES, STOCK_PLATFORM_KEYS, type IdeaPriority, type StockIdea, type StockPlatformKey } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';

const text = (code: string | undefined) => stockFieldErrorText(code, fieldErrorText);

/**
 * Creates an idea (a person's idea starts ACCEPTED) or edits one that is still PROPOSED or ACCEPTED. Every
 * field is untrusted text the API cleans and limits again: titles 1-120 characters, concept 1-2000, notes
 * up to 2000, at most 20 seed keywords without commas.
 */
export function IdeaForm({
  businessUnitId,
  idea,
  onSaved,
  onCancel,
}: {
  businessUnitId: string;
  /** The idea to edit; absent to create one. */
  idea?: StockIdea;
  onSaved: (idea: StockIdea) => void;
  onCancel?: () => void;
}) {
  const prefix = idea ? `idea-edit-${idea.id}` : 'idea-new';
  const [title, setTitle] = useState(idea?.title ?? '');
  const [concept, setConcept] = useState(idea?.concept ?? '');
  const [shotNotes, setShotNotes] = useState(idea?.shot_notes ?? '');
  const [keywords, setKeywords] = useState((idea?.keywords_seed ?? []).join(', '));
  const [platforms, setPlatforms] = useState<string[]>(idea?.target_platforms ?? []);
  const [priority, setPriority] = useState<IdeaPriority | string>(idea?.priority ?? 'MEDIUM');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const formRef = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(formRef, error);
  const fieldErrors = fieldErrorsByName(error);

  function togglePlatform(key: StockPlatformKey, checked: boolean) {
    setPlatforms((current) => (checked ? [...current.filter((entry) => entry !== key), key] : current.filter((entry) => entry !== key)));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(undefined);
    const fields = {
      title,
      concept,
      shot_notes: shotNotes.trim() ? shotNotes : null,
      keywords_seed: splitList(keywords),
      target_platforms: STOCK_PLATFORM_KEYS.filter((key) => platforms.includes(key)),
      priority,
    };
    try {
      const saved = idea
        ? await api.patch<StockIdea>(`/api/v1/stock/ideas/${idea.id}`, { expected_version: idea.version, ...fields })
        : await api.post<StockIdea>('/api/v1/stock/ideas', { business_unit_id: businessUnitId, ...fields });
      onSaved(saved);
      if (!idea) {
        setTitle('');
        setConcept('');
        setShotNotes('');
        setKeywords('');
        setPlatforms([]);
        setPriority('MEDIUM');
      }
    } catch (caught) {
      setError(caught);
    } finally {
      setSubmitting(false);
    }
  }

  const describedBy = (name: string) => (fieldErrors[name] ? `${prefix}-${name}-error` : undefined);

  return (
    <form ref={formRef} className="grid gap-4 md:grid-cols-2" onSubmit={submit} noValidate>
      <div>
        <label htmlFor={`${prefix}-title`} className={labelClass}>
          Judul ide
        </label>
        <input
          id={`${prefix}-title`}
          className={inputClass}
          value={title}
          maxLength={120}
          required
          onChange={(event) => setTitle(event.target.value)}
          aria-invalid={fieldErrors.title ? true : undefined}
          aria-describedby={describedBy('title')}
        />
        <FieldHint id={`${prefix}-title-error`} error={text(fieldErrors.title)} />
      </div>
      <div>
        <label htmlFor={`${prefix}-priority`} className={labelClass}>
          Prioritas
        </label>
        <select
          id={`${prefix}-priority`}
          className={inputClass}
          value={priority}
          onChange={(event) => setPriority(event.target.value)}
        >
          {IDEA_PRIORITIES.map((value) => (
            <option key={value} value={value}>
              {PRIORITY_LABELS[value]}
            </option>
          ))}
        </select>
      </div>
      <div className="md:col-span-2">
        <label htmlFor={`${prefix}-concept`} className={labelClass}>
          Konsep
        </label>
        <textarea
          id={`${prefix}-concept`}
          className={`${inputClass} min-h-20`}
          value={concept}
          maxLength={2000}
          required
          onChange={(event) => setConcept(event.target.value)}
          aria-invalid={fieldErrors.concept ? true : undefined}
          aria-describedby={describedBy('concept')}
        />
        <FieldHint id={`${prefix}-concept-error`} error={text(fieldErrors.concept)} />
      </div>
      <div className="md:col-span-2">
        <label htmlFor={`${prefix}-shot-notes`} className={labelClass}>
          Catatan pengambilan gambar (opsional)
        </label>
        <textarea
          id={`${prefix}-shot-notes`}
          className={`${inputClass} min-h-16`}
          value={shotNotes}
          maxLength={2000}
          onChange={(event) => setShotNotes(event.target.value)}
          aria-invalid={fieldErrors.shot_notes ? true : undefined}
          aria-describedby={describedBy('shot_notes')}
        />
        <FieldHint id={`${prefix}-shot_notes-error`} error={text(fieldErrors.shot_notes)} />
      </div>
      <div>
        <label htmlFor={`${prefix}-keywords`} className={labelClass}>
          Kata kunci awal (pisahkan dengan koma, maks. 20)
        </label>
        <input
          id={`${prefix}-keywords`}
          className={inputClass}
          value={keywords}
          onChange={(event) => setKeywords(event.target.value)}
          aria-invalid={fieldErrors.keywords_seed ? true : undefined}
          aria-describedby={describedBy('keywords_seed')}
        />
        <FieldHint id={`${prefix}-keywords_seed-error`} error={text(fieldErrors.keywords_seed)} />
      </div>
      <fieldset>
        <legend className={labelClass}>Marketplace tujuan</legend>
        <div className="flex flex-wrap gap-4 text-sm text-slate-200">
          {STOCK_PLATFORM_KEYS.map((key) => (
            <label key={key} className="inline-flex items-center gap-2">
              <input
                type="checkbox"
                checked={platforms.includes(key)}
                onChange={(event) => togglePlatform(key, event.target.checked)}
              />
              {PLATFORM_LABELS[key]}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="flex flex-wrap items-center justify-end gap-2 md:col-span-2">
        {onCancel ? (
          <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={submitting}>
            Batal
          </button>
        ) : null}
        <button type="submit" className={buttonClass.primary} disabled={submitting || !title.trim() || !concept.trim()}>
          {submitting ? 'Menyimpan…' : idea ? 'Simpan ide' : 'Tambah ide'}
        </button>
      </div>
      {error ? (
        <div className="md:col-span-2">
          <ErrorBanner message={describeStockError(error)} />
        </div>
      ) : null}
    </form>
  );
}
