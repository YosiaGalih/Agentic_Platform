import type { ComponentPropsWithoutRef, ReactNode, Ref } from 'react';

import { formatTime, type Tone } from '@/lib/format';
import { formatPayload, visibleText } from '@/lib/safeText';

export function cx(...classes: Array<string | false | null | undefined>): string {
  return classes.filter(Boolean).join(' ');
}

export const buttonClass = {
  primary:
    'inline-flex items-center justify-center gap-2 rounded-lg bg-violet-600 px-3 py-2 text-sm font-medium text-white shadow-sm hover:bg-violet-500 disabled:cursor-not-allowed disabled:opacity-50 motion-safe:transition-colors',
  secondary:
    'inline-flex items-center justify-center gap-2 rounded-lg border border-white/15 bg-white/5 px-3 py-2 text-sm font-medium text-slate-100 hover:bg-white/10 disabled:cursor-not-allowed disabled:opacity-50 motion-safe:transition-colors',
  danger:
    'inline-flex items-center justify-center gap-2 rounded-lg bg-rose-600 px-3 py-2 text-sm font-medium text-white hover:bg-rose-500 disabled:cursor-not-allowed disabled:opacity-50 motion-safe:transition-colors',
  ghost:
    'inline-flex items-center justify-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-slate-300 hover:bg-white/10 hover:text-white disabled:cursor-not-allowed disabled:opacity-50',
} as const;

export const inputClass =
  'w-full rounded-lg border border-white/15 bg-slate-950/60 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500';

export const labelClass = 'mb-1 block text-xs font-medium uppercase tracking-wide text-slate-400';

const toneClasses: Record<Tone, string> = {
  neutral: 'bg-slate-500/15 text-slate-200 ring-slate-400/30',
  info: 'bg-sky-500/15 text-sky-200 ring-sky-400/30',
  warning: 'bg-amber-500/15 text-amber-200 ring-amber-400/30',
  success: 'bg-emerald-500/15 text-emerald-200 ring-emerald-400/30',
  danger: 'bg-rose-500/15 text-rose-200 ring-rose-400/30',
  violet: 'bg-violet-500/15 text-violet-200 ring-violet-400/30',
};

export function Chip({ tone = 'neutral', children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span
      className={cx(
        'inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset',
        toneClasses[tone],
      )}
    >
      {children}
    </span>
  );
}

/** The roadmap phase of a feature; null means the roadmap does not schedule it yet. */
export function PhaseBadge({ phase }: { phase: number | null }) {
  return (
    <span className="inline-flex shrink-0 items-center rounded-full bg-white/5 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-400 ring-1 ring-inset ring-white/10">
      {phase === null ? 'Belum terjadwal' : `Phase ${phase}`}
    </span>
  );
}

export function Panel({
  title,
  titleId,
  actions,
  children,
  className,
  ...rest
}: {
  title?: ReactNode;
  titleId?: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
} & Omit<ComponentPropsWithoutRef<'section'>, 'title'>) {
  return (
    <section
      className={cx(
        'rounded-xl border border-white/10 bg-slate-900/60 p-5 shadow-lg shadow-black/20 backdrop-blur-sm',
        className,
      )}
      aria-labelledby={title && titleId ? titleId : undefined}
      {...rest}
    >
      {(title || actions) && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          {title ? (
            <h2 id={titleId} className="text-base font-semibold text-white">
              {title}
            </h2>
          ) : (
            <span />
          )}
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

export function PageHeader({ title, description, actions }: { title: string; description?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-white">{title}</h1>
        {description ? <p className="mt-1 max-w-3xl text-sm text-slate-400">{description}</p> : null}
      </div>
      {actions}
    </header>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed border-white/10 px-4 py-6 text-center text-sm text-slate-400">
      {children}
    </div>
  );
}

export function ErrorBanner({ message }: { message: string }) {
  return (
    <div role="alert" className="rounded-lg border border-rose-400/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-100">
      {message}
    </div>
  );
}

/** A banner given a `ref` can take focus (`tabIndex={-1}`), e.g. to show the outcome of a closed dialog. */
export function SuccessBanner({ message, ref }: { message: string; ref?: Ref<HTMLDivElement> }) {
  return (
    <div
      ref={ref}
      role="status"
      tabIndex={ref ? -1 : undefined}
      className="rounded-lg border border-emerald-400/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-100"
    >
      {message}
    </div>
  );
}

export function Forbidden({ message }: { message?: string }) {
  return (
    <div role="alert" className="rounded-xl border border-amber-400/30 bg-amber-500/10 p-6 text-amber-100">
      <h2 className="text-lg font-semibold">Akses ditolak</h2>
      <p className="mt-1 text-sm text-amber-100/80">
        {message ?? 'Anda tidak memiliki izin untuk membuka halaman ini. Hubungi Owner bila Anda memerlukan akses.'}
      </p>
    </div>
  );
}

export function LoadingState({ label = 'Memuat…' }: { label?: string }) {
  return (
    <p role="status" aria-live="polite" className="py-4 text-sm text-slate-400">
      {label}
    </p>
  );
}

export function FieldHint({ id, error }: { id: string; error?: string }) {
  if (!error) {
    return null;
  }
  return (
    <p id={id} className="mt-1 text-xs text-rose-300">
      {error}
    </p>
  );
}

/**
 * Untrusted structured data (approval payloads, proposed tool arguments, event payloads) shown as text in
 * a <pre>: React escapes markup, and `formatPayload` reveals invisible and direction-changing characters.
 */
export function PayloadBlock({ value, label, testId }: { value: unknown; label: string; testId?: string }) {
  return (
    <pre
      aria-label={label}
      data-testid={testId}
      className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-white/10 bg-slate-950/70 p-3 font-mono text-xs leading-relaxed text-slate-200"
    >
      {formatPayload(value)}
    </pre>
  );
}

/** Untrusted prose (e.g. a model's plan summary): plain text, line breaks kept, hidden characters revealed. */
export function UntrustedText({ text, testId }: { text: string | null | undefined; testId?: string }) {
  if (!text) {
    return null;
  }
  return (
    <p data-testid={testId} className="whitespace-pre-wrap break-words text-sm text-slate-200">
      {visibleText(text)}
    </p>
  );
}

/** "Last updated" stamp of a polled view; says so when a refresh failed and older data is shown. */
export function UpdatedStamp({ updatedAt, error }: { updatedAt: number | undefined; error?: unknown }) {
  if (updatedAt === undefined) {
    return null;
  }
  return (
    <p className="text-xs text-slate-500" data-testid="updated-stamp">
      Terakhir diperbarui {formatTime(updatedAt)}
      {error ? <span className="text-amber-300"> · gagal memperbarui, menampilkan data terakhir</span> : null}
    </p>
  );
}
