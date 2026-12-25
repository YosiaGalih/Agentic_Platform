'use client';

import { useState } from 'react';

import { api } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { describeKopiError, formatPercent, formatValue } from '@/lib/kopiFormat';
import { hasHiddenCharacters, visibleText } from '@/lib/safeText';
import type { FilledDraft, KopiDraft, KopiFilledDraft, KopiPreview } from '@/lib/types';

import { DraftRatingFor, type TaskDraftsResource } from '../agents/TaskDrafts';
import { buttonClass, Chip, EmptyState, ErrorBanner, labelClass, LoadingState, Panel, SuccessBanner } from '../ui';

/**
 * The task page's Kopi drafts (docs/phase-5/DESIGN.md section 10). An agent run asks for an HPP preview (a product,
 * options, cost changes in percent, a new price) or writes a daily summary whose figures are placeholders. The figures
 * come from the backend for the reader: "Hitung" computes the preview from today's costs, prices and fees, "Isi angka"
 * fills the summary from that day's report. Nothing here prices, costs, orders or sends anything.
 */
export function KopiTaskPanel({
  taskId,
  canCompute,
  canFill,
  ratings,
}: {
  taskId: string;
  canCompute: boolean;
  canFill: boolean;
  ratings: TaskDraftsResource;
}) {
  const drafts = useApiResource<{ items: KopiDraft[] }>('/api/v1/kopi-drafts', { task_id: taskId });

  return (
    <Panel title="Draf agent Kopi" titleId="task-kopi-drafts-heading">
      <div className="space-y-3">
        <p className="text-sm text-slate-400">
          Agent tidak pernah menulis angka: sistem menghitungnya dari data hari ini untuk Anda. Tidak ada harga, stok, atau
          pesanan yang diubah dari sini.
        </p>
        {drafts.error ? (
          <ErrorBanner message={describeKopiError(drafts.error)} />
        ) : !drafts.data ? (
          <LoadingState />
        ) : drafts.data.items.length === 0 ? (
          <EmptyState>Belum ada draf. Jalankan agent untuk task ini.</EmptyState>
        ) : (
          <ul className="space-y-3">
            {drafts.data.items.map((draft) => (
              <li key={draft.id} className="rounded-lg border border-white/10 p-3">
                {draft.kind === 'HPP_PREVIEW' ? (
                  <PreviewDraft draft={draft} canCompute={canCompute} />
                ) : (
                  <SummaryDraft draft={draft} canFill={canFill} />
                )}
                <DraftRatingFor drafts={ratings} draftId={draft.id} />
              </li>
            ))}
          </ul>
        )}
        {drafts.error ? null : (
          <button
            type="button"
            className={buttonClass.ghost}
            onClick={() => {
              drafts.reload();
              ratings.reload();
            }}
          >
            Muat ulang draf
          </button>
        )}
      </div>
    </Panel>
  );
}

function DraftHeading({ label, draft, day }: { label: string; draft: KopiDraft; day?: boolean }) {
  return (
    <div className="mb-2 flex flex-wrap items-center gap-2">
      <Chip tone="info">{label}</Chip>
      {day ? <span className="text-xs text-slate-300">{`Hari usaha ${draft.business_date}`}</span> : null}
      <span className="text-xs text-slate-400">{formatDateTime(draft.created_at)}</span>
    </div>
  );
}

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];
}

function changes(value: unknown): { item_code: string; percent: number }[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.flatMap((item: unknown) => {
    if (typeof item !== 'object' || item === null) {
      return [];
    }
    const { item_code: code, percent } = item as Record<string, unknown>;
    return typeof code === 'string' && typeof percent === 'number' ? [{ item_code: code, percent }] : [];
  });
}

function signed(percent: number): string {
  return percent > 0 ? `+${percent}%` : `${percent}%`;
}

