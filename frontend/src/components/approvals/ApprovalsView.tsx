'use client';

import Link from 'next/link';
import { useState } from 'react';

import { describeApiError } from '@/lib/api';
import {
  APPROVAL_STATUS_FILTERS,
  approvalStatusLabel,
  approvalStatusTone,
  riskLabel,
  riskTone,
  toolLabel,
} from '@/lib/agentFormat';
import { useBusinessUnit } from '@/lib/businessUnit';
import { formatDateTime } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import { businessUnitName, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe, useSession } from '@/lib/session';
import type { Approval, ApprovalStatus } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel } from '../ui';

export function ApprovalsView() {
  const me = useMe();
  const { hasAnyBu, hasInBu } = useSession();
  const { selected } = useBusinessUnit();
  const [status, setStatus] = useState<ApprovalStatus | ''>('PENDING');
  const canRead = hasAnyBu(PERMISSIONS.approvalsRead);
  const unitAllowed = selected === 'all' || hasInBu(PERMISSIONS.approvalsRead, selected);

  const list = usePaginatedList<Approval>(canRead && unitAllowed ? '/api/v1/approvals' : null, {
    business_unit_id: selected === 'all' ? undefined : selected,
    status: status || undefined,
    limit: 20,
  });

  if (!canRead) {
    return (
      <>
        <PageHeader title="Approvals" />
        <Forbidden message="Anda belum memiliki akses untuk melihat approval." />
      </>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Approvals"
        description="Tindakan agent berisiko sedang dan tinggi menunggu keputusan manusia. Periksa isi tindakan sebelum menyetujui."
      />
      <Panel
        title="Daftar approval"
        titleId="approval-list-heading"
        actions={
          <div className="flex flex-wrap gap-2">
            <label htmlFor="approval-status-filter" className="sr-only">
              Filter status approval
            </label>
            <select
              id="approval-status-filter"
              className={`${inputClass} w-56`}
              value={status}
              onChange={(event) => setStatus(event.target.value as ApprovalStatus | '')}
            >
              <option value="">Semua status</option>
              {APPROVAL_STATUS_FILTERS.map((value) => (
                <option key={value} value={value}>
                  {approvalStatusLabel(value)}
                </option>
              ))}
            </select>
            <button type="button" className={buttonClass.secondary} onClick={list.reload}>
              Muat ulang
            </button>
          </div>
        }
      >
        {!unitAllowed ? (
          <Forbidden message="Anda tidak memiliki akses untuk melihat approval di unit bisnis ini." />
        ) : list.loading ? (
          <LoadingState label="Memuat approval…" />
        ) : list.error ? (
          <ErrorBanner message={describeApiError(list.error)} />
        ) : list.items.length === 0 ? (
          <EmptyState>Tidak ada approval{status ? ` dengan status “${approvalStatusLabel(status)}”` : ''}.</EmptyState>
        ) : (
          <ul className="divide-y divide-white/5" data-testid="approval-rows">
            {list.items.map((approval) => (
              <li key={approval.id} className="flex flex-wrap items-start justify-between gap-3 py-3">
                <div className="min-w-0">
                  <Link
                    href={`/approvals/${approval.id}`}
                    className="font-medium text-white underline-offset-2 hover:underline"
                  >
                    {toolLabel(approval.tool_name)} — {visibleText(approval.task_title)}
                  </Link>
                  <p className="text-xs text-slate-400">
                    {businessUnitName(me, approval.business_unit_id)} · diminta {approval.requested_by.display_name},{' '}
                    {formatDateTime(approval.requested_at)} · kedaluwarsa {formatDateTime(approval.expires_at)}
                  </p>
                </div>
                <div className="flex flex-wrap gap-1">
                  <Chip tone={riskTone(approval.risk_level)}>{riskLabel(approval.risk_level)}</Chip>
                  <Chip tone={approvalStatusTone(approval.status)}>{approvalStatusLabel(approval.status)}</Chip>
                  {approval.status === 'PENDING' && approval.can_decide ? <Chip tone="violet">Bisa Anda putuskan</Chip> : null}
                </div>
              </li>
            ))}
          </ul>
        )}
        {list.loadMoreError ? (
          <div className="mt-3">
            <ErrorBanner message={describeApiError(list.loadMoreError)} />
          </div>
        ) : null}
        {list.nextCursor ? (
          <div className="mt-4 flex justify-center">
            <button
              type="button"
              className={buttonClass.secondary}
              onClick={() => void list.loadMore()}
              disabled={list.loadingMore}
            >
              {list.loadingMore ? 'Memuat…' : 'Muat lagi'}
            </button>
          </div>
        ) : null}
      </Panel>
    </div>
  );
}
