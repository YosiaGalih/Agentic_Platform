'use client';

import { useState } from 'react';

import { api } from '@/lib/api';
import { formatBytes } from '@/lib/assetFormat';
import { SCAN_STATUS_LABELS, SCAN_STATUS_TONES } from '@/lib/clientFormat';
import { describeFinanceError } from '@/lib/financeFormat';
import { formatDateTime } from '@/lib/format';
import { openSignedUrl } from '@/lib/media';
import { visibleText } from '@/lib/safeText';
import type { Expense, ExpenseProof, SignedUrl } from '@/lib/types';

import { ProofField, useProofPick } from '../clients/ProofField';
import { buttonClass, Chip, EmptyState, ErrorBanner, Panel } from '../ui';
import { expenseApi } from './costs';

const PROOFS_MAX = 5;

function Proof({ expenseId, proof, number, onError }: { expenseId: string; proof: ExpenseProof; number: number; onError: (message: string | null) => void }) {
  const [busy, setBusy] = useState(false);

  async function open() {
    setBusy(true);
    onError(null);
    try {
      const signed = await api.post<SignedUrl>(`${expenseApi(expenseId)}/proofs/${proof.id}/download-url`);
      if (!openSignedUrl(signed.url)) {
        onError('Alamat bukti tidak dikenal; tidak dibuka.');
      }
    } catch (caught) {
      onError(describeFinanceError(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="flex flex-wrap items-center justify-between gap-3 py-2 text-sm" data-testid="expense-proof">
      <div className="min-w-0">
        <p className="text-slate-100">{`Bukti ${number}: ${proof.mime_type === 'application/pdf' ? 'PDF' : 'foto'}, ${formatBytes(proof.size_bytes)}`}</p>
        <p className="text-xs text-slate-400">{`${visibleText(proof.added_by.display_name)}, ${formatDateTime(proof.added_at)}`}</p>
      </div>
      <span className="flex items-center gap-2">
        <Chip tone={SCAN_STATUS_TONES[proof.scan_status] ?? 'neutral'}>{SCAN_STATUS_LABELS[proof.scan_status] ?? visibleText(proof.scan_status)}</Chip>
        {proof.scan_status === 'CLEAN' ? (
          <button type="button" className={buttonClass.secondary} disabled={busy} aria-label={`Unduh bukti ${number}`} onClick={() => void open()}>
            Unduh
          </button>
        ) : null}
      </span>
    </li>
  );
}

/** The receipt or bill behind a cost: at most five files, scanned before anyone can save one. */
export function ExpenseProofs({ expense, writable, onChanged }: { expense: Expense; writable: boolean; onChanged: (expense: Expense) => void }) {
  const { picked, problem, pick } = useProofPick();
  const [field, setField] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function add() {
    if (picked === null) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const added = await api.post<{ id: string; expense: Expense }>('/api/v1/finance/expense-proofs', undefined, {
        query: { expense_id: expense.id },
        rawBody: { contentType: 'application/octet-stream', data: picked.file },
        idempotencyKey: picked.key,
      });
      pick(null);
      setField((count) => count + 1); // an empty file field for the next one
      onChanged(added.expense);
    } catch (caught) {
      setError(describeFinanceError(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Panel title="Bukti" titleId="expense-proofs-heading">
      <div className="space-y-3">
        {expense.proofs.length === 0 ? <EmptyState>Belum ada bukti.</EmptyState> : null}
        <ul className="divide-y divide-white/5">
          {expense.proofs.map((proof, index) => (
            <Proof key={proof.id} expenseId={expense.id} proof={proof} number={index + 1} onError={setError} />
          ))}
        </ul>
        {expense.proofs.some((proof) => proof.scan_status === 'SCANNING') ? <p className="text-xs text-slate-400">Bukti baru dipindai virus dulu. Muat ulang halaman ini sebentar lagi.</p> : null}
        {writable && expense.proofs.length < PROOFS_MAX ? (
          <div className="flex flex-wrap items-end justify-between gap-3">
            <ProofField key={field} id="expense-proof-file" label="Tambah foto atau PDF (paling besar 5 MB)" picked={picked} onPick={pick} error={problem} />
            <button type="button" className={buttonClass.secondary} disabled={busy || picked === null} onClick={() => void add()}>
              {busy ? 'Mengunggah…' : 'Unggah bukti'}
            </button>
          </div>
        ) : null}
        {error ? <ErrorBanner message={error} /> : null}
      </div>
    </Panel>
  );
}
