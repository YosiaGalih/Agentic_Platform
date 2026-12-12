'use client';

import Link from 'next/link';
import { useState } from 'react';

import { api, describeApiError, fieldErrorsByName } from '@/lib/api';
import { approvalStatusLabel, approvalStatusTone, riskLabel, riskTone, toolLabel } from '@/lib/agentFormat';
import { fieldErrorText } from '@/lib/fieldErrors';
import { formatDateTime } from '@/lib/format';
import { hasHiddenCharacters, visibleText } from '@/lib/safeText';
import type { Approval } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, FieldHint, inputClass, labelClass, PayloadBlock, SuccessBanner } from '../ui';

function DecisionForm({ approval, onDecided }: { approval: Approval; onDecided: (updated: Approval) => void }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState<'approve' | 'reject' | null>(null);
  const [error, setError] = useState<unknown>(undefined);
  const [missingReason, setMissingReason] = useState(false);
  const inputId = `decision-reason-${approval.id}`;

  async function decide(kind: 'approve' | 'reject') {
    if (kind === 'reject' && !reason.trim()) {
      setMissingReason(true);
      return;
    }
    setMissingReason(false);
    setBusy(kind);
    setError(undefined);
    try {
      const body =
        kind === 'approve'
          ? // The hash of exactly the payload shown above: if the action changed since, the API refuses.
            { payload_hash: approval.payload_hash, reason: reason.trim() || null }
          : { reason: reason.trim() };
      onDecided(await api.post<Approval>(`/api/v1/approvals/${approval.id}/${kind}`, body));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  const reasonError = missingReason ? 'Alasan penolakan wajib diisi.' : fieldErrorText(fieldErrorsByName(error).reason);
  return (
    <div className="space-y-3 rounded-lg border border-white/10 bg-slate-950/40 p-4" data-testid="decision-form">
      {approval.requires_step_up ? (
        <p className="text-xs text-amber-200">
          Tindakan berisiko tinggi: keputusan memerlukan verifikasi MFA terbaru. Bila MFA Anda sudah lebih dari 15
          menit, Anda akan diminta masuk ulang lalu kembali ke halaman ini.
        </p>
      ) : null}
      {approval.self_approval ? (
        <p className="text-xs text-slate-400">Anda adalah peminta run ini; kebijakan mengizinkan Anda memutuskannya.</p>
      ) : null}
      <div>
        <label htmlFor={inputId} className={labelClass}>
          Alasan (wajib untuk menolak)
        </label>
        <input
          id={inputId}
          className={inputClass}
          value={reason}
          maxLength={500}
          onChange={(event) => setReason(event.target.value)}
          aria-invalid={reasonError ? true : undefined}
          aria-describedby={reasonError ? `${inputId}-error` : undefined}
        />
        <FieldHint id={`${inputId}-error`} error={reasonError} />
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={buttonClass.primary} onClick={() => void decide('approve')} disabled={busy !== null}>
          {busy === 'approve' ? 'Menyetujui…' : 'Setujui'}
        </button>
        <button type="button" className={buttonClass.danger} onClick={() => void decide('reject')} disabled={busy !== null}>
          {busy === 'reject' ? 'Menolak…' : 'Tolak'}
        </button>
      </div>
      {error && !reasonError ? <ErrorBanner message={describeApiError(error)} /> : null}
    </div>
  );
}

/**
 * One approval: what will be executed (the payload, as text), its hash, who asked, the deadline and the
 * decision. The decision form appears only when the API says the user may decide (`can_decide`); the API
 * checks permission, scope, self-approval and step-up again when the decision arrives.
 */
export function ApprovalCard({
  approval,
  onDecided,
  showRunLink = true,
}: {
  approval: Approval;
  onDecided: (updated: Approval) => void;
  showRunLink?: boolean;
}) {
  const [decidedNotice, setDecidedNotice] = useState<string | null>(null);
  const hidden = hasHiddenCharacters(JSON.stringify(approval.payload));

  return (
    <article
      className="space-y-4 rounded-xl border border-white/10 bg-slate-900/60 p-5"
      data-testid="approval-card"
      data-approval-id={approval.id}
      data-status={approval.status}
    >
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-base font-semibold text-white">{toolLabel(approval.tool_name)}</h3>
          <p className="text-sm text-slate-300" data-testid="approval-summary">
            {visibleText(approval.summary)}
          </p>
          <p className="mt-1 text-xs text-slate-400">
            Task:{' '}
            <Link href={`/tasks/${approval.task_id}`} className="underline underline-offset-2 hover:text-white">
              {visibleText(approval.task_title)}
            </Link>
            {showRunLink ? (
              <>
                {' '}
                ·{' '}
                <Link href={`/agents/runs/${approval.run_id}`} className="underline underline-offset-2 hover:text-white">
                  Lihat run
                </Link>
              </>
            ) : null}
          </p>
        </div>
        <div className="flex flex-wrap gap-1">
          <Chip tone={riskTone(approval.risk_level)}>{riskLabel(approval.risk_level)}</Chip>
          <Chip tone={approvalStatusTone(approval.status)}>
            <span data-testid="approval-status">{approvalStatusLabel(approval.status)}</span>
          </Chip>
        </div>
      </header>

      <div>
        <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">
          Isi tindakan yang akan dijalankan
        </h4>
        <PayloadBlock value={approval.payload} label="Isi tindakan (teks)" testId="approval-payload" />
        {hidden ? (
          <p className="mt-1 text-xs text-amber-300" role="note">
            Isi ini mengandung karakter tersembunyi atau pengubah arah teks; karakter tersebut ditampilkan sebagai ⟦U+…⟧.
          </p>
        ) : null}
        <p className="mt-1 break-all text-xs text-slate-500">
          Hash isi (SHA-256): <span className="font-mono" data-testid="payload-hash">{approval.payload_hash}</span>
        </p>
      </div>

      <dl className="grid gap-x-6 gap-y-1 text-xs text-slate-400 sm:grid-cols-2">
        <dt>Diminta oleh</dt>
        <dd className="text-slate-200">
          {approval.requested_by.display_name} · {formatDateTime(approval.requested_at)}
        </dd>
        <dt>Kedaluwarsa</dt>
        <dd className="text-slate-200">{formatDateTime(approval.expires_at)}</dd>
        {approval.decided_by ? (
          <>
            <dt>Diputuskan oleh</dt>
            <dd className="text-slate-200">
              {approval.decided_by.display_name} · {formatDateTime(approval.decided_at)}
            </dd>
          </>
        ) : null}
        {approval.decision_reason ? (
          <>
            <dt>Alasan</dt>
            <dd className="text-slate-200">{visibleText(approval.decision_reason)}</dd>
          </>
        ) : null}
      </dl>

      {decidedNotice ? <SuccessBanner message={decidedNotice} /> : null}
      {approval.status === 'PENDING' ? (
        approval.can_decide ? (
          <DecisionForm
            approval={approval}
            onDecided={(updated) => {
              setDecidedNotice(updated.status === 'REJECTED' ? 'Approval ditolak.' : 'Approval disetujui.');
              onDecided(updated);
            }}
          />
        ) : (
          <p className="text-xs text-slate-400" data-testid="cannot-decide">
            Anda dapat melihat approval ini tetapi tidak dapat memutuskannya.
          </p>
        )
      ) : null}
    </article>
  );
}
