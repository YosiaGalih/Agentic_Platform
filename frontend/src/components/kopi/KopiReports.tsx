'use client';

import { useId, useState } from 'react';

import { isCalendarDate, shiftDate } from '@/lib/format';
import { PERMISSIONS } from '@/lib/permissions';

import { cx, Forbidden, labelClass, inputClass, LoadingState, PageHeader } from '../ui';
import { useCurrentBusinessDate } from './businessDate';
import { DailyReport } from './DailyReport';
import { KopiUnitSelect, useKopiUnit } from './KopiUnit';
import { PeriodReport } from './PeriodReport';

type View = 'daily' | 'period';

function DateInput({ id, label, value, onChange }: { id: string; label: string; value: string; onChange: (value: string) => void }) {
  return (
    <div>
      <label htmlFor={id} className={labelClass}>
        {label}
      </label>
      <input id={id} type="date" className={inputClass} value={value} onChange={(event) => onChange(event.target.value)} />
    </div>
  );
}

/**
 * Laporan KOPI BUKA TUTUP: the daily report of a business date and the report of a period, with its CSV. `initialDay` is
 * the date of the address; anything that is no date is ignored.
 */
export function KopiReports({ initialDay = '' }: { initialDay?: string }) {
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiReportsRead);
  const today = useCurrentBusinessDate(unitId);
  const [view, setView] = useState<View>('daily');
  const [day, setDay] = useState(() => (isCalendarDate(initialDay) ? initialDay : ''));
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const ids = { unit: useId(), day: useId(), start: useId(), end: useId() };
  if (!unitId) {
    return <Forbidden message="Laporan Kopi terbuka bagi Finance dan Owner KOPI BUKA TUTUP." />;
  }
  const shownDay = day || today;
  const shownEnd = end || today;
  const shownStart = start || (shownEnd ? shiftDate(shownEnd, -6) : null);
  return (
    <div className="space-y-6" key={unitId}>
      <PageHeader
        title="Laporan Kopi"
        description="Angka penjualan, HPP dan laba kotor dihitung server. Laporan hari yang belum ditutup bertanda Sementara."
        actions={<KopiUnitSelect id={ids.unit} units={units} unitId={unitId} onChange={setUnitId} />}
      />
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div role="tablist" aria-label="Jenis laporan" className="flex gap-2">
          {(
            [
              ['daily', 'Harian'],
              ['period', 'Periode'],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={view === key}
              onClick={() => setView(key)}
              className={cx('rounded-lg px-3 py-1.5 text-sm', view === key ? 'bg-violet-500/25 text-white ring-1 ring-violet-400/40' : 'text-slate-300 hover:bg-white/5')}
            >
              {label}
            </button>
          ))}
        </div>
        {view === 'daily' ? (
          <DateInput id={ids.day} label="Tanggal" value={shownDay ?? ''} onChange={setDay} />
        ) : (
          <div className="flex gap-3">
            <DateInput id={ids.start} label="Dari" value={shownStart ?? ''} onChange={setStart} />
            <DateInput id={ids.end} label="Sampai" value={shownEnd ?? ''} onChange={setEnd} />
          </div>
        )}
      </div>
      {view === 'daily' ? (
        shownDay ? <DailyReport businessUnitId={unitId} businessDate={shownDay} /> : <LoadingState />
      ) : shownStart && shownEnd ? (
        <PeriodReport businessUnitId={unitId} start={shownStart} end={shownEnd} />
      ) : (
        <LoadingState />
      )}
    </div>
  );
}
