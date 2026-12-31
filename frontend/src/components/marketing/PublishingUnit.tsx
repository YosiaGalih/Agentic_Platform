'use client';

import { useState } from 'react';

import { useBusinessUnit } from '@/lib/businessUnit';
import { publishingUnitsWith } from '@/lib/permissions';
import { useMe } from '@/lib/session';
import type { MeBusinessUnit } from '@/lib/types';

import { inputClass } from '../ui';

/**
 * The units a page of the calendar shows: `first` when a link asks for it, else the topbar's when it publishes, else all of
 * them together (`unitId` null). The API checks the unit again on every request.
 */
export function usePublishingUnit(first?: string): { units: MeBusinessUnit[]; unitId: string | null; setUnitId: (id: string | null) => void } {
  const me = useMe();
  const { selected } = useBusinessUnit();
  const units = publishingUnitsWith(me, 'read');
  const [chosen, setChosen] = useState<string | null | undefined>(first);
  const preferred = chosen === undefined ? selected : chosen;
  const unitId = units.find((unit) => unit.id === preferred)?.id ?? null;
  return { units, unitId, setUnitId: setChosen };
}

export function PublishingUnitSelect({ units, unitId, onChange }: { units: MeBusinessUnit[]; unitId: string | null; onChange: (id: string | null) => void }) {
  if (units.length < 2) {
    return null;
  }
  return (
    <div className="w-56">
      <label htmlFor="publishing-unit" className="sr-only">
        Unit yang ditampilkan
      </label>
      <select id="publishing-unit" className={inputClass} value={unitId ?? ''} onChange={(event) => onChange(event.target.value === '' ? null : event.target.value)}>
        <option value="">Semua unit</option>
        {units.map((unit) => (
          <option key={unit.id} value={unit.id}>
            {unit.name}
          </option>
        ))}
      </select>
    </div>
  );
}
