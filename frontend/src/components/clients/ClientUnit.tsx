'use client';

import { useState } from 'react';

import { useBusinessUnit } from '@/lib/businessUnit';
import { clientUnitsWith } from '@/lib/permissions';
import { useMe } from '@/lib/session';
import type { MeBusinessUnit } from '@/lib/types';

import { inputClass } from '../ui';

/**
 * The CLIENT_SERVICES unit a client page works in: the topbar's unit when it is one where the user holds
 * `permission`, else the first such unit; the page's own select can switch between them. The API checks the
 * unit again on every request.
 */
export function useClientUnit(permission: string): {
  units: MeBusinessUnit[];
  unitId: string | null;
  setUnitId: (id: string) => void;
} {
  const me = useMe();
  const { selected } = useBusinessUnit();
  const units = clientUnitsWith(me, permission);
  const [chosen, setChosen] = useState<string | null>(null);
  const preferred = chosen ?? (selected !== 'all' ? selected : null);
  const unitId = units.some((unit) => unit.id === preferred) ? preferred : (units[0]?.id ?? null);
  return { units, unitId, setUnitId: setChosen };
}

export function ClientUnitSelect({
  id,
  units,
  unitId,
  onChange,
}: {
  id: string;
  units: MeBusinessUnit[];
  unitId: string | null;
  onChange: (id: string) => void;
}) {
  if (units.length < 2) {
    return null;
  }
  return (
    <>
      <label htmlFor={id} className="sr-only">
        Unit bisnis
      </label>
      <select id={id} className={`${inputClass} w-56`} value={unitId ?? ''} onChange={(event) => onChange(event.target.value)}>
        {units.map((unit) => (
          <option key={unit.id} value={unit.id}>
            {unit.name}
          </option>
        ))}
      </select>
    </>
  );
}
