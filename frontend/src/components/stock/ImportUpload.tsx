'use client';

import { useRouter } from 'next/navigation';
import { useId, useRef, useState } from 'react';

import { api, fieldErrorFor } from '@/lib/api';
import { useApiResource } from '@/lib/hooks';
import { DELIMITER_LABELS, describeRoyaltyError, ROYALTY_FIELD_LABELS, royaltyFieldErrorText } from '@/lib/royaltyFormat';
import { visibleText } from '@/lib/safeText';
import { platformLabel } from '@/lib/stockFormat';
import { ROYALTY_DELIMITERS, ROYALTY_FIELDS, STOCK_PLATFORM_KEYS, type RoyaltyImport, type RoyaltyMapping } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass, SuccessBanner } from '../ui';
import { MappingEditor } from './MappingEditor';

/** The API's limit for a report body (DESIGN section 5.8). */
export const MAX_REPORT_BYTES = 1_000_000;
const NEW_MAPPING = 'new';
const ROYALTIES = '/api/v1/stock/royalties';

/**
 * Uploads a marketplace report into a preview (DESIGN section 5.8): the file is sent as is (`text/csv`), first
 * for its header row (nothing is stored), then with a saved mapping into an import in `PREVIEW`. The page never
 * parses the report or its amounts itself; the API does, and refuses a file over 1,000,000 bytes, a repeated
 * file, or a mapping whose columns the header lacks. One idempotency key per intent (file, marketplace,
 * mapping), so a double click imports once.
 */