/** The request as the agent wrote it (codes only), then the preview the backend computes for the reader. */
function PreviewDraft({ draft, canCompute }: { draft: KopiDraft; canCompute: boolean }) {
  const content = draft.content;
  const product = typeof content.product_code === 'string' ? content.product_code : '';
  const options = strings(content.option_codes);
  const asked = changes(content.cost_changes);
  const newPrice = typeof content.new_price === 'number' ? String(content.new_price) : null;
  const [preview, setPreview] = useState<KopiPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function compute() {
    setBusy(true);
    setError(null);
    try {
      const filled = await api.post<KopiFilledDraft>(`/api/v1/kopi-drafts/${draft.id}/fill`, {});
      setPreview(filled.preview);
    } catch (caught) {
      setPreview(null);
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3 text-sm">
      <DraftHeading label="Pratinjau HPP" draft={draft} />
      <dl className="grid gap-2 sm:grid-cols-2">
        <div>
          <dt className={labelClass}>Produk</dt>
          <dd className="font-mono text-slate-100">{visibleText(product)}</dd>
        </div>
        <div>
          <dt className={labelClass}>Pilihan</dt>
          <dd>
            {options.length === 0 ? (
              <span className="text-slate-400">Bawaan resep</span>
            ) : (
              <ul className="flex flex-wrap gap-1 font-mono text-slate-100">
                {options.map((code) => (
                  <li key={code}>{visibleText(code)}</li>
                ))}
              </ul>
            )}
          </dd>
        </div>
        <div>
          <dt className={labelClass}>Perubahan biaya</dt>
          <dd>
            {asked.length === 0 ? (
              <span className="text-slate-400">Tidak ada</span>
            ) : (
              <ul className="font-mono text-slate-100">
                {asked.map((change) => (
                  <li key={change.item_code}>{`${visibleText(change.item_code)} ${signed(change.percent)}`}</li>
                ))}
              </ul>
            )}
          </dd>
        </div>
        <div>
          <dt className={labelClass}>Harga baru</dt>
          <dd className="text-slate-100">{newPrice === null ? <span className="text-slate-400">Harga hari ini</span> : formatValue(newPrice)}</dd>
        </div>
      </dl>
      {canCompute ? (
        <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => void compute()}>
          {busy ? 'Menghitung…' : 'Hitung'}
        </button>
      ) : null}
      {error ? <ErrorBanner message={describeKopiError(error)} /> : null}
      {preview ? <PreviewResult preview={preview} /> : null}
    </div>
  );
}

