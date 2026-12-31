'use client';

import { useState } from 'react';

import type { QueryValue } from '@/lib/api';
import { downloadFile } from '@/lib/clientMoney';
import { describeFinanceError } from '@/lib/financeFormat';

import { buttonClass } from '../ui';

/** Saves the page as a file for a spreadsheet; the API writes it and the export is audited. */
export function CsvButton({ path, query = {}, fallbackName }: { path: string; query?: Record<string, QueryValue>; fallbackName: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);

  async function download() {
    setBusy(true);
    setError(undefined);
    try {
      await downloadFile(path, query, fallbackName);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => void download()}>
        {busy ? 'Mengunduh…' : 'Unduh CSV'}
      </button>
      {error ? (
        <span role="alert" className="text-xs text-rose-300">
          {describeFinanceError(error)}
        </span>
      ) : null}
    </span>
  );
}
