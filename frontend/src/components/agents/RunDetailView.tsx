'use client';

import Link from 'next/link';
import { useState, type FormEvent } from 'react';

import { api, describeApiError, fieldErrorsByName } from '@/lib/api';
import {
  eventDetail,
  eventLabel,
  failureLabel,
  formatCount,
  formatUsd,
  isActiveRun,
  policyLabel,
  policyReasonLabel,
  riskLabel,
  riskTone,
  runModeLabel,
  runStatusLabel,
  runStatusTone,
  stepStatusLabel,
  stepStatusTone,
  toolLabel,
  trustLabel,
  trustTone,
} from '@/lib/agentFormat';
import { fieldErrorText } from '@/lib/fieldErrors';
import { formatDateTime } from '@/lib/format';
import { usePolledResource } from '@/lib/hooks';
import { isUuid, visibleText } from '@/lib/safeText';
import type { AgentRun, AgentRunDetail, RunDocument, RunEvent, RunStep } from '@/lib/types';

import { ApprovalCard } from '../approvals/ApprovalCard';
import { DraftedPosts } from './DraftedPosts';
import { DraftFeedback } from './DraftFeedback';
import {
  buttonClass,
  Chip,
  EmptyState,
  ErrorBanner,
  FieldHint,
  inputClass,
  labelClass,
  LoadingState,
  PageHeader,
  Panel,
  PayloadBlock,
  UntrustedText,
  UpdatedStamp,
} from '../ui';

const ACTIVE_POLL_MS = 2_500;

function CancelRunForm({ run, onCancelled }: { run: AgentRun; onCancelled: () => void }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      await api.post<AgentRun>(`/api/v1/agent-runs/${run.id}/cancel`, { reason: reason.trim() || null });
      onCancelled();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const reasonError = fieldErrorText(fieldErrorsByName(error).reason);
  return (
    <form className="flex flex-wrap items-end gap-2" onSubmit={submit} noValidate data-testid="cancel-run">
      <div className="min-w-56 flex-1">
        <label htmlFor="cancel-reason" className={labelClass}>
          Alasan pembatalan (opsional)
        </label>
        <input
          id="cancel-reason"
          className={inputClass}
          value={reason}
          maxLength={300}
          onChange={(event) => setReason(event.target.value)}
          aria-describedby={reasonError ? 'cancel-reason-error' : undefined}
        />
        <FieldHint id="cancel-reason-error" error={reasonError} />
      </div>
      <button type="submit" className={buttonClass.danger} disabled={busy}>
        {busy ? 'Membatalkan…' : 'Batalkan run'}
      </button>
      {error && !reasonError ? (
        <div className="w-full">
          <ErrorBanner message={describeApiError(error)} />
        </div>
      ) : null}
    </form>
  );
}

function RunFacts({ run }: { run: AgentRun }) {
  return (
    <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2 xl:grid-cols-3">
      {[
        ['Mode', runModeLabel(run.mode)],
        ['Diminta oleh', run.requested_by.display_name],
        ['Agent', `${run.agent_key} v${run.agent_version} · prompt ${run.prompt_version}`],
        ['Model', run.model_id ? `${run.model_alias} → ${run.model_id}` : run.model_alias],
        ['Panggilan model', formatCount(run.model_calls)],
        ['Usulan tool', formatCount(run.tool_call_count)],
        ['Token masuk / keluar', `${formatCount(run.input_tokens)} / ${formatCount(run.output_tokens)}`],
        ['Dibuat', formatDateTime(run.created_at)],
        ['Mulai', formatDateTime(run.started_at)],
        ['Selesai', formatDateTime(run.finished_at)],
      ].map(([term, value]) => (
        <div key={term} className="flex justify-between gap-3 border-b border-white/5 py-1">
          <dt className="text-slate-400">{term}</dt>
          <dd className="text-right text-slate-200">{value}</dd>
        </div>
      ))}
      <div className="flex justify-between gap-3 border-b border-white/5 py-1">
        <dt className="text-slate-400">Biaya</dt>
        <dd className="text-right font-mono text-slate-200" data-testid="run-cost">
          {formatUsd(run.cost_usd)}
        </dd>
      </div>
    </dl>
  );
}

/** Only these two tools write on the content calendar; what a tool returned is data, so the ids are checked as such. */
function postsOf(step: RunStep): unknown[] {
  if (step.tool_name === 'draft_social_post') return [step.output?.post_id];
  return step.tool_name === 'draft_content_ideas' && Array.isArray(step.output?.post_ids) ? step.output.post_ids : [];
}

