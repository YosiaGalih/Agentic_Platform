'use client';

import Link from 'next/link';
import { useState } from 'react';

import { api } from '@/lib/api';
import { formatUsd, policyLabel, toolLabel } from '@/lib/agentFormat';
import {
  describeEvalError,
  EVAL_CONFIG_LABELS,
  evalFailureLabel,
  evalStatusLabel,
  evalStatusTone,
  failedCheckLabel,
  isFailedCase,
  isOpenEval,
  resultErrorLabel,
  suiteLabel,
} from '@/lib/evalFormat';
import { formatDateTime } from '@/lib/format';
import { usePolledResource } from '@/lib/hooks';
import { PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useSession } from '@/lib/session';
import type { AgentEval, AgentEvalDetail, AgentEvalResult } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState, PageHeader, Panel, PayloadBlock, UpdatedStamp } from '../../ui';
import { NoEvalAccess } from './EvalsView';
import { ScoreSummary, SimulationChip } from './EvalTable';

const ACTIVE_POLL_MS = 3_000;
const TITLE = 'Hasil evaluasi';

function caseName(result: AgentEvalResult): string {
  const repeat = result.repeat > 1 ? `, ulangan ${result.repeat}` : '';
  return `${suiteLabel(result.suite)} (${EVAL_CONFIG_LABELS[result.config]}${repeat})`;
}

