import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { RedeemView } from '@/components/delivery/RedeemView';
import { setOpenerForTesting } from '@/lib/media';
import { isLinkSecret, RedeemError, redeemFailureMessage } from '@/lib/redeem';
import type { Redeemed } from '@/lib/types';

import { jsonResponse, stubApi } from './fixtures';
import { schemaErrors } from './openapiSchema';

const LINK_ID = 'd1d1d1d1-d1d1-4d1d-8d1d-d1d1d1d1d1d1';
/** 43 characters of URL-safe base64, as the API makes a link secret. */
const SECRET = 'A'.repeat(21) + '-_' + 'b'.repeat(20);
const REDEEM_PATH = `/api/v1/deliveries/${LINK_ID}/redeem`;
const T0 = Date.parse('2026-01-01T00:00:00Z');
const UNAVAILABLE =
  'Link ini tidak dapat dipakai. Mungkin sudah kedaluwarsa, dicabut, kuota unduhannya habis, atau alamatnya tidak lengkap. Minta link baru kepada pengirim.';

function redeemed(path = 'delivery-1.mp4'): Redeemed {
  return {
    url: `http://localhost:3000/kbt-media/${path}?X-Amz-Expires=300&X-Amz-Signature=abc`,
    filename: 'video-profil-kebun-kopi-v2.mp4',
    expires_at: '2026-01-01T00:05:00Z',
    expires_in_seconds: 300,
  };
}

function openAt(address: string) {
  window.history.replaceState(null, '', address);
}

function renderView(linkId = LINK_ID) {
  render(<RedeemView linkId={linkId} />);
}

afterEach(() => {
  setOpenerForTesting(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, '', '/');
});