// step_index comes from the API numbered from 1 (database CHECK 1..50): shown as is.
function StepRow({ runId, step }: { runId: string; step: RunStep }) {
  return (
    <li className="space-y-2 py-3" data-testid="run-step" data-status={step.status}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="font-medium text-white">
            {step.step_index}. {toolLabel(step.tool_name)}{' '}
            <span className="font-mono text-xs text-slate-400">{visibleText(step.tool_name)}</span>
          </p>
          <p className="text-xs text-slate-400">
            Policy: {policyLabel(step.policy_decision)}
            {step.policy_reason ? ` (${visibleText(policyReasonLabel(step.policy_reason))})` : ''}
            {step.error_code ? ` · error ${visibleText(step.error_code)}` : ''}
          </p>
        </div>
        <div className="flex flex-wrap gap-1">
          <Chip tone={riskTone(step.risk_level)}>{riskLabel(step.risk_level)}</Chip>
          <Chip tone={stepStatusTone(step.status)}>
            <span data-testid="step-status">{stepStatusLabel(step.status)}</span>
          </Chip>
        </div>
      </div>
      <details className="text-xs text-slate-400">
        <summary className="cursor-pointer select-none">Argumen usulan model (tidak tepercaya)</summary>
        <div className="mt-2 space-y-1">
          <PayloadBlock value={step.input} label={`Argumen langkah ${step.step_index}`} testId="step-input" />
          <p className="break-all font-mono text-slate-500">input_hash {step.input_hash}</p>
        </div>
      </details>
      {step.output ? (
        <details className="text-xs text-slate-400">
          <summary className="cursor-pointer select-none">Hasil tool (terverifikasi)</summary>
          <div className="mt-2">
            <PayloadBlock value={step.output} label={`Hasil langkah ${step.step_index}`} />
          </div>
        </details>
      ) : null}
      <DraftedPosts postIds={postsOf(step)} />
      <DraftFeedback runId={runId} stepId={step.id} feedback={step.feedback} canRate={step.can_rate} />
    </li>
  );
}

function EventRow({ event }: { event: RunEvent }) {
  const detail = eventDetail(event.event_type, event.payload);
  return (
    <li className="flex flex-wrap items-start justify-between gap-2 py-2" data-testid="run-event" data-event={event.event_type}>
      <div className="min-w-0">
        <p className="text-sm text-white">
          <span className="font-medium">{eventLabel(event.event_type)}</span>
          {detail ? <span className="text-slate-300"> · {detail}</span> : null}
        </p>
        <p className="text-xs text-slate-500">
          #{event.seq} · {formatDateTime(event.created_at)}
        </p>
      </div>
      <Chip tone={trustTone(event.trust_level)}>{trustLabel(event.trust_level)}</Chip>
    </li>
  );
}

/** Each document once, with the parts the model was shown. A text without headings has no part worth naming. */
function documentsRead(shown: RunDocument[]): { read: RunDocument; parts: string }[] {
  return [...new Map(shown.map((read) => [read.version_id, read])).values()].map((read) => {
    const headings = [...new Set(shown.filter((part) => part.version_id === read.version_id).map((part) => part.heading))];
    const named = headings.map((heading) => (heading ? `bagian “${visibleText(heading)}”` : 'pembukanya'));
    return { read, parts: headings.some((heading) => heading !== '') ? ` · ${named.join(', ')}` : '' };
  });
}

