'use client';

import { useState } from 'react';

import { fieldErrorsByName, type QueryValue } from '@/lib/api';
import { clientFieldErrorText, describeClientError } from '@/lib/clientFormat';
import { downloadFile } from '@/lib/clientMoney';

import { buttonClass } from '../ui';

/** A report refusal: the month range's own message (`to` before `from`, too long) or the general one. */
export function reportErrorText(error: unknown): string {
  const fields = fieldErrorsByName(error);
  return clientFieldErrorText(fields.to ?? fields.from) ?? describeClientError(error);
}

/** Downloads the CSV of the report on screen (the same query with `format=csv`); the export is audited. */
export function ReportCsvButton({ label, path, query, fallbackName }: { label: string; path: string; query: Record<string, QueryValue>; fallbackName: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function download() {
    setBusy(true);
    setError(null);
    try {
      await downloadFile(path, { ...query, format: 'csv' }, fallbackName);
    } catch (caught) {
      setError(reportErrorText(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <button type="button" className={buttonClass.secondary} onClick={() => void download()} disabled={busy}>
        {busy ? 'Mengunduh…' : label}
      </button>
      {error ? (
        <span role="alert" className="text-xs text-rose-300">
          {error}
        </span>
      ) : null}
    </span>
  );
}