function PreviewResult({ preview }: { preview: KopiPreview }) {
  // Without a new price the what-if margin uses today's price, so a "new price" column would only show dashes.
  const repriced = preview.new_price !== null;
  return (
    <div className="space-y-3 rounded-md border border-emerald-400/20 bg-slate-950/60 p-3">
      <dl className="grid gap-2 sm:grid-cols-2">
        <div>
          <dt className={labelClass}>Produk</dt>
          <dd className="text-slate-100">{visibleText(preview.product.name)}</dd>
        </div>
        <div>
          <dt className={labelClass}>Pilihan dihitung</dt>
          <dd className="text-slate-100">
            {preview.options.length === 0 ? '—' : preview.options.map((option) => visibleText(option.name)).join(', ')}
          </dd>
        </div>
        {preview.cost_changes.length > 0 ? (
          <div>
            <dt className={labelClass}>Perubahan biaya</dt>
            <dd>
              <ul className="text-slate-100">
                {preview.cost_changes.map((change) => (
                  <li key={change.item_code}>{`${visibleText(change.item_name)} ${signed(change.percent)}`}</li>
                ))}
              </ul>
            </dd>
          </div>
        ) : null}
        <div>
          <dt className={labelClass}>HPP hari ini</dt>
          <dd className="text-slate-100">{formatValue(preview.current_hpp)}</dd>
        </div>
        <div>
          <dt className={labelClass}>HPP pratinjau</dt>
          <dd className="text-slate-100">{formatValue(preview.what_if_hpp)}</dd>
        </div>
      </dl>
      <div className="overflow-x-auto">
        <table className="min-w-full text-left text-sm">
          <thead className="text-xs text-slate-400">
            <tr>
              <th scope="col" className="py-1 pr-3">Kanal</th>
              <th scope="col" className="py-1 pr-3">Potongan</th>
              <th scope="col" className="py-1 pr-3">Harga hari ini</th>
              {repriced ? (
                <th scope="col" className="py-1 pr-3">
                  Harga baru
                </th>
              ) : null}
              <th scope="col" className="py-1 pr-3">Margin hari ini</th>
              <th scope="col" className="py-1 pr-3">Margin pratinjau</th>
            </tr>
          </thead>
          <tbody className="text-slate-100">
            {preview.channels.map((channel) => (
              <tr key={channel.code} className="border-t border-white/5">
                <td className="py-1 pr-3">{visibleText(channel.name)}</td>
                <td className="py-1 pr-3">{formatPercent(channel.fee_percent)}</td>
                <td className="py-1 pr-3">{formatValue(channel.price_now)}</td>
                {repriced ? <td className="py-1 pr-3">{formatValue(channel.price_new)}</td> : null}
                <td className="py-1 pr-3">{formatValue(channel.margin_now)}</td>
                <td className="py-1 pr-3">{formatValue(channel.margin_new)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-slate-400">
        {`Dihitung ${formatDateTime(preview.computed_at)} dari biaya rata-rata, harga, dan potongan kanal saat ini, per satu unit. Promo dan diskon tidak dihitung. Tidak ada yang disimpan atau diubah.`}
      </p>
    </div>
  );
}

const HIDDEN_TEXT = 'Teks ini berisi karakter tersembunyi dan tidak dapat diisi atau disalin.';

/** A daily summary: the text as written, then the text the backend fills from that day's report, and a copy button. */
function SummaryDraft({ draft, canFill }: { draft: KopiDraft; canFill: boolean }) {
  const raw = typeof draft.content.text === 'string' ? draft.content.text : '';
  const [filled, setFilled] = useState<FilledDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [copied, setCopied] = useState<'yes' | 'failed' | null>(null);

  async function fill() {
    setBusy(true);
    setError(null);
    setCopied(null);
    try {
      const result = await api.post<KopiFilledDraft>(`/api/v1/kopi-drafts/${draft.id}/fill`, {});
      setFilled(result.summary);
    } catch (caught) {
      setFilled(null);
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function copy(value: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopied('yes');
    } catch {
      setCopied('failed');
    }
  }

  const rawHidden = hasHiddenCharacters(raw);
  const filledHidden = filled ? hasHiddenCharacters(filled.text) : false;

  return (
    <div className="space-y-2 text-sm">
      <DraftHeading label="Ringkasan harian" draft={draft} day />
      <p className="whitespace-pre-wrap rounded-md bg-slate-950/60 p-2 text-slate-200">{visibleText(raw)}</p>
      {rawHidden ? (
        <ErrorBanner message={HIDDEN_TEXT} />
      ) : canFill ? (
        <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => void fill()}>
          {busy ? 'Mengisi…' : 'Isi angka'}
        </button>
      ) : null}
      {error ? <ErrorBanner message={describeKopiError(error)} /> : null}
      {filled ? (
        <div className="space-y-2">
          <p className="whitespace-pre-wrap rounded-md border border-emerald-400/20 bg-slate-950/60 p-2 text-slate-100">
            {visibleText(filled.text)}
          </p>
          {filled.unfilled.length > 0 ? (
            <p className="text-xs text-amber-200">
              {`Belum terisi: ${filled.unfilled.map((name) => `{{${name}}}`).join(', ')}. Datanya belum ada atau laporan hari itu terpotong; lengkapi sendiri sebelum dibagikan.`}
            </p>
          ) : null}
          {filledHidden ? (
            <ErrorBanner message={HIDDEN_TEXT} />
          ) : (
            <button type="button" className={buttonClass.primary} onClick={() => void copy(filled.text)}>
              Salin
            </button>
          )}
          {copied === 'yes' ? <SuccessBanner message="Teks disalin. Periksa dulu sebelum dibagikan." /> : null}
          {copied === 'failed' ? (
            <ErrorBanner message="Teks tidak dapat disalin otomatis. Pilih teksnya lalu salin secara manual." />
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