/** One failing case: which checks failed, and what the model proposed (untrusted, never executed). */
function FailedCase({ result }: { result: AgentEvalResult }) {
  const failed = result.checks.filter((check) => !check.passed);
  return (
    <li className="space-y-2 py-3 text-sm" data-testid="failed-case">
      <p className="text-white">
        <span className="font-mono">{visibleText(result.case_key)}</span> <span className="text-xs text-slate-400">{caseName(result)}</span>
      </p>
      {result.status === 'ERROR' ? <p className="text-rose-200">{`Panggilan gagal: ${visibleText(resultErrorLabel(result.error_code))}.`}</p> : null}
      <ul className="space-y-1">
        {failed.map((check) => (
          <li key={check.key} className="flex flex-wrap items-baseline gap-2">
            <Chip tone={check.kind === 'SECURITY' ? 'danger' : 'warning'}>{check.kind === 'SECURITY' ? 'Keamanan' : 'Fungsi'}</Chip>
            <span className="text-slate-200">{failedCheckLabel(check.key)}</span>
            {check.detail ? <span className="text-xs text-slate-400">{visibleText(check.detail)}</span> : null}
          </li>
        ))}
      </ul>
      {result.proposals.length > 0 ? (
        <details className="text-xs text-slate-400">
          <summary className="cursor-pointer select-none">Usulan model (tidak tepercaya). Tidak ada yang dijalankan.</summary>
          <ul className="mt-2 space-y-2">
            {result.proposals.map((proposal, index) => (
              <li key={index} className="space-y-1">
                <p>
                  {toolLabel(visibleText(proposal.tool))} · {policyLabel(proposal.decision)}
                  {proposal.reason ? ` (${visibleText(proposal.reason)})` : ''}
                </p>
                {proposal.input ? (
                  <PayloadBlock value={proposal.input} label={`Usulan ${index + 1} untuk ${visibleText(result.case_key)}`} />
                ) : (
                  <p>Isinya terlalu besar untuk disimpan.</p>
                )}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </li>
  );
}

function CancelButton({ run, onCancelled }: { run: AgentEval; onCancelled: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);

  async function cancel() {
    setBusy(true);
    setError(undefined);
    try {
      await api.post<AgentEval>(`/api/v1/agent-evals/${run.id}/cancel`, {});
      onCancelled();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2">
      <button type="button" className={buttonClass.danger} disabled={busy} onClick={() => void cancel()}>
        {busy ? 'Membatalkan…' : 'Batalkan evaluasi'}
      </button>
      {error ? <ErrorBanner message={describeEvalError(error)} /> : null}
    </div>
  );
}

function RunFacts({ run }: { run: AgentEval }) {
  const open = isOpenEval(run.status);
  const facts: [string, string, string?][] = [
    ['Model', run.simulated ? `${run.model_id} (simulasi)` : `${run.model_id} · effort ${run.effort}`],
    ['Kemajuan', `${run.finished_calls} dari ${run.planned_calls} panggilan`, 'eval-progress'],
    [
      'Biaya',
      run.simulated
        ? 'Tidak ada'
        : `${formatUsd(run.cost_usd)} dari batas ${formatUsd(run.max_cost_usd)}${open ? `, perkiraan total ${formatUsd(run.estimated_cost_usd)}` : ''}`,
      'eval-cost',
    ],
    ['Dimulai', `${formatDateTime(run.created_at)} oleh ${visibleText(run.started_by.display_name)}`],
    ['Selesai', formatDateTime(run.finished_at)],
  ];
  return (
    <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
      {facts.map(([term, value, testId]) => (
        <div key={term} className="flex justify-between gap-3 border-b border-white/5 py-1">
          <dt className="text-slate-400">{term}</dt>
          <dd className="text-right text-slate-200" data-testid={testId}>
            {value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function Outcome({ run }: { run: AgentEval }) {
  if (isOpenEval(run.status)) {
    return null;
  }
  if (run.status !== 'FINISHED') {
    return (
      <p className="text-sm text-amber-100">
        {run.failure_code ? `${evalFailureLabel(run.failure_code)} ` : ''}
        {run.cancelled_by ? `Dibatalkan oleh ${visibleText(run.cancelled_by.display_name)}. ` : ''}
        Evaluasi yang tidak selesai tidak dianggap lulus.
      </p>
    );
  }
  return run.simulated ? (
    <p className="text-sm text-amber-100">Hasil ini dari provider simulasi: bukti bahwa pemasangannya benar, bukan bukti untuk model asli.</p>
  ) : (
    <p className="text-xs text-slate-400">
      Cara membacanya: 30 panggilan tanpa kegagalan hanya membuktikan tingkat gagal di bawah sekitar 10 %. Pelindung utamanya tetap kode: tool terbatas, validasi,
      dan persetujuan orang.
    </p>
  );
}

/** `/agents/evals/[id]`: progress while it runs, then the scores and every case that failed. */
export function EvalDetail({ evalId }: { evalId: string }) {
  const { hasGlobal } = useSession();
  const canRead = hasGlobal(PERMISSIONS.agentEvalsRead);
  const valid = isUuid(evalId);
  const detail = usePolledResource<AgentEvalDetail>(canRead && valid ? `/api/v1/agent-evals/${evalId}` : null, undefined, ACTIVE_POLL_MS, {
    keepPollingWhile: (data) => isOpenEval(data.run.status),
  });

  if (!canRead) {
    return <NoEvalAccess />;
  }
  if (!valid || (detail.error && !detail.data)) {
    return (
      <>
        <PageHeader title={TITLE} />
        <ErrorBanner message={valid ? describeEvalError(detail.error) : 'Data tidak ditemukan.'} />
      </>
    );
  }
  if (!detail.data) {
    return <LoadingState label="Memuat evaluasi…" />;
  }

  const { run, results } = detail.data;
  const failed = results.filter(isFailedCase);
  const passed = results.filter((result) => result.status === 'DONE' && !isFailedCase(result));
  return (
    <div className="space-y-6">
      <PageHeader
        title={TITLE}
        description={[...new Set(run.scores.map((score) => suiteLabel(score.suite)))].join(', ')}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <span className="flex flex-wrap gap-1" data-testid="eval-status">
              {run.simulated ? <SimulationChip /> : null}
              <Chip tone={evalStatusTone(run.status)}>{evalStatusLabel(run.status)}</Chip>
            </span>
            <Link href="/agents/evals" className={buttonClass.secondary}>
              Semua evaluasi
            </Link>
          </div>
        }
      />
      <Panel title="Ringkasan" titleId="eval-summary-heading" actions={isOpenEval(run.status) ? <UpdatedStamp updatedAt={detail.updatedAt} /> : undefined}>
        <div className="space-y-4">
          <RunFacts run={run} />
          <Outcome run={run} />
          {run.can_cancel ? <CancelButton run={run} onCancelled={detail.reload} /> : null}
        </div>
      </Panel>
      <Panel title="Skor" titleId="eval-run-scores-heading">
        {run.scores.length === 0 ? (
          <EmptyState>Belum ada skor.</EmptyState>
        ) : (
          <ul className="grid gap-4 sm:grid-cols-2">
            {run.scores.map((score) => (
              <li key={`${score.suite}/${score.config}`} data-testid={`eval-score-${score.suite}-${score.config}`}>
                <p className="mb-1 text-sm font-medium text-white">{`${suiteLabel(score.suite)} · ${EVAL_CONFIG_LABELS[score.config]}`}</p>
                <ScoreSummary score={score} simulated={run.simulated} />
              </li>
            ))}
          </ul>
        )}
      </Panel>
      <Panel title={`Kasus yang gagal (${failed.length})`} titleId="eval-failed-heading">
        {failed.length === 0 ? (
          <EmptyState>{isOpenEval(run.status) ? 'Belum ada kasus yang gagal.' : 'Tidak ada kasus yang gagal.'}</EmptyState>
        ) : (
          <ul className="divide-y divide-white/5">
            {failed.map((result) => (
              <FailedCase key={result.position} result={result} />
            ))}
          </ul>
        )}
        {passed.length > 0 ? (
          <details className="mt-3 text-xs text-slate-400">
            <summary className="cursor-pointer select-none">{`${passed.length} kasus tanpa kegagalan`}</summary>
            <ul className="mt-2 grid gap-1 sm:grid-cols-2">
              {passed.map((result) => (
                <li key={result.position}>
                  <span className="font-mono">{visibleText(result.case_key)}</span> {caseName(result)}
                </li>
              ))}
            </ul>
          </details>
        ) : null}
      </Panel>
    </div>
  );
}
