import { NUMBERS, numberText } from '@/lib/marketingFormat';
import type { PostNumbers } from '@/lib/types';

/** Every number of a post or a campaign; one nobody wrote down says so. `counted`: of how many posts each sum is. */
export function Numbers({ numbers, counted }: { numbers: PostNumbers; counted?: Record<keyof PostNumbers, number> }) {
  return (
    <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
      {NUMBERS.map(({ name, label }) => (
        <div key={name} className="rounded-lg border border-white/10 bg-slate-950/40 px-3 py-2">
          <dt className="text-xs text-slate-400">{label}</dt>
          <dd className={numbers[name] === null ? 'text-sm text-slate-400' : 'text-lg font-semibold text-white'}>{numberText(numbers[name])}</dd>
          {counted && numbers[name] !== null ? <dd className="text-xs text-slate-500">{`dari ${counted[name]} kiriman`}</dd> : null}
        </div>
      ))}
    </dl>
  );
}
