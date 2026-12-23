import { describe, expect, it } from 'vitest';

import { addLine, cartFromOrder, changeQuantity, defaultOptionIds, linesOnMenu, MAX_QUANTITY, toOrderInput, type Cart } from '@/lib/kopiCart';
import type { KopiMenuProduct } from '@/lib/types';

import { BOTTLE_ID, menuFixture, OPTION_IDS, PRODUCT_ID } from './kopiFixtures';

const SUSU = '20000000-0000-4000-8000-000000000001';
const BOTOL = '20000000-0000-4000-8000-000000000002';
const BESAR = '60000000-0000-4000-8000-000000000002';
const REGULER = '60000000-0000-4000-8000-000000000001';
const OAT = '60000000-0000-4000-8000-000000000004';
const SAPI = '60000000-0000-4000-8000-000000000003';
const SHOT = '60000000-0000-4000-8000-000000000005';
const CHANNEL = '40000000-0000-4000-8000-000000000001';

function product(id: string, groups: KopiMenuProduct['groups'] = []): KopiMenuProduct {
  return { id, code: 'P', name: 'Produk', kind: 'RACIK', unit_price: '22000', sellable: true, on_hand: null, groups };
}

const kopiSusu = product(SUSU, [
  { code: 'UKURAN', name: 'Ukuran', rule: 'PILIH_SATU', max_select: 1, options: [
    { id: REGULER, code: 'REGULER', name: 'Reguler', is_default: true, add_on: null },
    { id: BESAR, code: 'BESAR', name: 'Besar', is_default: false, add_on: '5000' },
  ] },
  { code: 'SUSU', name: 'Susu', rule: 'PILIH_SATU', max_select: 1, options: [
    { id: SAPI, code: 'SAPI', name: 'Susu sapi', is_default: true, add_on: null },
    { id: OAT, code: 'OAT', name: 'Susu oat', is_default: false, add_on: '6000' },
  ] },
  { code: 'TAMBAHAN', name: 'Tambahan', rule: 'TAMBAHAN', max_select: 2, options: [
    { id: SHOT, code: 'EXTRA_SHOT', name: 'Extra shot', is_default: true, add_on: '5000' },
  ] },
]);

describe('kopiCart', () => {
  it('picks the default of every single-choice group and nothing from the add-ons', () => {
    expect(defaultOptionIds(kopiSusu)).toEqual([REGULER, SAPI].sort());
    expect(defaultOptionIds(product(BOTOL))).toEqual([]);
  });

  it('adds a product as a line of one and merges identical lines whatever the order of their options', () => {
    let cart: Cart = [];
    cart = addLine(cart, kopiSusu, [OAT, BESAR]);
    cart = addLine(cart, product(BOTOL), []);
    cart = addLine(cart, kopiSusu, [BESAR, OAT]);
    expect(cart).toEqual([
      { productId: SUSU, optionIds: [BESAR, OAT].sort(), quantity: 2 },
      { productId: BOTOL, optionIds: [], quantity: 1 },
    ]);
    // Other options make another line.
    expect(addLine(cart, kopiSusu, [REGULER, SAPI])).toHaveLength(3);
  });

  it('keeps quantities between 1 and 999 and removes a line taken below 1', () => {
    let cart: Cart = [{ productId: SUSU, optionIds: [], quantity: 1 }, { productId: BOTOL, optionIds: [], quantity: 1 }];
    cart = changeQuantity(cart, 0, 1);
    expect(cart[0]!.quantity).toBe(2);
    cart = changeQuantity(cart, 1, -1);
    expect(cart).toEqual([{ productId: SUSU, optionIds: [], quantity: 2 }]);
    const full: Cart = [{ productId: SUSU, optionIds: [], quantity: MAX_QUANTITY }];
    expect(changeQuantity(full, 0, 1)).toEqual(full);
    expect(addLine(full, product(SUSU), [])).toEqual(full);
    expect(changeQuantity(full, 5, 1)).toEqual(full);
  });

  it('holds no money: the order body names products, options and quantities only', () => {
    const cart = addLine(addLine([], kopiSusu, [BESAR, OAT]), kopiSusu, [OAT, BESAR]);
    const body = toOrderInput(cart, CHANNEL, { kind: 'PERSEN', value: '10' });
    expect(body).toEqual({
      channel_id: CHANNEL,
      lines: [{ product_id: SUSU, quantity: 2, option_ids: [BESAR, OAT].sort() }],
      discount: { kind: 'PERSEN', value: '10' },
    });
    expect(JSON.stringify(cart)).not.toMatch(/price|total|amount|add_on/);
  });

  it('rebuilds the cart from a draft order so a reloaded screen carries on', () => {
    const cart = cartFromOrder([
      { product_id: SUSU, quantity: 2, options: [{ option_id: OAT }, { option_id: BESAR }] },
      { product_id: BOTOL, quantity: 1, options: [] },
    ]);
    expect(cart).toEqual([
      { productId: SUSU, optionIds: [BESAR, OAT].sort(), quantity: 2 },
      { productId: BOTOL, optionIds: [], quantity: 1 },
    ]);
  });
});

describe('linesOnMenu (M2 review I2)', () => {
  const menu = menuFixture().products;
  const susu = menu.find((product) => product.id === PRODUCT_ID)!;
  const cart: Cart = [
    { productId: PRODUCT_ID, optionIds: [OPTION_IDS.besar, OPTION_IDS.oat].sort(), quantity: 1 },
    { productId: BOTTLE_ID, optionIds: [], quantity: 2 },
  ];

  it('keeps every line the menu still sells as chosen', () => {
    expect(linesOnMenu(cart, menu)).toEqual(cart);
  });

  it('takes out a line whose option the menu no longer offers', () => {
    const withoutOat = { ...susu, groups: susu.groups.map((group) => ({ ...group, options: group.options.filter((option) => option.id !== OPTION_IDS.oat) })) };
    expect(linesOnMenu(cart, menu.map((product) => (product.id === PRODUCT_ID ? withoutOat : product)))).toEqual([cart[1]]);
  });

  it('takes out a line whose product left the menu or has no price any more', () => {
    expect(linesOnMenu(cart, menu.filter((product) => product.id !== BOTTLE_ID))).toEqual([cart[0]]);
    expect(linesOnMenu(cart, menu.map((product) => (product.id === PRODUCT_ID ? { ...product, sellable: false } : product)))).toEqual([cart[1]]);
  });
});
