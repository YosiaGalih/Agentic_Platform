import { plannedAt } from '@/lib/marketingFormat';

import { TextField } from '../kopi/fields';

export interface Planned {
  day: string;
  time: string;
}

/** Half a moment cannot be sent: a day without an hour, or the other way round. */
export const isHalf = ({ day, time }: Planned) => (day === '') !== (time === '') || (day !== '' && plannedAt(day, time) === null);

/** When it should go online, in WIB. */
export function PlannedTime({ value, onChange, error }: { value: Planned; onChange: (value: Planned) => void; error?: string }) {
  const half = isHalf(value) ? 'Isi tanggal dan jamnya, atau kosongkan keduanya.' : undefined;
  return (
    <div className="grid grid-cols-2 gap-3">
      <TextField id="post-day" label="Tanggal" type="date" value={value.day} onChange={(day) => onChange({ ...value, day })} error={error} />
      <TextField id="post-time" label="Jam (WIB)" type="time" value={value.time} onChange={(time) => onChange({ ...value, time })} hint={half} />
    </div>
  );
}