export function ImportUpload({ businessUnitId }: { businessUnitId: string }) {
  const router = useRouter();
  const base = useId();
  const [platformKey, setPlatformKey] = useState<string>(STOCK_PLATFORM_KEYS[0]);
  const [delimiter, setDelimiter] = useState<string>(',');
  const [file, setFile] = useState<File | null>(null);
  const [header, setHeader] = useState<string[] | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const [choice, setChoice] = useState('');
  const [saved, setSaved] = useState<RoyaltyMapping | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const pending = useRef<{ intent: string; key: string } | null>(null);
  const readCount = useRef(0);

  const mappings = useApiResource<{ items: RoyaltyMapping[] }>(`${ROYALTIES}/mappings`, {
    business_unit_id: businessUnitId,
    platform_key: platformKey,
  });
  const loaded = mappings.data?.items ?? [];
  const options = saved && !loaded.some((mapping) => mapping.id === saved.id) ? [saved, ...loaded] : loaded;
  // With no saved mapping for this marketplace the editor opens by itself; otherwise the user picks one.
  const effectiveChoice = choice || (mappings.data && options.length === 0 ? NEW_MAPPING : '');
  const selected = options.find((mapping) => mapping.id === effectiveChoice) ?? null;

  async function readHeader(next: File, nextDelimiter: string) {
    const attempt = ++readCount.current;
    setHeader(null);
    setFileError(null);
    setError(undefined);
    if (next.size > MAX_REPORT_BYTES) {
      setFileError('File lebih dari 1.000.000 byte.');
      return;
    }
    setReading(true);
    try {
      const result = await api.post<{ header: string[] }>(`${ROYALTIES}/header`, undefined, {
        query: { delimiter: nextDelimiter },
        rawBody: { contentType: 'text/csv', data: next },
      });
      if (attempt === readCount.current) {
        setHeader(result.header);
      }
    } catch (caught) {
      if (attempt === readCount.current) {
        setFileError(describeRoyaltyError(caught));
      }
    } finally {
      if (attempt === readCount.current) {
        setReading(false);
      }
    }
  }

  function chooseFile(next: File | null) {
    setFile(next);
    setSaved(null);
    if (next) {
      void readHeader(next, delimiter);
    } else {
      setHeader(null);
      setFileError(null);
    }
  }

  function chooseDelimiter(next: string) {
    setDelimiter(next);
    if (file) {
      void readHeader(file, next);
    }
  }

  async function importFile() {
    if (!file || !selected) {
      return;
    }
    const intent = [platformKey, selected.id, file.name, file.size, file.lastModified].join('|');
    if (pending.current?.intent !== intent) {
      pending.current = { intent, key: crypto.randomUUID() };
    }
    setBusy(true);
    setError(undefined);
    try {
      const created = await api.post<RoyaltyImport>(`${ROYALTIES}/imports`, undefined, {
        query: { business_unit_id: businessUnitId, platform_key: platformKey, mapping_id: selected.id, filename: file.name },
        rawBody: { contentType: 'text/csv', data: file },
        idempotencyKey: pending.current.key,
      });
      router.push(`/stock/royalties/${created.id}`);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const missingColumns = selected && header ? Object.values(selected.columns).filter((column) => column && !header.includes(column)) : [];
  const filenameError = royaltyFieldErrorText(fieldErrorFor(error, 'filename'));

  return (
    <div className="space-y-4">
      <div className="grid gap-3 md:grid-cols-3">
        <div>
          <label htmlFor={`${base}-platform`} className={labelClass}>
            Marketplace
          </label>
          <select
            id={`${base}-platform`}
            className={inputClass}
            value={platformKey}
            onChange={(event) => {
              setPlatformKey(event.target.value);
              setChoice('');
              setSaved(null);
            }}
          >
            {STOCK_PLATFORM_KEYS.map((key) => (
              <option key={key} value={key}>
                {platformLabel(key)}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor={`${base}-delimiter`} className={labelClass}>
            Pemisah kolom
          </label>
          <select id={`${base}-delimiter`} className={inputClass} value={delimiter} onChange={(event) => chooseDelimiter(event.target.value)}>
            {ROYALTY_DELIMITERS.map((entry) => (
              <option key={entry} value={entry}>
                {DELIMITER_LABELS[entry]}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor={`${base}-file`} className={labelClass}>
            File laporan (CSV)
          </label>
          <input
            id={`${base}-file`}
            type="file"
            accept=".csv,text/csv"
            className={inputClass}
            onChange={(event) => chooseFile(event.target.files?.[0] ?? null)}
            aria-invalid={fileError ? true : undefined}
            aria-describedby={`${base}-file-hint`}
          />
          <p id={`${base}-file-hint`} className="mt-1 text-xs text-slate-400">
            Laporan penjualan dari portal marketplace, UTF-8, paling besar 1.000.000 byte.
          </p>
        </div>
      </div>
      {fileError ? <ErrorBanner message={fileError} /> : null}
      {reading ? <p className="text-sm text-slate-400">Membaca header file…</p> : null}

      {header ? (
        <div className="space-y-4">
          <p className="text-sm text-slate-300" data-testid="header-columns">
            {header.length} kolom di file: {header.map((column) => visibleText(column)).join(', ')}
          </p>
          <div>
            <label htmlFor={`${base}-mapping`} className={labelClass}>
              Pemetaan
            </label>
            <select id={`${base}-mapping`} className={inputClass} value={effectiveChoice} onChange={(event) => setChoice(event.target.value)}>
              <option value="">Pilih pemetaan…</option>
              {options.map((mapping) => (
                <option key={mapping.id} value={mapping.id}>
                  {visibleText(mapping.name)} v{mapping.version_number}
                </option>
              ))}
              <option value={NEW_MAPPING}>Buat pemetaan baru…</option>
            </select>
          </div>
          {saved ? <SuccessBanner message={`Pemetaan "${visibleText(saved.name)}" v${saved.version_number} disimpan.`} /> : null}
          {effectiveChoice === NEW_MAPPING ? (
            <MappingEditor
              businessUnitId={businessUnitId}
              platformKey={platformKey}
              delimiter={delimiter}
              header={header}
              onSaved={(mapping) => {
                setSaved(mapping);
                setChoice(mapping.id);
                mappings.reload();
              }}
            />
          ) : null}
          {selected ? (
            <div className="space-y-3">
              <dl className="grid gap-1 text-sm sm:grid-cols-2" data-testid="mapping-summary">
                {ROYALTY_FIELDS.filter((field) => selected.columns[field]).map((field) => (
                  <div key={field} className="flex gap-2">
                    <dt className="text-slate-400">{ROYALTY_FIELD_LABELS[field]}:</dt>
                    <dd className="text-slate-100">{visibleText(selected.columns[field])}</dd>
                  </div>
                ))}
              </dl>
              {missingColumns.length > 0 ? (
                <p className="text-sm text-amber-100" role="status">
                  Kolom ini tidak ada di file: {missingColumns.map((column) => visibleText(column)).join(', ')}. Impor akan ditolak.
                </p>
              ) : null}
              {error && !filenameError ? <ErrorBanner message={describeRoyaltyError(error)} /> : null}
              <FieldHint id={`${base}-filename-error`} error={filenameError} />
              <button type="button" className={buttonClass.primary} onClick={() => void importFile()} disabled={busy || !file}>
                {busy ? 'Mengimpor…' : 'Impor ke pratinjau'}
              </button>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
