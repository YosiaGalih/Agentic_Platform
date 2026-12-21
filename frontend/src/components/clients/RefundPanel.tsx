'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';

import { describeClientError, formatRupiah } from '@/lib/clientFormat';
import { usePaginatedList } from '@/lib/hooks';
import { canRequestRefunds } from '@/lib/permissions';
import { useMe } from '@/lib/session';
import type { ClientProject, ClientRefund } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, LoadingState, Panel, SuccessBanner } from '../ui';
import { RefundRequestDialog } from './RefundDialogs';
import { RefundRows } from './RefundRows';

/**
 * The refunds of a cancelled project (DESIGN section 5.13): the list for readers of clients.invoices.read and
 * "Minta refund…" for Finance. Decisions and transfers are made on the refunds page.
 */
export function RefundPanel({ project }: { project: ClientProject }) {
  const me = useMe();
  const unitId = project.business_unit_id;
  const mayRequest = canRequestRefunds(me, unitId);
  const [requesting, setRequesting] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const query = useMemo(() => ({ business_unit_id: unitId, client_project_id: project.id, limit: 50 }), [unitId, project.id]);
  const refunds = usePaginatedList<ClientRefund>('/api/v1/client-refunds', query);

  return (
    <div data-testid="refund-panel">
      <Panel
        title="Refund"
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <Link href="/clients/refunds" className="text-sm text-violet-300 hover:underline">
              Halaman refund
            </Link>
            {mayRequest ? (
              <button
                type="button"
                className={buttonClass.secondary}
                onClick={() => {
                  setMessage(null);
                  setRequesting(true);
                }}
              >
                Minta refund…
              </button>
            ) : null}
          </div>
        }
      >
        <div className="space-y-3">
          {message ? <SuccessBanner message={message} /> : null}
          {refunds.error ? <ErrorBanner message={describeClientError(refunds.error)} /> : null}
          {refunds.loading ? <LoadingState label="Memuat refund…" /> : null}
          {!refunds.loading && !refunds.error && refunds.items.length === 0 ? <EmptyState>Belum ada refund untuk proyek ini.</EmptyState> : null}
          <RefundRows refunds={refunds.items} showProject={false} />
        </div>
      </Panel>
      {requesting ? (
        <RefundRequestDialog
          project={project}
          onCancel={() => setRequesting(false)}
          onRequested={(refund) => {
            setRequesting(false);
            setMessage(`Refund ${formatRupiah(refund.amount)} diajukan dan menunggu persetujuan Owner.`);
            refunds.reload();
          }}
        />
      ) : null}
    </div>
  );
}
