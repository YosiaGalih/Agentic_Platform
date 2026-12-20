'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { fieldErrorText } from '@/lib/fieldErrors';
import { formatDateTime } from '@/lib/format';
import { useFocusFirstInvalid } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import { describeStockError, stockFieldErrorText } from '@/lib/stockFormat';
import type { StockItemDetail } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';

const text = (code: string | undefined) => stockFieldErrorText(code, fieldErrorText);

type Answer = 'yes' | 'no' | '';
const answerOf = (value: boolean | null): Answer => (value === null ? '' : value ? 'yes' : 'no');

function YesNo({
  name,
  legend,
  hint,
  value,
  onChange,
  disabled,
}: {
  name: string;
  legend: string;
  hint: string;
  value: Answer;
  onChange: (value: Answer) => void;
  disabled: boolean;
}) {
  return (
    <fieldset>
      <legend className={labelClass}>{legend}</legend>
      <p className="mb-2 text-xs text-slate-400">{hint}</p>
      <div className="flex gap-4 text-sm text-slate-200">
        {(['yes', 'no'] as const).map((option) => (
          <label key={option} className="inline-flex items-center gap-2">
            <input
              type="radio"
              name={name}
              value={option}
              checked={value === option}
              onChange={() => onChange(option)}
              disabled={disabled}
            />
            {option === 'yes' ? 'Ya' : 'Tidak'}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

/**
 * A person attests what the clip shows (DESIGN section 5.2): identifiable people or property, the releases on
 * file, and whether it was made with AI. The material's AI flag cannot be switched off (the API refuses with
 * AI_FLAG_DERIVED); an AI clip names its generator. Saving replaces every fact at once.
 */
export function ContentFactsForm({
  item,
  canEdit,
  onSaved,
}: {
  item: StockItemDetail;
  canEdit: boolean;
  onSaved: (item: StockItemDetail) => void;
}) {
  const facts = item.content;
  const [people, setPeople] = useState<Answer>(answerOf(facts.has_identifiable_people));
  const [property, setProperty] = useState<Answer>(answerOf(facts.has_identifiable_property));
  const [releases, setReleases] = useState(facts.release_names.join('\n'));
  const [note, setNote] = useState(facts.content_note ?? '');
  const [ai, setAi] = useState(facts.ai_generated);
  const [aiTool, setAiTool] = useState(facts.ai_tool ?? '');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const formRef = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(formRef, error);
  const fieldErrors = fieldErrorsByName(error);
  const disabled = !canEdit || submitting;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(undefined);
    const body: Record<string, unknown> = {
      expected_version: item.version,
      has_identifiable_people: people === 'yes',
      has_identifiable_property: property === 'yes',
      release_names: releases
        .split('\n')
        .map((entry) => entry.trim())
        .filter((entry) => entry.length > 0),
      content_note: note.trim() ? note : null,
      ai_generated: ai,
    };
    if (ai) {
      body.ai_tool = aiTool;
    }
    try {
      onSaved(await api.patch<StockItemDetail>(`/api/v1/stock/items/${item.id}/facts`, body));
    } catch (caught) {
      setError(caught);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form ref={formRef} className="space-y-4" onSubmit={submit} noValidate data-testid="content-facts-form">
      {facts.updated_at ? (
        <p className="text-xs text-slate-400">
          Terakhir diisi {visibleText(facts.updated_by?.display_name ?? 'sistem')}, {formatDateTime(facts.updated_at)}.
        </p>
      ) : (
        <p className="text-xs text-amber-200">Fakta konten belum diisi; checklist gagal sampai seseorang mengisinya.</p>
      )}
      <div className="grid gap-4 md:grid-cols-2">
        <YesNo
          name={`people-${item.id}`}
          legend="Orang teridentifikasi"
          hint="Wajah atau ciri yang membuat seseorang dikenali."
          value={people}
          onChange={setPeople}
          disabled={disabled}
        />
        <YesNo
          name={`property-${item.id}`}
          legend="Properti teridentifikasi"
          hint="Termasuk logo dan merek, juga milik KOPI BUKA TUTUP."
          value={property}
          onChange={setProperty}
          disabled={disabled}
        />
      </div>
      <div>
        <label htmlFor={`releases-${item.id}`} className={labelClass}>
          Nama release di akun marketplace (satu per baris, maks. 10)
        </label>
        <textarea
          id={`releases-${item.id}`}
          className={`${inputClass} min-h-16`}
          value={releases}
          onChange={(event) => setReleases(event.target.value)}
          disabled={disabled}
          aria-invalid={fieldErrors.release_names ? true : undefined}
          aria-describedby={fieldErrors.release_names ? `releases-${item.id}-error` : undefined}
        />
        <FieldHint id={`releases-${item.id}-error`} error={text(fieldErrors.release_names)} />
      </div>
      <div>
        <label htmlFor={`note-${item.id}`} className={labelClass}>
          Catatan isi klip (opsional)
        </label>
        <textarea
          id={`note-${item.id}`}
          className={`${inputClass} min-h-16`}
          value={note}
          maxLength={1000}
          onChange={(event) => setNote(event.target.value)}
          disabled={disabled}
          aria-invalid={fieldErrors.content_note ? true : undefined}
          aria-describedby={fieldErrors.content_note ? `note-${item.id}-error` : undefined}
        />
        <FieldHint id={`note-${item.id}-error`} error={text(fieldErrors.content_note)} />
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        <div>
          <label className="inline-flex items-center gap-2 text-sm text-slate-200">
            <input
              type="checkbox"
              checked={ai}
              onChange={(event) => setAi(event.target.checked)}
              disabled={disabled || facts.ai_generated_derived}
            />
            Dibuat dengan alat AI generatif
          </label>
          {facts.ai_generated_derived ? (
            <p className="mt-1 text-xs text-slate-400">Bahan klip ini bersumber AI, jadi tanda ini tidak dapat dimatikan.</p>
          ) : null}
        </div>
        {ai ? (
          <div>
            <label htmlFor={`ai-tool-${item.id}`} className={labelClass}>
              Nama alat AI
            </label>
            <input
              id={`ai-tool-${item.id}`}
              className={inputClass}
              value={aiTool}
              maxLength={60}
              onChange={(event) => setAiTool(event.target.value)}
              disabled={disabled}
              aria-invalid={fieldErrors.ai_tool ? true : undefined}
              aria-describedby={fieldErrors.ai_tool ? `ai-tool-${item.id}-error` : undefined}
            />
            <FieldHint id={`ai-tool-${item.id}-error`} error={text(fieldErrors.ai_tool)} />
          </div>
        ) : null}
      </div>
      {canEdit ? (
        <div className="flex justify-end">
          <button type="submit" className={buttonClass.primary} disabled={submitting || !people || !property}>
            {submitting ? 'Menyimpan…' : 'Simpan fakta konten'}
          </button>
        </div>
      ) : null}
      {error ? <ErrorBanner message={describeStockError(error)} /> : null}
    </form>
  );
}