export function RunDetailView({ runId }: { runId: string }) {
  const valid = isUuid(runId);
  // Polls while the run can still change and stops once it is terminal (the data stays on screen).
  const detail = usePolledResource<AgentRunDetail>(valid ? `/api/v1/agent-runs/${runId}` : null, undefined, ACTIVE_POLL_MS, {
    keepPollingWhile: (data) => isActiveRun(data.run.status),
  });
  const run = detail.data?.run;

  if (!valid) {
    return (
      <>
        <PageHeader title="Detail run" />
        <ErrorBanner message="Data tidak ditemukan." />
      </>
    );
  }
  if (detail.loading) {
    return <LoadingState label="Memuat run…" />;
  }
  if (!detail.data || !run) {
    return (
      <>
        <PageHeader title="Detail run" />
        <ErrorBanner message={describeApiError(detail.error)} />
      </>
    );
  }

  const { steps, approvals, events, usage, documents } = detail.data;
  return (
    <div className="space-y-6">
      <PageHeader
        title={`Run: ${visibleText(run.task_title)}`}
        description={
          <>
            <Link href={`/tasks/${run.task_id}`} className="underline underline-offset-2 hover:text-white">
              Buka task
            </Link>{' '}
            · ID run <span className="font-mono">{run.id}</span>
          </>
        }
        actions={
          <Chip tone={runStatusTone(run.status)}>
            <span data-testid="run-status">{runStatusLabel(run.status)}</span>
          </Chip>
        }
      />
      <UpdatedStamp updatedAt={detail.updatedAt} error={detail.error} />

      <Panel title="Ringkasan" titleId="run-summary-heading">
        <div className="space-y-4">
          <RunFacts run={run} />
          {run.failure_code ? (
            <div role="status" className="rounded-lg border border-rose-400/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-100">
              <p className="font-medium" data-testid="failure-code">
                {run.failure_code}
              </p>
              <p>{failureLabel(run.failure_code)}</p>
            </div>
          ) : null}
          {run.result_summary ? (
            <p className="text-sm text-slate-200" data-testid="result-summary">
              {visibleText(run.result_summary)}
            </p>
          ) : null}
          {run.plan_summary ? (
            <div>
              <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">
                Ringkasan rencana dari model (tidak tepercaya)
              </h3>
              <UntrustedText text={run.plan_summary} testId="plan-summary" />
            </div>
          ) : null}
          {run.can_cancel ? <CancelRunForm run={run} onCancelled={detail.reload} /> : null}
        </div>
      </Panel>

      <Panel title="Langkah rencana" titleId="run-steps-heading">
        {steps.length === 0 ? (
          <EmptyState>{isActiveRun(run.status) ? 'Rencana sedang disusun…' : 'Tidak ada langkah.'}</EmptyState>
        ) : (
          <ol className="divide-y divide-white/5" data-testid="run-steps">
            {steps.map((step) => (
              <StepRow key={step.id} runId={runId} step={step} />
            ))}
          </ol>
        )}
      </Panel>

      {documents.length > 0 ? (
        <Panel title="Dokumen yang dibaca AI" titleId="run-documents-heading">
          <p className="mb-2 text-sm text-slate-400">
            Aplikasi memilih potongan ini dari Knowledge Base karena cocok dengan task. Isinya hanya bahan bacaan: dokumen tidak
            bisa memberi AI izin apa pun.
          </p>
          <ul className="divide-y divide-white/5 text-sm" data-testid="run-documents">
            {documentsRead(documents).map(({ read, parts }) => (
              <li key={read.version_id} className="py-2">
                <Link
                  href={`/knowledge/${read.document_id}?version=${read.version_id}`}
                  className="text-violet-300 underline-offset-2 hover:underline"
                >
                  {visibleText(read.title)}
                </Link>{' '}
                <span className="text-slate-400">{`versi ${read.version}${parts}`}</span>
              </li>
            ))}
          </ul>
        </Panel>
      ) : null}

      {approvals.length > 0 ? (
        <Panel title="Approval" titleId="run-approvals-heading">
          <div className="space-y-4">
            {approvals.map((approval) => (
              <ApprovalCard key={approval.id} approval={approval} onDecided={detail.reload} showRunLink={false} />
            ))}
          </div>
        </Panel>
      ) : null}

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="Linimasa" titleId="run-events-heading">
          {events.length === 0 ? (
            <EmptyState>Belum ada kejadian.</EmptyState>
          ) : (
            <ol className="divide-y divide-white/5" data-testid="run-events">
              {events.map((event) => (
                <EventRow key={event.seq} event={event} />
              ))}
            </ol>
          )}
        </Panel>
        <Panel title="Panggilan model & biaya" titleId="run-usage-heading">
          {usage.length === 0 ? (
            <EmptyState>Belum ada panggilan model.</EmptyState>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <caption className="sr-only">Panggilan model</caption>
                <thead className="uppercase tracking-wide text-slate-400">
                  <tr>
                    <th scope="col" className="py-2 pr-3">Waktu</th>
                    <th scope="col" className="py-2 pr-3">Status</th>
                    <th scope="col" className="py-2 pr-3">Token</th>
                    <th scope="col" className="py-2 pr-3 text-right">Reservasi</th>
                    <th scope="col" className="py-2 pr-3 text-right">Biaya</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/5 text-slate-300">
                  {usage.map((row) => (
                    <tr key={row.id}>
                      <td className="py-2 pr-3">{formatDateTime(row.created_at)}</td>
                      <td className="py-2 pr-3">
                        {row.status}
                        {row.outcome ? ` · ${row.outcome}` : ''}
                        {row.stop_reason ? ` · ${visibleText(row.stop_reason)}` : ''}
                      </td>
                      <td className="py-2 pr-3">
                        {formatCount(row.input_tokens)} / {formatCount(row.output_tokens)}
                      </td>
                      <td className="py-2 pr-3 text-right font-mono">{formatUsd(row.reserved_usd)}</td>
                      <td className="py-2 pr-3 text-right font-mono">{formatUsd(row.cost_usd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}
