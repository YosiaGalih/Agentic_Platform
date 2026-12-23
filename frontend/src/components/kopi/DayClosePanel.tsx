'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useId, useState } from 'react';

import { parseRupiahInput, rupiahPreview } from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { describeKopiError, differenceText, formatValue } from '@/lib/kopiFormat';
import { PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import type { KopiAmounts, KopiDayClose, KopiDayClosePreview } from '@/lib/types';

import { buttonClass, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { useBusinessDay } from './businessDate';
import { DayCloseDialog, METHODS } from './DayCloseDialog';
import { TextField } from './fields';
import { KopiUnitSelect, useKopiUnit } from './KopiUnit';

const DATE = /^\d{4}-\d{2}-\d{2}$/;
const NOTE_PREFIX = 'kbt.kopi.dayclose.note';
const NOTE_REQUIRED_TEXT = 'Ada selisih: tulis catatan penjelasannya sebelum menutup hari.';
const RECORDER_TEXT =
  'Anda juga mencatat pembayaran, refund atau kas laci hari ini: penutupan tercatat sebagai "ditutup oleh pencatat". Bila bisa, minta orang lain yang menghitung dan menutup.';

type Method = (typeof METHODS)[number]['key'];
type Counted = Record<Method, string>;

function noteKey(unitId: string, day: string) {
  return `${NOTE_PREFIX}.${unitId}.${day}`;
}

function storedNote(unitId: string, day: string): string {
  try {
    return window.sessionStorage.getItem(noteKey(unitId, day)) ?? '';
  } catch {
    return '';
  }
}

/** The note waits in this tab only, so it survives the MFA step-up; the amounts ride in the address. */
function storeNote(unitId: string, day: string, note: string) {
  try {
    if (note.trim()) {
      window.sessionStorage.setItem(noteKey(unitId, day), note);
    } else {
      window.sessionStorage.removeItem(noteKey(unitId, day));
    }
  } catch {
    // Storage refused (private mode): the note is typed again after a step-up.
  }
}

function rememberAddress(day: string, counted: KopiAmounts | null, dialog: boolean) {
  const params = new URLSearchParams();
  params.set('date', day);
  if (counted) {
    params.set('cash', counted.cash);
    params.set('qris', counted.qris);
    params.set('transfer', counted.transfer);
  }
  if (dialog) {
    params.set('close', '1');
  }
  window.history.replaceState(null, '', `/kopi/day-close?${params.toString()}`);
}

function Amount({ value }: { value: string | null | undefined }) {
  return <span>{value === null || value === undefined ? '—' : formatValue(value)}</span>;
}

function CloseFacts({ close }: { close: KopiDayClose }) {
  return (
    <div className="space-y-2 text-sm">
      <SuccessBanner message={`Hari usaha ${close.business_date} sudah ditutup.`} />
      <p className="text-slate-400">{`Ditutup ${formatDateTime(close.closed_at)}.`}</p>
      {close.note ? <p className="whitespace-pre-line text-slate-200">{visibleText(close.note)}</p> : null}
      {close.closed_by_recorder ? (
        <p className="text-amber-200" data-testid="kopi-close-recorder">
          Penutupan ini ditutup oleh pencatat: orang yang menutup juga mencatat pembayaran, refund atau kas laci hari itu.
        </p>
      ) : null}
    </div>
  );
}

/**
 * Tutup hari (DESIGN section 5.7): what cash, QRIS and transfer should hold on a business date, with the parts
 * of the cash; the counted amounts go to the API's preview, which returns the differences (the browser never
 * subtracts). The close waits for the open and unpaid orders of the date and for a note on any difference; the
 * API checks all of it again, with step-up.
 */
export function DayClosePanel() {
  const params = useSearchParams();
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiDaycloseManage);
  const selectId = useId();
  const { date: today, cutoffHour } = useBusinessDay(unitId);
  const addressDate = params.get('date');
  const [chosenDate, setChosenDate] = useState<string | null>(addressDate && DATE.test(addressDate) ? addressDate : null);
  const day = chosenDate ?? today;
  const [counted, setCounted] = useState<Counted>({
    cash: params.get('cash') ?? '',
    qris: params.get('qris') ?? '',
    transfer: params.get('transfer') ?? '',
  });
  const [note, setNote] = useState('');
  const [noteFor, setNoteFor] = useState<string | null>(null);
  const [dialog, setDialog] = useState(params.get('close') === '1');
  const ids = { cash: useId(), qris: useId(), transfer: useId(), note: useId() };

  const parsed = {
    cash: parseRupiahInput(counted.cash),
    qris: parseRupiahInput(counted.qris),
    transfer: parseRupiahInput(counted.transfer),
  };
  const preview = useApiResource<KopiDayClosePreview>(
    unitId && day ? `/api/v1/kopi/day-closes/${day}/preview` : null,
    {
      business_unit_id: unitId ?? undefined,
      counted_cash: parsed.cash || undefined,
      counted_qris: parsed.qris || undefined,
      counted_transfer: parsed.transfer || undefined,
    },
    { keepPreviousData: true },
  );

  // The note of this unit and date, as kept in this tab (read again when either changes).
  const noteScope = unitId && day ? `${unitId}.${day}` : null;
  if (unitId && day && noteFor !== noteScope) {
    setNoteFor(noteScope);
    setNote(storedNote(unitId, day));
  }

  if (!unitId) {
    return <Forbidden message="Tutup hari dikerjakan Finance atau Owner KOPI BUKA TUTUP." />;
  }

  const view = preview.data && preview.data.business_date === day ? preview.data : undefined;
  const complete: KopiAmounts | null = parsed.cash && parsed.qris && parsed.transfer ? { cash: parsed.cash, qris: parsed.qris, transfer: parsed.transfer } : null;
  const answered = Boolean(
    complete && view?.counted && view.counted.cash === complete.cash && view.counted.qris === complete.qris && view.counted.transfer === complete.transfer,
  );
  const waiting = view ? view.open_orders.length > 0 || view.unpaid_direct_orders.length > 0 : true;
  const noteMissing = Boolean(view?.note_required && note.trim() === '');
  const canClose = Boolean(view && !view.closed && complete && answered && !waiting && !noteMissing);
  const closed = view?.closed ? view.close : null;

  function pickDate(next: string) {
    setChosenDate(next);
    setCounted({ cash: '', qris: '', transfer: '' });
    setDialog(false);
    rememberAddress(next, null, false);
  }

  function changeNote(next: string) {
    setNote(next);
    if (unitId && day) {
      storeNote(unitId, day, next);
    }
  }

  return (
    <div className="space-y-6" key={unitId}>
      <PageHeader
        title="Tutup hari"
        description="Hitung tunai di laci dan cocokkan QRIS dan transfer dengan mutasi. Selisih dihitung server; hari yang sudah ditutup tidak bisa dibuka lagi."
        actions={<KopiUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />}
      />
      {preview.error ? <ErrorBanner message={describeKopiError(preview.error)} /> : null}
      {!view && !preview.error ? <LoadingState /> : null}
      {view ? (
        <Panel title={`Tutup hari ${view.business_date}`} titleId={`${selectId}-title`}>
          {view.unclosed_earlier_dates.length > 0 ? (
            <div className="mb-4 flex flex-wrap items-center gap-2 text-sm text-amber-200">
              <span>Hari usaha sebelumnya yang belum ditutup:</span>
              {view.unclosed_earlier_dates.map((earlier) => (
                <button key={earlier} type="button" className={buttonClass.secondary} onClick={() => pickDate(earlier)}>
                  {earlier}
                </button>
              ))}
            </div>
          ) : null}
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th className="py-1">Metode</th>
                <th className="py-1">Harapan</th>
                <th className="py-1">Dihitung</th>
                <th className="py-1">Selisih</th>
              </tr>
            </thead>
            <tbody>
              {METHODS.map((method) => (
                <tr key={method.key} className="border-t border-white/5" data-testid={`kopi-close-row-${method.key}`}>
                  <td className="py-2 text-slate-300">{method.label}</td>
                  <td className="py-2 text-white">
                    <Amount value={(closed ?? view).expected[method.key]} />
                  </td>
                  <td className="py-2 text-white">
                    <Amount value={closed ? closed.counted[method.key] : view.counted?.[method.key]} />
                  </td>
                  <td className="py-2 text-white">{differenceText(closed ? closed.difference[method.key] : (view.differences?.[method.key] ?? null))}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <ul className="mt-3 grid gap-1 text-xs text-slate-400 sm:grid-cols-3" data-testid="kopi-close-parts">
            <li>{`Modal awal: ${formatValue(view.parts.modal_awal)}`}</li>
            <li>{`Tunai diterima: ${formatValue(view.parts.cash_payments)}`}</li>
            <li>{`Refund tunai: ${formatValue(view.parts.cash_refunds)}`}</li>
            <li>{`Kas keluar: ${formatValue(view.parts.cash_out)}`}</li>
            <li>{`Setoran Owner: ${formatValue(view.parts.owner_in)}`}</li>
            <li>{`Pengambilan Owner: ${formatValue(view.parts.owner_out)}`}</li>
            <li>{`QRIS diterima: ${formatValue(view.parts.qris_payments)}`}</li>
            <li>{`Refund QRIS: ${formatValue(view.parts.qris_refunds)}`}</li>
            <li>{`Transfer diterima: ${formatValue(view.parts.transfer_payments)}`}</li>
            <li>{`Refund transfer: ${formatValue(view.parts.transfer_refunds)}`}</li>
          </ul>
          <div className="mt-4">
            {closed ? (
              <CloseFacts close={closed} />
            ) : (
              <form
                className="space-y-3"
                onSubmit={(event) => {
                  event.preventDefault();
                  if (canClose && day) {
                    rememberAddress(day, complete, true);
                    setDialog(true);
                  }
                }}
              >
                <div className="grid gap-3 sm:grid-cols-3">
                  <TextField id={ids.cash} label="Tunai dihitung (Rp)" value={counted.cash} onChange={(value) => setCounted({ ...counted, cash: value })} inputMode="numeric" hint={rupiahPreview(counted.cash)} />
                  <TextField id={ids.qris} label="QRIS menurut mutasi (Rp)" value={counted.qris} onChange={(value) => setCounted({ ...counted, qris: value })} inputMode="numeric" hint={rupiahPreview(counted.qris)} />
                  <TextField id={ids.transfer} label="Transfer menurut mutasi (Rp)" value={counted.transfer} onChange={(value) => setCounted({ ...counted, transfer: value })} inputMode="numeric" hint={rupiahPreview(counted.transfer)} />
                </div>
                <TextField id={ids.note} label="Catatan selisih" value={note} onChange={changeNote} multiline maxLength={500} />
                {view.open_orders.length > 0 ? (
                  <div className="text-sm text-amber-200" data-testid="kopi-close-open">
                    <p>Selesaikan atau batalkan pesanan dikonfirmasi hari ini dulu:</p>
                    <ul className="ml-4 list-disc">
                      {view.open_orders.map((order) => (
                        <li key={order.id}>
                          <Link href={`/kopi/orders/${order.id}`} className="text-violet-300 hover:text-violet-200">
                            {order.number ?? order.id}
                          </Link>
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
                {view.unpaid_direct_orders.length > 0 ? (
                  <div className="text-sm text-amber-200" data-testid="kopi-close-unpaid">
                    <p>Pesanan langsung yang selesai tetapi belum lunas: terima pembayarannya atau tandai bayar nanti.</p>
                    <ul className="ml-4 list-disc">
                      {view.unpaid_direct_orders.map((order) => (
                        <li key={order.id}>
                          <Link href={`/kopi/orders/${order.id}`} className="text-violet-300 hover:text-violet-200">
                            {order.number ?? order.id}
                          </Link>
                          {` · sisa ${formatValue(order.remaining)}`}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
                {view.closer_recorded ? (
                  <p className="text-sm text-amber-200" data-testid="kopi-close-recorder">
                    {RECORDER_TEXT}
                  </p>
                ) : null}
                {noteMissing && answered ? <p className="text-sm text-amber-200">{NOTE_REQUIRED_TEXT}</p> : null}
                <div className="flex justify-end">
                  <button type="submit" className={buttonClass.primary} disabled={!canClose}>
                    Tutup hari…
                  </button>
                </div>
              </form>
            )}
          </div>
        </Panel>
      ) : null}
      {dialog && view && !view.closed && complete && day ? (
        <DayCloseDialog
          businessUnitId={unitId}
          businessDate={day}
          isCurrentDay={day === today}
          cutoffHour={cutoffHour}
          counted={complete}
          differences={view.differences}
          note={note}
          onCancel={() => {
            setDialog(false);
            rememberAddress(day, complete, false);
          }}
          onClosed={() => {
            setDialog(false);
            storeNote(unitId, day, '');
            rememberAddress(day, null, false);
            preview.reload();
          }}
        />
      ) : null}
    </div>
  );
}
