'use client';

import { useId, useState } from 'react';

import { jakartaToday, monthsBefore } from '@/lib/clientFormat';
import { PERMISSIONS } from '@/lib/permissions';

import { Forbidden, inputClass, labelClass, PageHeader } from '../ui';
import { CashFlowReportPanel } from './CashFlowReport';
import { ClientUnitSelect, useClientUnit } from './ClientUnit';
import { PipelineReportPanel } from './PipelineReport';
import { ReceivablesReportPanel } from './ReceivablesReport';

const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;

/**
 * Client Services reports for Finance and the Owner (DESIGN section 5.14): receivables by age today, money in
 * per month and the quote pipeline, each with its CSV. The last six months by default; every figure comes from
 * the API.
 */
export function ReportsPage() {
  const { units, unitId, setUnitId } = useClientUnit(PERMISSIONS.clientsReportsRead);
  const [to, setTo] = useState(() => jakartaToday().slice(0, 7));
  const [from, setFrom] = useState(() => monthsBefore(jakartaToday().slice(0, 7), 5));
  const selectId = useId();
  const fromId = useId();
  const toId = useId();

  if (!unitId) {
    return <Forbidden message="Laporan terbuka bagi Finance dan Owner di unit layanan video klien." />;
  }
  const monthsValid = MONTH.test(from) && MONTH.test(to);
  return (
    <div className="space-y-6">
      <PageHeader
        title="Laporan layanan klien"
        description="Piutang, uang masuk (uang dan PPh 23 terpisah) dan pipeline penawaran. Angka dihitung server."
        actions={<ClientUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />}
      />
      <ReceivablesReportPanel unitId={unitId} />
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <label htmlFor={fromId} className={labelClass}>
            Dari bulan
          </label>
          <input id={fromId} type="month" className={`${inputClass} w-44`} value={from} onChange={(event) => setFrom(event.target.value)} />
        </div>
        <div>
          <label htmlFor={toId} className={labelClass}>
            Sampai bulan
          </label>
          <input id={toId} type="month" className={`${inputClass} w-44`} value={to} onChange={(event) => setTo(event.target.value)} />
        </div>
        {!monthsValid ? <p className="text-sm text-amber-200">Isi kedua bulan.</p> : null}
      </div>
      {monthsValid ? (
        <>
          <CashFlowReportPanel unitId={unitId} from={from} to={to} />
          <PipelineReportPanel unitId={unitId} from={from} to={to} />
        </>
      ) : null}
    </div>
  );
}
