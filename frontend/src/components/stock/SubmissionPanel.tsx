'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';

import { label, tone } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { canApproveStock, canEditStock, isGlobalOwner } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import {
  CLOSED_SUBMISSION_STATUSES,
  describeStockError,
  platformLabel,
  REJECTION_CODE_LABELS,
  RIGHTS_BLOCK_LABELS,
  SUBMISSION_STATUS_LABELS,
  SUBMISSION_STATUS_TONES,
} from '@/lib/stockFormat';
import type { StockSubmissionDetail } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, LoadingState, Panel, SuccessBanner } from '../ui';
import { ApproveSubmissionDialog } from './ApproveSubmissionDialog';
import { MarketplaceStatusForm } from './MarketplaceStatusForm';
import { PackagePanel } from './PackagePanel';
import { TakedownBanner } from './TakedownBanner';
import { UploadGuide } from './UploadGuide';

/** The requester attested the Adobe AI disclosure: the clip is AI, and the upload must say so. */
function isAiSubmission(submission: StockSubmissionDetail): boolean {
  return Object.hasOwn(submission.attestations, 'AI_DISCLOSURE') || submission.checklist.items.some((item) => item.code === 'AI_DISCLOSURE');
}

function Fact({ term, children, testId }: { term: string; children: React.ReactNode; testId?: string }) {
  return (
    <div>
      <dt className="text-xs uppercase tracking-wide text-slate-500">{term}</dt>
      <dd className="break-words text-sm text-slate-100" data-testid={testId}>
        {children}
      </dd>
    </div>
  );
}

/**
 * One submission: where it stands, what it carries, its package and upload guide, the marketplace status
 * form and its history. Which actions show follows the user's permissions in the submission's unit; the API
 * decides every one of them again.
 *
 * `approveRequested` (the page address) opens the approval dialog once the submission is read, when it still
 * waits for approval and the user may approve: the dialog survives the return from an MFA step-up.
 * `onApproveChange` writes the open dialog to the address.
 */
