'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api, fieldErrorFor } from '@/lib/api';
import { fieldErrorText } from '@/lib/fieldErrors';
import { useFocusFirstInvalid } from '@/lib/hooks';
import { describeStockError, PLATFORM_LABELS, splitList, stockFieldErrorText } from '@/lib/stockFormat';
import { STOCK_PLATFORM_KEYS, type StockMetadataVersion } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';

const text = (code: string | undefined) => stockFieldErrorText(code, fieldErrorText);

function categoryText(value: string | string[] | undefined): string {
  if (value === undefined) {
    return '';
  }
  return Array.isArray(value) ? value.join(', ') : value;
}

/**
 * Writes a new metadata version (every save is a new version; none is ever edited). The API cleans the text
 * again: one line, no control, invisible or direction characters, no formula prefix, no commas in the title
 * or keywords; keywords are stored lowercase and unique (1-50 of them).
 */
export function MetadataEditor({
  itemId,
  base,
  onSaved,
}: {
  itemId: string;
  /** The version the form starts from (the current one); absent for the first version. */
  base: StockMetadataVersion | null;
  onSaved: (version: StockMetadataVersion) => void;
}) {
  const [title, setTitle] = useState(base?.title ?? '');
  const [description, setDescription] = useState(base?.description ?? '');
  const [keywords, setKeywords] = useState((base?.keywords ?? []).join(', '));
  const [categories, setCategories] = useState<Record<string, string>>(() =>
    Object.fromEntries(STOCK_PLATFORM_KEYS.map((key) => [key, categoryText(base?.categories[key])])),
  );
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const formRef = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(formRef, error);
  const keywordCount = splitList(keywords).length;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(undefined);
    const chosen: Record<string, string[]> = {};
    for (const key of STOCK_PLATFORM_KEYS) {
      const values = splitList(categories[key] ?? '');
      if (values.length > 0) {
        chosen[key] = values;
      }
    }
    try {
      onSaved(
        await api.post<StockMetadataVersion>(`/api/v1/stock/items/${itemId}/metadata-versions`, {
          title,
          description,
          keywords: splitList(keywords),
          categories: chosen,
        }),
      );
    } catch (caught) {
      setError(caught);
    } finally {
      setSubmitting(false);
    }
  }

  const invalid = (name: string) => fieldErrorFor(error, name);

  return (
    <form ref={formRef} className="space-y-4" onSubmit={submit} noValidate data-testid="metadata-editor">
      <div>
        <label htmlFor={`meta-title-${itemId}`} className={labelClass}>
          Judul ({title.length}/200, tanpa koma)
        </label>
        <input
          id={`meta-title-${itemId}`}
          className={inputClass}
          value={title}
          maxLength={200}
          onChange={(event) => setTitle(event.target.value)}
          aria-invalid={invalid('title') ? true : undefined}
          aria-describedby={invalid('title') ? `meta-title-${itemId}-error` : undefined}
        />
        <FieldHint id={`meta-title-${itemId}-error`} error={text(invalid('title'))} />
      </div>
      <div>
        <label htmlFor={`meta-description-${itemId}`} className={labelClass}>
          Deskripsi ({description.length}/200)
        </label>
        <input
          id={`meta-description-${itemId}`}
          className={inputClass}
          value={description}
          maxLength={200}
          onChange={(event) => setDescription(event.target.value)}
          aria-invalid={invalid('description') ? true : undefined}
          aria-describedby={invalid('description') ? `meta-description-${itemId}-error` : undefined}
        />
        <FieldHint id={`meta-description-${itemId}-error`} error={text(invalid('description'))} />
      </div>
      <div>
        <label htmlFor={`meta-keywords-${itemId}`} className={labelClass}>
          Kata kunci ({keywordCount}/50, pisahkan dengan koma; yang terpenting lebih dulu)
        </label>
        <textarea
          id={`meta-keywords-${itemId}`}
          className={`${inputClass} min-h-20`}
          value={keywords}
          onChange={(event) => setKeywords(event.target.value)}
          aria-invalid={invalid('keywords') ? true : undefined}
          aria-describedby={invalid('keywords') ? `meta-keywords-${itemId}-error` : undefined}
        />
        <FieldHint id={`meta-keywords-${itemId}-error`} error={text(invalid('keywords'))} />
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        {STOCK_PLATFORM_KEYS.map((key) => (
          <div key={key}>
            <label htmlFor={`meta-category-${key}-${itemId}`} className={labelClass}>
              Kategori {PLATFORM_LABELS[key]} (opsional)
            </label>
            <input
              id={`meta-category-${key}-${itemId}`}
              className={inputClass}
              value={categories[key] ?? ''}
              onChange={(event) => setCategories((current) => ({ ...current, [key]: event.target.value }))}
              aria-invalid={invalid(`categories.${key}`) ? true : undefined}
              aria-describedby={invalid(`categories.${key}`) ? `meta-category-${key}-${itemId}-error` : undefined}
            />
            <FieldHint id={`meta-category-${key}-${itemId}-error`} error={text(invalid(`categories.${key}`))} />
          </div>
        ))}
      </div>
      <div className="flex items-center justify-between gap-3">
        <p className="text-xs text-slate-400">Setiap simpan membuat versi baru; versi lama tetap tersimpan.</p>
        <button type="submit" className={buttonClass.primary} disabled={submitting || !title.trim() || !description.trim() || keywordCount === 0}>
          {submitting ? 'Menyimpan…' : 'Simpan versi metadata'}
        </button>
      </div>
      {error ? <ErrorBanner message={describeStockError(error)} /> : null}
    </form>
  );
}
