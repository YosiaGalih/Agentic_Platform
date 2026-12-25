'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import { useEffect, useId, useRef, useState } from 'react';

import { api, ApiError } from '@/lib/api';
import { parseRupiahInput } from '@/lib/clientFormat';
import { useApiResource } from '@/lib/hooks';
import { addLine, cartFromOrder, changeQuantity, linesOnMenu, toOrderInput, type Cart as CartLines, type CartDiscount } from '@/lib/kopiCart';
import { DISCOUNT_KIND_LABELS, describeKopiError, labelOf, ORDER_STATUS_LABELS, orderLineLabel, stockWarningText } from '@/lib/kopiFormat';
import { PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import type { KopiChannel, KopiDiscountKind, KopiMenu, KopiMenuProduct, KopiOrder } from '@/lib/types';

import { buttonClass, ErrorBanner, Forbidden, inputClass, labelClass, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { CancelOrderDialog } from './CancelOrderDialog';
import { Cart } from './Cart';
import { CustomerPicker, type PickedCustomer } from './CustomerPicker';
import { localFieldError, kopiFieldText, TextField, useIntentKey } from './fields';
import { KopiUnitSelect, useKopiUnit } from './KopiUnit';
import { OptionPanel } from './OptionPanel';
import { OrderTotals } from './OrderTotals';
import { PaymentBar } from './PaymentBar';
import { ProductGrid } from './ProductGrid';

const DRAFT_STATUSES = new Set(['DRAFT', 'MENUNGGU_DISKON']);
const NO_DISCOUNT: CartDiscount = { kind: 'NONE', value: '0' };
const DISCOUNT_KINDS: KopiDiscountKind[] = ['NONE', 'PERSEN', 'RUPIAH'];

interface Content {
  cart: CartLines;
  discount: CartDiscount;
  customerId: string | null;
  note: string | null;
}

/** Refusals that mean the menu on screen is older than the API's prices, options or products: read it again. */
const STALE_MENU_CODES = new Set(['ORDER_TOTAL_CHANGED', 'OPTION_SELECTION_INVALID', 'PRODUCT_NOT_SELLABLE', 'OPTION_PRICE_MISSING']);

function menuIsStale(caught: unknown): boolean {
  return caught instanceof ApiError && STALE_MENU_CODES.has(caught.code);
}

function pricingErrorText(code: string): string {
  return describeKopiError(new ApiError(409, code, '', null, []));
}

/** The discount as the API takes it, or a field error: a whole percentage of 1-100, or whole rupiah. */
function readDiscount(kind: KopiDiscountKind, text: string): CartDiscount | ApiError {
  if (kind === 'NONE') {
    return NO_DISCOUNT;
  }
  if (kind === 'PERSEN') {
    const value = text.trim().replace(/%$/, '');
    return /^(100|[1-9][0-9]?)$/.test(value) ? { kind, value } : localFieldError('discount.value', 'out_of_range');
  }
  const digits = parseRupiahInput(text);
  return digits && !/^0+$/.test(digits) ? { kind, value: digits } : localFieldError('discount.value', 'invalid');
}

/**
 * The cashier screen (DESIGN section 12): products of a channel, their options, the cart, the discount, then
 * confirmation and payment, for a tablet and few taps.
 *
 * The cart holds no money. Each change is sent to the API as the draft order, one request at a time with the
 * draft's version, and every amount shown (line totals, total, stock warnings) is the API's answer to the cart as
 * it stands. "Konfirmasi" sends the total on screen under one Idempotency-Key per attempt, so a retry after a lost
 * answer numbers the order once; a changed price is a 409 that reloads the total. The draft's id is kept in the
 * address, so a reloaded tablet carries on with it.
 */
export function Kasir() {
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiOrdersManage);
  const params = useSearchParams();
  const resume = params.get('order');
  if (!unitId) {
    return <Forbidden message="Layar kasir terbuka bagi peran yang menerima pesanan KOPI BUKA TUTUP." />;
  }
  return <KasirScreen key={unitId} unitId={unitId} units={units} onUnit={setUnitId} resumeId={isUuid(resume) ? resume : null} />;
}

function KasirScreen({ unitId, units, onUnit, resumeId }: { unitId: string; units: ReturnType<typeof useKopiUnit>['units']; onUnit: (id: string) => void; resumeId: string | null }) {
  const router = useRouter();
  const channels = useApiResource<{ items: KopiChannel[] }>('/api/v1/kopi/channels', { business_unit_id: unitId });
  const active = (channels.data?.items ?? []).filter((channel) => channel.status === 'ACTIVE');
  const [chosenChannel, setChosenChannel] = useState<string | null>(null);
  const channelId = chosenChannel ?? (active.find((channel) => channel.kind === 'LANGSUNG') ?? active[0])?.id ?? null;
  const channel = active.find((entry) => entry.id === channelId);
  const menu = useApiResource<KopiMenu>(channelId ? '/api/v1/kopi/menu' : null, { business_unit_id: unitId, channel_id: channelId ?? undefined });
  const products = menu.data?.products ?? [];

  const [cart, setCart] = useState<CartLines>([]);
  const [discount, setDiscount] = useState<CartDiscount>(NO_DISCOUNT);
  const [discountKind, setDiscountKind] = useState<KopiDiscountKind>('NONE');
  const [discountText, setDiscountText] = useState('');
  const [discountError, setDiscountError] = useState<unknown>(undefined);
  const [customer, setCustomer] = useState<PickedCustomer | null>(null);
  // The note as typed, and the one every save sends (DESIGN section 5.3: an optional note on the order).
  const [noteText, setNoteText] = useState('');
  const [note, setNote] = useState<string | null>(null);
  const [order, setOrder] = useState<KopiOrder | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [syncError, setSyncError] = useState<unknown>(undefined);
  const [panel, setPanel] = useState<KopiMenuProduct | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(undefined);
  const [cancelling, setCancelling] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [payLater, setPayLater] = useState(false);
  const [payLaterCustomer, setPayLaterCustomer] = useState<PickedCustomer | null>(null);
  const [confirmKey, renewConfirmKey] = useIntentKey();
  const orderRef = useRef<KopiOrder | null>(null);
  const pending = useRef<Content | null>(null);
  const running = useRef(false);
  const ids = { channel: useId(), kind: useId(), value: useId(), unit: useId(), note: useId() };

  function keep(next: KopiOrder) {
    orderRef.current = next;
    setOrder(next);
  }

  // A reloaded screen carries on with the draft (or the confirmed order) named in the address.
  useEffect(() => {
    // The screen names its own new draft in the address too: that one is already in hand.
    if (!resumeId || orderRef.current?.id === resumeId) {
      return;
    }
    const controller = new AbortController();
    api
      .get<KopiOrder>(`/api/v1/kopi/orders/${resumeId}`, undefined, controller.signal)
      .then((found) => {
        if (found.business_unit_id !== unitId || !(DRAFT_STATUSES.has(found.status) || found.status === 'DIKONFIRMASI')) {
          return;
        }
        keep(found);
        setChosenChannel(found.channel_id);
        if (DRAFT_STATUSES.has(found.status)) {
          setCart(cartFromOrder(found.lines));
          setDiscount(found.discount);
          setDiscountKind(found.discount.kind);
          setDiscountText(found.discount.kind === 'NONE' ? '' : found.discount.value);
          setCustomer(found.customer_id ? { id: found.customer_id, name: found.customer_name ?? '', phone: null } : null);
          setNote(found.note);
          setNoteText(found.note ?? '');
        }
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [resumeId, unitId]);

  // A stored draft the API can no longer price for the menu's sake: the menu on screen is older than the API's.
  const pricingError = order?.pricing_error ?? null;
  const reloadMenu = menu.reload;
  useEffect(() => {
    if (pricingError && STALE_MENU_CODES.has(pricingError)) {
      reloadMenu();
    }
  }, [pricingError, reloadMenu]);

  async function flush() {
    if (running.current) {
      return;
    }
    running.current = true;
    try {
      while (pending.current && channelId) {
        const next = pending.current;
        pending.current = null;
        const body = { ...toOrderInput(next.cart, channelId, next.discount), customer_id: next.customerId, note: next.note };
        const current = orderRef.current;
        const saved = current
          ? await api.put<KopiOrder>(`/api/v1/kopi/orders/${current.id}`, { ...body, expected_version: current.version })
          : await api.post<KopiOrder>('/api/v1/kopi/orders', { business_unit_id: unitId, ...body });
        keep(saved);
        if (!current) {
          router.replace(`/kopi/kasir?order=${saved.id}`);
        }
        renewConfirmKey();
      }
      setSyncError(undefined);
    } catch (caught) {
      pending.current = null;
      setSyncError(caught);
      if (menuIsStale(caught)) {
        menu.reload();
      }
    } finally {
      running.current = false;
      setSyncing(false);
    }
  }

  function save(next: Content) {
    setActionError(undefined);
    setNotice(null);
    if (next.cart.length === 0) {
      // The API takes no empty order: the draft keeps its last lines until a product is added or it is cancelled.
      pending.current = null;
      return;
    }
    pending.current = next;
    setSyncing(true);
    void flush();
  }

  function change(nextCart: CartLines) {
    setCart(nextCart);
    save({ cart: nextCart, discount, customerId: customer?.id ?? null, note });
  }

  function pick(product: KopiMenuProduct) {
    if (product.groups.length === 0) {
      change(addLine(cart, product, []));
    } else {
      setPanel(product);
    }
  }

  function applyDiscount() {
    const read = readDiscount(discountKind, discountText);
    if (read instanceof ApiError) {
      setDiscountError(read);
      return;
    }
    setDiscountError(undefined);
    setDiscount(read);
    save({ cart, discount: read, customerId: customer?.id ?? null, note });
  }

  function chooseCustomer(next: PickedCustomer | null) {
    setCustomer(next);
    save({ cart, discount, customerId: next?.id ?? null, note });
  }

  function saveNote() {
    const next = noteText.trim() === '' ? null : noteText;
    setNote(next);
    save({ cart, discount, customerId: customer?.id ?? null, note: next });
  }

  async function reload() {
    const current = orderRef.current;
    if (!current) {
      return;
    }
    try {
      keep(await api.get<KopiOrder>(`/api/v1/kopi/orders/${current.id}`));
      setSyncError(undefined);
    } catch (caught) {
      setSyncError(caught);
    }
  }

  function retrySave() {
    void reload().then(() => save({ cart, discount, customerId: customer?.id ?? null, note }));
  }

  function reset(message: string | null) {
    pending.current = null;
    orderRef.current = null;
    setOrder(null);
    setCart([]);
    setDiscount(NO_DISCOUNT);
    setDiscountKind('NONE');
    setDiscountText('');
    setCustomer(null);
    setNote(null);
    setNoteText('');
    setPayLater(false);
    setPayLaterCustomer(null);
    setSyncError(undefined);
    setActionError(undefined);
    setPanel(null);
    setNotice(message);
    renewConfirmKey();
    // The next customer is served from the menu as it is now (prices, promos and options change during the day).
    menu.reload();
    router.replace('/kopi/kasir');
  }

  // Lines the menu as read now no longer sells (a product or option taken off, or no price any more): the API
  // refuses the whole cart for them, so the cashier is told and takes them out with one tap.
  const menuProducts = menu.data && menu.data.channel_id === channelId ? menu.data.products : null;
  const onMenu = menuProducts ? linesOnMenu(cart, menuProducts) : cart;
  const offMenu = cart.length - onMenu.length;
  const current = !syncing && !syncError ? order : null;
  const decision = current?.discount_decision?.decision ?? null;
  // The API says whether the order as it stands needs the Owner (a price, promo or policy can change after the
  // draft was saved); the status alone does not, so a DRAFT can wait and a MENUNGGU_DISKON can be confirmed.
  const needsApproval = current !== null && DRAFT_STATUSES.has(current.status) && current.needs_discount_approval;
  const waiting = needsApproval && decision !== 'APPROVED';
  const canConfirm =
    current !== null &&
    DRAFT_STATUSES.has(current.status) &&
    cart.length > 0 &&
    current.totals !== null &&
    current.pricing_error === null &&
    offMenu === 0 &&
    !waiting &&
    !busy;

  async function confirm() {
    if (!current?.totals) {
      return;
    }
    setBusy(true);
    setActionError(undefined);
    try {
      keep(await api.post<KopiOrder>(`/api/v1/kopi/orders/${current.id}/confirm`, { expected_total: current.totals.total }, { idempotencyKey: confirmKey }));
      renewConfirmKey();
    } catch (caught) {
      setActionError(caught);
      if (menuIsStale(caught)) {
        menu.reload();
      }
      if (caught instanceof ApiError && (caught.code === 'ORDER_TOTAL_CHANGED' || caught.code === 'DISCOUNT_ABOVE_POLICY')) {
        await reload();
      }
    } finally {
      setBusy(false);
    }
  }

  async function fulfil() {
    const confirmed = orderRef.current;
    if (!confirmed) {
      return;
    }
    setBusy(true);
    setActionError(undefined);
    try {
      const done = await api.post<KopiOrder>(`/api/v1/kopi/orders/${confirmed.id}/fulfil`, { pay_later: payLater, customer_id: payLater ? (payLaterCustomer?.id ?? null) : null });
      reset(`Pesanan ${done.number ?? ''} selesai.`);
    } catch (caught) {
      setActionError(caught);
    } finally {
      setBusy(false);
    }
  }

  if (channels.error || menu.error) {
    return <ErrorBanner message={describeKopiError(channels.error ?? menu.error)} />;
  }
  if (!channels.data) {
    return <LoadingState />;
  }

  const taken = order !== null && !DRAFT_STATUSES.has(order.status);
  const unpaid = order?.money.status === 'BELUM_BAYAR';

  return (
    <div className="space-y-4">
      <PageHeader
        title="Kasir"
        description="Angka di layar adalah pratinjau dari server; total final dihitung server saat konfirmasi."
        actions={
          <div className="flex flex-wrap items-end gap-2">
            <KopiUnitSelect id={ids.unit} units={units} unitId={unitId} onChange={onUnit} />
            <div>
              <label htmlFor={ids.channel} className={labelClass}>
                Kanal
              </label>
              <select id={ids.channel} className={`${inputClass} w-48`} value={channelId ?? ''} disabled={cart.length > 0 || order !== null} onChange={(event) => setChosenChannel(event.target.value)}>
                {active.map((entry) => (
                  <option key={entry.id} value={entry.id}>
                    {visibleText(entry.name)}
                  </option>
                ))}
              </select>
            </div>
          </div>
        }
      />
      {notice ? <SuccessBanner message={notice} /> : null}
      {active.length === 0 ? <ErrorBanner message="Belum ada kanal aktif. Owner menambahkannya di Pengaturan Kopi." /> : null}

      {!taken ? (
        <>
          <Panel>
            {menu.data ? <ProductGrid products={products} onPick={pick} disabled={busy} /> : <LoadingState />}
            {panel ? (
              <div className="mt-4">
                <OptionPanel
                  key={panel.id}
                  product={panel}
                  onClose={() => setPanel(null)}
                  onAdd={(optionIds) => {
                    setPanel(null);
                    change(addLine(cart, panel, optionIds));
                  }}
                />
              </div>
            ) : null}
          </Panel>
          <Panel title="Pesanan">
            <div className="space-y-4">
              <Cart cart={cart} products={products} priced={current?.lines ?? null} onStep={(index, step) => change(changeQuantity(cart, index, step))} disabled={busy} />
              <div className="grid gap-3 sm:grid-cols-[12rem_10rem_auto] sm:items-end">
                <div>
                  <label htmlFor={ids.kind} className={labelClass}>
                    Diskon
                  </label>
                  <select id={ids.kind} className={inputClass} value={discountKind} onChange={(event) => setDiscountKind(event.target.value as KopiDiscountKind)}>
                    {DISCOUNT_KINDS.map((kind) => (
                      <option key={kind} value={kind}>
                        {DISCOUNT_KIND_LABELS[kind]}
                      </option>
                    ))}
                  </select>
                </div>
                {discountKind !== 'NONE' ? (
                  <TextField id={ids.value} label={discountKind === 'PERSEN' ? 'Nilai diskon (%)' : 'Nilai diskon (Rp)'} value={discountText} onChange={setDiscountText} inputMode="numeric" error={kopiFieldText(discountError, 'discount.value')} />
                ) : (
                  <span />
                )}
                <div>
                  <button type="button" className={buttonClass.secondary} disabled={cart.length === 0 || busy} onClick={applyDiscount}>
                    Terapkan diskon
                  </button>
                </div>
              </div>
              <CustomerPicker businessUnitId={unitId} value={customer} onChange={chooseCustomer} />
              <div className="space-y-2">
                <TextField id={ids.note} label="Catatan (opsional)" value={noteText} onChange={setNoteText} multiline rows={2} maxLength={500} error={kopiFieldText(syncError, 'note')} />
                <button type="button" className={buttonClass.secondary} disabled={cart.length === 0 || busy || noteText === (note ?? '')} onClick={saveNote}>
                  Simpan catatan
                </button>
              </div>
              {offMenu > 0 ? (
                <div className="flex flex-wrap items-center gap-3 text-sm text-amber-200">
                  <span>{`Menu berubah: ${offMenu} baris tidak dijual lagi.`}</span>
                  <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => change(onMenu)}>
                    Hapus baris yang tidak dijual
                  </button>
                </div>
              ) : null}
              {syncing ? <p className="text-sm text-slate-400">Menghitung ulang…</p> : null}
              {syncError ? (
                <div className="space-y-2">
                  <ErrorBanner message={describeKopiError(syncError)} />
                  <button type="button" className={buttonClass.secondary} onClick={retrySave}>
                    Coba simpan lagi
                  </button>
                </div>
              ) : null}
              {current?.pricing_error ? <ErrorBanner message={pricingErrorText(current.pricing_error)} /> : null}
              {current?.totals && cart.length > 0 ? <OrderTotals totals={current.totals} /> : null}
              {current && cart.length > 0 && current.stock_warnings.length > 0 ? (
                <ul className="space-y-1 text-sm text-amber-200" data-testid="kopi-stock-warnings">
                  {current.stock_warnings.map((warning) => (
                    <li key={warning.item_id}>
                      <span aria-hidden="true">{'\u26a0 '}</span>
                      {stockWarningText(warning)}
                    </li>
                  ))}
                </ul>
              ) : null}
              {order && cart.length === 0 && DRAFT_STATUSES.has(order.status) ? (
                <p className="text-sm text-slate-400">Draf pesanan masih tersimpan dengan isi terakhirnya. Tambah produk, atau tekan Batal untuk membatalkannya.</p>
              ) : null}
              {needsApproval && current ? (
                decision === 'APPROVED' ? (
                  <p className="text-sm text-emerald-200">Diskon disetujui Owner. Pesanan bisa dikonfirmasi.</p>
                ) : decision === 'REJECTED' ? (
                  <p className="text-sm text-rose-200">{`Diskon ditolak Owner${current.discount_decision?.reason ? `: ${visibleText(current.discount_decision.reason)}` : ''}. Ubah diskon lalu terapkan lagi.`}</p>
                ) : (
                  <div className="flex flex-wrap items-center gap-3 text-sm text-amber-200">
                    <span>Menunggu persetujuan diskon Owner</span>
                    <button type="button" className={buttonClass.secondary} onClick={() => void reload()}>
                      Periksa persetujuan
                    </button>
                  </div>
                )
              ) : null}
              {actionError ? <ErrorBanner message={describeKopiError(actionError)} /> : null}
              <div className="flex flex-wrap justify-between gap-2">
                <span className="flex flex-wrap gap-2">
                  <button type="button" className={buttonClass.secondary} disabled={busy || (cart.length === 0 && order === null)} onClick={() => (orderRef.current ? setCancelling(true) : reset(null))}>
                    Batal
                  </button>
                  {order ? (
                    // A draft waiting for the Owner stays on the server; the cashier serves the next customer.
                    <button type="button" className={buttonClass.ghost} disabled={busy || syncing} onClick={() => reset('Draf disimpan; buka lagi dari daftar Pesanan.')}>
                      Tunda, pesanan baru
                    </button>
                  ) : null}
                </span>
                <button type="button" className={buttonClass.primary} disabled={!canConfirm} onClick={() => void confirm()}>
                  {busy ? 'Mengonfirmasi…' : 'Konfirmasi'}
                </button>
              </div>
            </div>
          </Panel>
        </>
      ) : order ? (
        <Panel title="Pembayaran">
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-3">
              <p className="text-lg font-semibold text-white" data-testid="kopi-order-number">
                {order.number}
              </p>
              <span className="text-sm text-slate-400">{labelOf(ORDER_STATUS_LABELS, order.status)}</span>
            </div>
            <ul className="space-y-1 text-sm text-slate-200">
              {order.lines.map((line) => (
                <li key={line.id ?? line.line_no}>{orderLineLabel(line)}</li>
              ))}
            </ul>
            {order.totals ? <OrderTotals totals={order.totals} /> : null}
            <PaymentBar order={order} channelKind={channel?.kind} onRecorded={keep} />
            {unpaid && channel?.kind === 'LANGSUNG' ? (
              <div className="space-y-2">
                <label className="flex items-center gap-2 text-sm text-slate-100">
                  <input type="checkbox" checked={payLater} onChange={(event) => setPayLater(event.target.checked)} />
                  Bayar nanti (pelanggan tercatat)
                </label>
                {payLater ? <CustomerPicker businessUnitId={unitId} value={payLaterCustomer} onChange={setPayLaterCustomer} label="Pelanggan yang membayar nanti" /> : null}
              </div>
            ) : null}
            {actionError ? <ErrorBanner message={describeKopiError(actionError)} /> : null}
            <div className="flex flex-wrap justify-between gap-2">
              <span className="flex flex-wrap gap-2">
                <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => reset(null)}>
                  Pesanan baru
                </button>
                {order.status === 'DIKONFIRMASI' && order.money.received === '0' ? (
                  <button type="button" className={buttonClass.danger} disabled={busy} onClick={() => setCancelling(true)}>
                    Batalkan pesanan
                  </button>
                ) : null}
              </span>
              <button type="button" className={buttonClass.primary} disabled={busy || (payLater && payLaterCustomer === null)} onClick={() => void fulfil()}>
                Tandai selesai
              </button>
            </div>
          </div>
        </Panel>
      ) : null}

      {cancelling && order ? (
        <CancelOrderDialog
          order={order}
          onClose={() => setCancelling(false)}
          onCancelled={() => {
            setCancelling(false);
            reset('Pesanan dibatalkan.');
          }}
        />
      ) : null}
    </div>
  );
}