export function SubmissionPanel({
  submissionId,
  approveRequested,
  onApproveChange,
  onChanged,
}: {
  submissionId: string;
  approveRequested: boolean;
  onApproveChange: (open: boolean) => void;
  onChanged: () => void;
}) {
  const me = useMe();
  const resource = useApiResource<StockSubmissionDetail>(`/api/v1/stock/submissions/${submissionId}`, undefined, { keepPreviousData: true });
  const [override, setOverride] = useState<StockSubmissionDetail | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const latest = override?.id === submissionId ? override : null;
  const submission = latest && (!resource.data || latest.version >= resource.data.version) ? latest : resource.data;
  const canApprove = submission ? canApproveStock(me, submission.business_unit_id) : false;
  const waiting = submission?.status === 'READY_FOR_APPROVAL';
  // The API refuses self-approval to everyone but the Owner: such a requester may still decline.
  const ownRequest = Boolean(submission && me && submission.requested_by.id === me.user.id && !isGlobalOwner(me));

  // The dialog is open while the address asks for it (set when opened, kept through a step-up) and the
  // submission still waits for an approver; a stale request in the address is forgotten.
  const approving = approveRequested && waiting && canApprove;
  useEffect(() => {
    if (approveRequested && submission && me && !(waiting && canApprove)) {
      onApproveChange(false);
    }
  }, [approveRequested, submission, me, waiting, canApprove, onApproveChange]);

  if (resource.loading && !submission) {
    return <LoadingState label="Memuat pengajuan…" />;
  }
  if (!submission) {
    return <ErrorBanner message={describeStockError(resource.error)} />;
  }

  const canEdit = canEditStock(me, submission.business_unit_id);
  const closed = CLOSED_SUBMISSION_STATUSES.has(submission.status);
  const changed = (result: StockSubmissionDetail, text: string) => {
    setOverride(result);
    setMessage(text);
    resource.reload();
    onChanged();
  };

  function openApprove() {
    onApproveChange(true);
  }

  function closeApprove() {
    onApproveChange(false);
  }

  return (
    <div className="space-y-4" data-testid="submission-panel">
      <Panel
        title={`${visibleText(submission.item_title)} · ${platformLabel(submission.platform_key)}`}
        titleId="submission-heading"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Chip tone={tone(SUBMISSION_STATUS_TONES, submission.status)}>
              <span data-testid="submission-status">{visibleText(label(SUBMISSION_STATUS_LABELS, submission.status))}</span>
            </Chip>
            <Link href={`/stock/items/${submission.item_id}`} className={buttonClass.ghost}>
              Buka item
            </Link>
          </div>
        }
      >
        <div className="space-y-4">
          {message ? <SuccessBanner message={message} /> : null}
          <TakedownBanner submission={submission} />
          {!closed && submission.rights_blocks.length > 0 && !submission.needs_takedown ? (
            <div role="status" className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100">
              <p className="font-medium">Gerbang hak pakai menolak klip ini sekarang: persetujuan dan unduhan paket akan ditolak.</p>
              <ul className="mt-1 list-disc pl-5">
                {submission.rights_blocks.map((block) => (
                  <li key={block}>{visibleText(label(RIGHTS_BLOCK_LABELS, block))}</li>
                ))}
              </ul>
            </div>
          ) : null}
          <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <Fact term="File paket">
              <code>{visibleText(submission.package_filename)}</code>
            </Fact>
            <Fact term="Diminta">
              {visibleText(submission.requested_by.display_name)}, {formatDateTime(submission.requested_at)}
            </Fact>
            {submission.approved_by && submission.approved_at ? (
              <Fact term="Disetujui">
                {visibleText(submission.approved_by.display_name)}, {formatDateTime(submission.approved_at)}
              </Fact>
            ) : null}
            {submission.submitted_at ? <Fact term="Dikirim">{formatDateTime(submission.submitted_at)}</Fact> : null}
            {submission.external_asset_id ? (
              <Fact term="ID di marketplace">
                <code>{visibleText(submission.external_asset_id)}</code>
              </Fact>
            ) : null}
            {submission.rejection_code ? (
              <Fact term="Alasan marketplace">{visibleText(label(REJECTION_CODE_LABELS, submission.rejection_code))}</Fact>
            ) : null}
            {submission.decline_reason ? (
              <Fact term="Alasan penolakan penyetuju" testId="submission-decline-reason">
                {visibleText(submission.decline_reason)}
              </Fact>
            ) : null}
            {submission.status_note ? (
              <Fact term="Catatan" testId="submission-note">
                {visibleText(submission.status_note)}
              </Fact>
            ) : null}
            <Fact term={`Metadata v${submission.metadata.version_number}`}>{visibleText(submission.metadata.title)}</Fact>
          </dl>
          {waiting && canApprove ? (
            <button type="button" className={ownRequest ? buttonClass.secondary : buttonClass.primary} onClick={openApprove}>
              {ownRequest ? 'Tinjau…' : 'Tinjau & setujui…'}
            </button>
          ) : null}
          {waiting && !canApprove ? (
            <p className="text-sm text-slate-400">Menunggu Owner atau Administrator meninjau dan menyetujui pengajuan ini.</p>
          ) : null}
        </div>
      </Panel>

      {canEdit && (submission.status === 'APPROVED_TO_SUBMIT' || submission.status === 'SUBMITTED') ? (
        <Panel title="Paket dan upload manual" titleId="submission-package-heading">
          <div className="space-y-4">
            <PackagePanel submission={submission} />
            <UploadGuide platformKey={submission.platform_key} aiGenerated={isAiSubmission(submission)} packageFilename={submission.package_filename} />
          </div>
        </Panel>
      ) : null}

      {canEdit && !closed ? (
        <Panel title="Status di marketplace" titleId="submission-status-heading">
          <MarketplaceStatusForm key={`${submission.id}:${submission.version}`} submission={submission} onRecorded={changed} />
        </Panel>
      ) : null}

      <Panel title="Riwayat" titleId="submission-history-heading">
        <ol className="space-y-2 border-l border-white/10 pl-4" data-testid="submission-transitions">
          {submission.transitions.map((transition, index) => (
            <li key={`${transition.to_status}:${transition.at}:${index}`} className="text-sm">
              <p className="text-slate-100">{visibleText(label(SUBMISSION_STATUS_LABELS, transition.to_status))}</p>
              <p className="text-xs text-slate-400">
                {visibleText(transition.by.display_name)} · {formatDateTime(transition.at)}
                {transition.note ? ` · ${visibleText(transition.note)}` : ''}
              </p>
            </li>
          ))}
        </ol>
      </Panel>

      {approving ? (
        <ApproveSubmissionDialog submission={submission} ownRequest={ownRequest} onCancel={closeApprove} onDecided={(result, text) => {
          closeApprove();
          changed(result, text);
        }} />
      ) : null}
    </div>
  );
}