describe('Public delivery page', () => {
  it('takes the secret out of the address at once and redeems nothing until asked', () => {
    const { fetchMock } = stubApi({});
    openAt(`/d/${LINK_ID}#${SECRET}`);
    renderView();

    expect(window.location.hash).toBe('');
    expect(window.location.pathname).toBe(`/d/${LINK_ID}`);
    expect(screen.getByRole('button', { name: 'Unduh video' })).toBeEnabled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends the secret in the body without cookies, then saves the file from the signed URL', async () => {
    const user = userEvent.setup();
    const opened: string[] = [];
    setOpenerForTesting((url) => opened.push(url));
    expect(schemaErrors('RedeemOut', redeemed())).toEqual([]);
    const { calls } = stubApi({ [`POST ${REDEEM_PATH}`]: () => jsonResponse(redeemed()) });
    openAt(`/d/${LINK_ID}#${SECRET}`);
    renderView();

    await user.click(screen.getByRole('button', { name: 'Unduh video' }));

    expect(await screen.findByTestId('redeem-done')).toHaveTextContent('Unduhan dimulai: video-profil-kebun-kopi-v2.mp4');
    expect(opened).toEqual([redeemed().url]);
    expect(calls).toHaveLength(1);
    const [call] = calls;
    expect(call?.method).toBe('POST');
    expect(call?.url.pathname).toBe(REDEEM_PATH);
    expect(call?.url.href).not.toContain(SECRET);
    expect(call?.init?.credentials).toBe('omit');
    expect(call?.init?.cache).toBe('no-store');
    const body = JSON.parse(String(call?.init?.body)) as unknown;
    expect(body).toEqual({ secret: SECRET });
    expect(schemaErrors('RedeemIn', body)).toEqual([]);
  });

  it('keeps focus on the button while it redeems, then moves it to the result', async () => {
    const user = userEvent.setup();
    setOpenerForTesting(() => undefined);
    let answer: (response: Response) => void = () => undefined;
    const { calls } = stubApi({ [`POST ${REDEEM_PATH}`]: () => new Promise<Response>((resolve) => (answer = resolve)) });
    openAt(`/d/${LINK_ID}#${SECRET}`);
    renderView();

    const button = screen.getByRole('button', { name: 'Unduh video' });
    await user.click(button);
    expect(screen.getByRole('button', { name: 'Menyiapkan unduhan…' })).toHaveFocus();
    expect(button).toHaveAttribute('aria-disabled', 'true');
    await user.click(button); // a second click while busy sends nothing more
    expect(calls).toHaveLength(1);
    answer(jsonResponse(redeemed()));

    await waitFor(() => expect(screen.getByTestId('redeem-done')).toHaveFocus());
  });

  it('downloads again from the same signed URL while it lives, and redeems again after', async () => {
    const user = userEvent.setup();
    const opened: string[] = [];
    setOpenerForTesting((url) => opened.push(url));
    const now = vi.spyOn(Date, 'now').mockReturnValue(T0);
    let count = 0;
    const { calls } = stubApi({
      [`POST ${REDEEM_PATH}`]: () => {
        count += 1;
        return jsonResponse(redeemed(`delivery-${count}.mp4`));
      },
    });
    openAt(`/d/${LINK_ID}#${SECRET}`);
    renderView();

    await user.click(screen.getByRole('button', { name: 'Unduh video' }));
    await screen.findByTestId('redeem-done');
    now.mockReturnValue(T0 + 60_000);
    await user.click(screen.getByRole('button', { name: 'Unduh lagi' }));
    expect(calls).toHaveLength(1);

    // Within 15 seconds of the URL's end of life, a new one is redeemed (one more download).
    now.mockReturnValue(T0 + 290_000);
    await user.click(screen.getByRole('button', { name: 'Unduh lagi' }));
    await waitFor(() => expect(calls).toHaveLength(2));
    await waitFor(() => expect(screen.getByTestId('redeem-done')).toHaveFocus());
    expect(opened).toEqual([redeemed('delivery-1.mp4').url, redeemed('delivery-1.mp4').url, redeemed('delivery-2.mp4').url]);
  });

  it('gives focus to the main button when downloading again has to redeem again, and keeps it there when that fails', async () => {
    const user = userEvent.setup();
    setOpenerForTesting(() => undefined);
    const now = vi.spyOn(Date, 'now').mockReturnValue(T0);
    let count = 0;
    stubApi({
      [`POST ${REDEEM_PATH}`]: () => {
        count += 1;
        return count === 1
          ? jsonResponse(redeemed())
          : jsonResponse({ code: 'DELIVERY_UNAVAILABLE', message: 'x', request_id: 'r' }, { status: 404 });
      },
    });
    openAt(`/d/${LINK_ID}#${SECRET}`);
    renderView();

    await user.click(screen.getByRole('button', { name: 'Unduh video' }));
    await screen.findByTestId('redeem-done');
    now.mockReturnValue(T0 + 290_000);
    await user.click(screen.getByRole('button', { name: 'Unduh lagi' }));

    expect(await screen.findByTestId('redeem-error')).toHaveTextContent(UNAVAILABLE);
    expect(screen.getByRole('button', { name: 'Unduh video' })).toHaveFocus();
  });

  it.each([
    ['a link the API refuses', 404, {}, UNAVAILABLE],
    ['a body the API rejects', 422, {}, UNAVAILABLE],
    ['too many attempts', 429, { 'Retry-After': '30' }, 'Terlalu banyak percobaan. Coba lagi dalam 30 detik.'],
    ['too many attempts for minutes', 429, { 'Retry-After': '600' }, 'Terlalu banyak percobaan. Coba lagi dalam 10 menit.'],
    ['a refused origin', 403, {}, 'Permintaan ditolak oleh pemeriksaan keamanan. Buka lagi link lengkap dari pesan yang Anda terima, lalu coba lagi.'],
    ['a service without Redis', 503, {}, 'Layanan unduhan sedang tidak tersedia. Coba lagi beberapa saat lagi.'],
  ])('says so for %s (%i), never with the server’s text, and lets the visitor try again', async (_name, status, headers, message) => {
    const user = userEvent.setup();
    const opened: string[] = [];
    setOpenerForTesting((url) => opened.push(url));
    const { calls } = stubApi({
      [`POST ${REDEEM_PATH}`]: () =>
        jsonResponse({ code: 'DELIVERY_UNAVAILABLE', message: 'server text', request_id: 'r' }, { status, headers }),
    });
    openAt(`/d/${LINK_ID}#${SECRET}`);
    renderView();

    await user.click(screen.getByRole('button', { name: 'Unduh video' }));

    expect(await screen.findByTestId('redeem-error')).toHaveTextContent(message);
    expect(screen.queryByText(/server text/)).not.toBeInTheDocument();
    expect(opened).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Unduh video' }));
    await waitFor(() => expect(calls).toHaveLength(2));
  });

  it('says so when the server cannot be reached', async () => {
    const user = userEvent.setup();
    stubApi({
      [`POST ${REDEEM_PATH}`]: () => {
        throw new TypeError('Failed to fetch');
      },
    });
    openAt(`/d/${LINK_ID}#${SECRET}`);
    renderView();

    await user.click(screen.getByRole('button', { name: 'Unduh video' }));

    expect(await screen.findByTestId('redeem-error')).toHaveTextContent('Tidak dapat terhubung ke server.');
  });

  it('opens no download URL from another origin', async () => {
    const user = userEvent.setup();
    const opened: string[] = [];
    setOpenerForTesting((url) => opened.push(url));
    stubApi({ [`POST ${REDEEM_PATH}`]: () => jsonResponse({ ...redeemed(), url: 'https://evil.example/video.mp4' }) });
    openAt(`/d/${LINK_ID}#${SECRET}`);
    renderView();

    await user.click(screen.getByRole('button', { name: 'Unduh video' }));

    expect(await screen.findByTestId('redeem-error')).toHaveTextContent('Alamat unduhan dari server tidak valid.');
    expect(opened).toEqual([]);
  });

  it('treats an answer that is not a signed URL as a service failure', async () => {
    const user = userEvent.setup();
    stubApi({ [`POST ${REDEEM_PATH}`]: () => jsonResponse({ url: 42 }) });
    openAt(`/d/${LINK_ID}#${SECRET}`);
    renderView();

    await user.click(screen.getByRole('button', { name: 'Unduh video' }));

    expect(await screen.findByTestId('redeem-error')).toHaveTextContent('Layanan unduhan sedang tidak tersedia.');
  });

  it.each([
    ['no secret', `/d/${LINK_ID}`, LINK_ID],
    ['a secret cut short', `/d/${LINK_ID}#${SECRET.slice(0, 30)}`, LINK_ID],
    ['a secret with other characters', `/d/${LINK_ID}#${SECRET.slice(0, 42)}=`, LINK_ID],
    ['an id that is not a link id', `/d/bukan-id#${SECRET}`, 'bukan-id'],
  ])('sends nothing for %s, and says the address is incomplete', (_name, address, linkId) => {
    const { fetchMock } = stubApi({});
    openAt(address);
    renderView(linkId);

    expect(screen.getByTestId('redeem-invalid')).toHaveTextContent('Alamat link tidak lengkap atau tidak valid.');
    expect(screen.queryByRole('button', { name: 'Unduh video' })).not.toBeInTheDocument();
    expect(window.location.hash).toBe('');
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('Link secrets and failure messages', () => {
  it('accepts exactly 43 characters of URL-safe base64', () => {
    expect(isLinkSecret(SECRET)).toBe(true);
    expect(isLinkSecret(`${SECRET}A`)).toBe(false);
    expect(isLinkSecret(SECRET.slice(1))).toBe(false);
    expect(isLinkSecret(`${SECRET.slice(1)}+`)).toBe(false);
    expect(isLinkSecret(`${SECRET.slice(1)}/`)).toBe(false);
    expect(isLinkSecret('')).toBe(false);
  });

  it('says what to do for every failure, in Indonesian', () => {
    expect(redeemFailureMessage(new RedeemError('rate_limited'))).toBe('Terlalu banyak percobaan. Coba lagi beberapa saat lagi.');
    expect(redeemFailureMessage(new Error('boom'))).toBe('Layanan unduhan sedang tidak tersedia. Coba lagi beberapa saat lagi.');
  });
});
