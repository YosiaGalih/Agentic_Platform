'use client';

import { useId, useState } from 'react';

import { useApiResource } from '@/lib/hooks';
import { describeKopiError, differenceText, formatValue } from '@/lib/kopiFormat';
import { PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import type { KopiChannel, KopiPayout } from '@/lib/types';

import { ErrorBanner, Forbidden, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { KopiUnitSelect, useKopiUnit } from './KopiUnit';
import { PayoutForm } from './PayoutForm';
import { PayoutList } from './PayoutList';

/** Pencairan marketplace: what each marketplace paid into the bank, against what its orders should have paid. */
export function KopiPayouts() {
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiPayoutsRecord);
  const selectId = useId();
  const payouts = useApiResource<{ items: KopiPayout[] }>(unitId ? '/api/v1/kopi/payouts' : null, { business_unit_id: unitId ?? undefined });
  const channels = useApiResource<{ items: KopiChannel[] }>(unitId ? '/api/v1/kopi/channels' : null, { business_unit_id: unitId ?? undefined });
  const [done, setDone] = useState<string | null>(null);
  if (!unitId) {
    return <Forbidden message="Pencairan marketplace dicatat Finance atau Owner KOPI BUKA TUTUP." />;
  }
  return (
    <div className="space-y-6" key={unitId}>
      <PageHeader
        title="Pencairan marketplace"
        description="Catat uang yang masuk rekening dari marketplace per periode. Harapan dan selisih dihitung server dari pesanan periode itu."
        actions={<KopiUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />}
      />
      <Panel title="Pencairan baru">
        {channels.error ? <ErrorBanner message={describeKopiError(channels.error)} /> : null}
        {channels.data ? (
          <PayoutForm
            businessUnitId={unitId}
            channels={channels.data.items}
            onRecorded={(payout) => {
              setDone(
                `Pencairan ${visibleText(payout.channel_name)} dicatat: ${formatValue(payout.amount)} (harapan ${formatValue(payout.expected)}, ${differenceText(payout.difference)}).`,
              );
              payouts.reload();
            }}
          />
        ) : !channels.error ? (
          <LoadingState />
        ) : null}
        {done ? <SuccessBanner message={done} /> : null}
      </Panel>
      <Panel title="Pencairan tercatat">
        {payouts.error ? <ErrorBanner message={describeKopiError(payouts.error)} /> : null}
        {payouts.data ? <PayoutList payouts={payouts.data.items} /> : !payouts.error ? <LoadingState /> : null}
      </Panel>
    </div>
  );
}
