'use client';

import Link from 'next/link';

import { describeApiError } from '@/lib/api';
import { useApiResource } from '@/lib/hooks';
import { isUuid } from '@/lib/safeText';
import type { Approval } from '@/lib/types';

import { buttonClass, ErrorBanner, LoadingState, PageHeader } from '../ui';
import { ApprovalCard } from './ApprovalCard';

export function ApprovalDetailView({ approvalId }: { approvalId: string }) {
  const valid = isUuid(approvalId);
  const approval = useApiResource<Approval>(valid ? `/api/v1/approvals/${approvalId}` : null, undefined, {
    keepPreviousData: true,
  });

  return (
    <div className="space-y-6">
      <PageHeader
        title="Detail approval"
        actions={
          <Link href="/approvals" className={buttonClass.secondary}>
            Kembali ke daftar
          </Link>
        }
      />
      {!valid ? (
        <ErrorBanner message="Data tidak ditemukan." />
      ) : approval.loading && !approval.data ? (
        <LoadingState label="Memuat approval…" />
      ) : !approval.data ? (
        <ErrorBanner message={describeApiError(approval.error)} />
      ) : (
        <ApprovalCard approval={approval.data} onDecided={() => approval.reload()} />
      )}
    </div>
  );
}
