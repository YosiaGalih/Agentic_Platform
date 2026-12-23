'use client';

import { useState } from 'react';

import { useBusinessUnit } from '@/lib/businessUnit';
import { kopiUnitsWith } from '@/lib/permissions';
import { useMe } from '@/lib/session';
import type { MeBusinessUnit } from '@/lib/types';

import { inputClass } from '../ui';

/**
 * The KOPI_RETAIL unit a Kopi page works in: the topbar's unit when it is one where the user holds one of
 * `permissions`, else the first such unit; the page's own select can switch between them. The API checks the
 * unit again on every request.
 */
export function useKopiUnit(...permissions: string[]): {
  units: MeBusinessUnit[];
  unitId: string | null;
  setUnitId: (id: string) => void;
} {
  const me = useMe();
  const { selected } = useBusinessUnit();
  const seen = new Set<string>();
  const units = permissions
    .flatMap((permission) => kopiUnitsWith(me, permission))
    .filter((unit) => (seen.has(unit.id) ? false : (seen.add(unit.id), true)));
  const [chosen, setChosen] = useState<string | null>(null);
  const preferred = chosen ?? (selected !== 'all' ? selected : null);
  const unitId = units.some((unit) => unit.id === preferred) ? preferred : (units[0]?.id ?? null);
  return { units, unitId, setUnitId: setChosen };
}

export function KopiUnitSelect({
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
