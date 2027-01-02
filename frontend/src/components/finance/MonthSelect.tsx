'use client';

import { formatMonth } from '@/lib/clientFormat';
import type { FinanceMonth } from '@/lib/types';

import { inputClass, labelClass } from '../ui';

export const MONTHS_PATH = '/api/v1/finance/months';

const optionText = ({ month, over, locked_at: locked }: FinanceMonth) => `${formatMonth(month)}${locked !== null ? ' (terkunci)' : over ? '' : ' (berjalan)'}`;

/** The months there is something to say about; one of the address that is older stays chosen. */
export function MonthSelect({ id, months, value, onChange }: { id: string; months: FinanceMonth[] | undefined; value: string; onChange: (month: string) => void }) {
  const known = months ?? [];
  return (
    <div className="w-52">
      <label htmlFor={id} className={labelClass}>
        Bulan
      </label>
      <select id={id} className={inputClass} value={value} onChange={(event) => onChange(event.target.value)}>
        {known.some((month) => month.month === value) ? null : <option value={value}>{formatMonth(value)}</option>}
        {known.map((month) => (
          <option key={month.month} value={month.month}>
            {optionText(month)}
          </option>
        ))}
      </select>
    </div>
  );
}
