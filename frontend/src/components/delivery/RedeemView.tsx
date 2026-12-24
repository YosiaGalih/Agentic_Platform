'use client';

import { useEffect, useRef, useState } from 'react';

import { openSignedUrl } from '@/lib/media';
import { isLinkSecret, redeemFailureMessage, redeemLink } from '@/lib/redeem';
import { isUuid, visibleText } from '@/lib/safeText';

/** A signed URL is used again only while it has this much life left (local clock). */
const REUSE_MARGIN_MS = 15_000;

type Phase = 'invalid' | 'ready' | 'redeeming' | 'done';

interface Download {
  url: string;
  filename: string;
  /** Local time after which the signed URL is not used again. */
  reusableUntil: number;
}

/** The link's secret from the address the page was opened with, or null when it is missing or malformed. */
function secretFromAddress(linkId: string): string | null {
  const fragment = window.location.hash.replace(/^#/, '');
  return isUuid(linkId) && isLinkSecret(fragment) ? fragment : null;
}

/**
 * The public page of a delivery link, `/d/<id>#<secret>` (DESIGN §5.4). It runs in the browser only (see
 * `RedeemPage`): it reads the secret from the fragment when it mounts, takes it out of the address bar at
 * once and keeps it in memory only. Nothing is redeemed until the visitor asks, so link previews and
 * prefetchers that run the page do not use up a download.
 */
export function RedeemView({ linkId }: { linkId: string }) {
  const [secret] = useState(() => secretFromAddress(linkId));
  const [phase, setPhase] = useState<Phase>(secret ? 'ready' : 'invalid');
  const [error, setError] = useState<string | null>(null);
  const [download, setDownload] = useState<Download | null>(null);
  const mainButton = useRef<HTMLButtonElement>(null);
  const doneStatus = useRef<HTMLParagraphElement>(null);
  /** Set when "Unduh lagi" has to redeem again: that button goes away, and focus moves to the main one. */
  const focusMainButton = useRef(false);

  useEffect(() => {
    // Out of the address bar and of the current history entry, so the secret is not copied, bookmarked or
    // shared from this page later. The browser may already have recorded the address as it was opened
    // (global history, sync): the link's expiry, download limit and revocation bound that copy, not this.
    if (window.location.hash) {
      window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`);
    }
  }, []);

  // The part of the page that had focus may be gone after a step: focus goes to what replaced it.
  useEffect(() => {
    if (phase === 'done') {
      doneStatus.current?.focus();
    } else if (phase === 'redeeming' && focusMainButton.current) {
      focusMainButton.current = false;
      mainButton.current?.focus();
    }
  }, [phase]);

  async function redeem() {
    if (!secret) {
      setPhase('invalid');
      return;
    }
    setPhase('redeeming');
    setError(null);
    try {
      const redeemed = await redeemLink(linkId, secret);
      const next: Download = {
        url: redeemed.url,
        filename: redeemed.filename,
        reusableUntil: Date.now() + Math.max(0, redeemed.expires_in_seconds * 1000 - REUSE_MARGIN_MS),
      };
      if (!openSignedUrl(next.url)) {
        setError('Alamat unduhan dari server tidak valid. Hubungi pengirim link.');
        setPhase('ready');
        return;
      }
      setDownload(next);
      setPhase('done');
    } catch (caught) {
      setError(redeemFailureMessage(caught));
      setPhase('ready');
    }
  }

  function downloadAgain() {
    if (download && Date.now() < download.reusableUntil && openSignedUrl(download.url)) {
      return;
    }
    focusMainButton.current = true;
    setDownload(null);
    void redeem();
  }

  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      <div className="w-full max-w-md space-y-5 rounded-2xl border border-white/10 bg-slate-900/70 p-8 shadow-2xl shadow-black/40">
        <div>
          <p className="text-xs font-semibold uppercase tracking-[0.2em] text-amber-300">KOPI BUKA TUTUP</p>
          <h1 className="mt-2 text-2xl font-semibold leading-tight text-white">Unduh video</h1>
        </div>

        {phase === 'invalid' ? (
          <p role="alert" className="rounded-lg border border-rose-400/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-100" data-testid="redeem-invalid">
            Alamat link tidak lengkap atau tidak valid. Buka lagi link lengkap dari pesan yang Anda terima; bagian setelah
            tanda # harus ikut tersalin.
          </p>
        ) : null}

        {phase === 'ready' || phase === 'redeeming' ? (
          <div className="space-y-4">
            <p className="text-sm text-slate-300">
              Video ini dikirim kepada Anda lewat link yang dibatasi waktu dan jumlah unduhannya. Setiap klik &ldquo;Unduh
              video&rdquo; memakai satu unduhan.
            </p>
            {error ? (
              <p role="alert" className="rounded-lg border border-rose-400/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-100" data-testid="redeem-error">
                {error}
              </p>
            ) : null}
            {/* aria-disabled rather than disabled while it works, so the button keeps keyboard focus. */}
            <button
              ref={mainButton}
              type="button"
              onClick={() => {
                if (phase !== 'redeeming') {
                  void redeem();
                }
              }}
              aria-disabled={phase === 'redeeming' ? true : undefined}
              className="flex w-full items-center justify-center rounded-lg bg-violet-600 px-4 py-3 text-sm font-semibold text-white hover:bg-violet-500 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 motion-safe:transition-colors"
            >
              {phase === 'redeeming' ? 'Menyiapkan unduhan…' : 'Unduh video'}
            </button>
          </div>
        ) : null}

        {phase === 'done' && download ? (
          <div className="space-y-4">
            <p
              ref={doneStatus}
              role="status"
              tabIndex={-1}
              className="rounded-lg border border-emerald-400/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-100"
              data-testid="redeem-done"
            >
              Unduhan dimulai: <span className="break-all font-medium">{visibleText(download.filename)}</span>
            </p>
            <p className="text-xs text-slate-400">
              Bila unduhan tidak mulai atau gagal, klik &ldquo;Unduh lagi&rdquo;. Dalam beberapa menit ke depan ini tidak
              memakai unduhan baru; setelahnya memakai satu unduhan lagi.
            </p>
            <button
              type="button"
              onClick={downloadAgain}
              className="flex w-full items-center justify-center rounded-lg border border-white/15 bg-white/5 px-4 py-3 text-sm font-medium text-slate-100 hover:bg-white/10 motion-safe:transition-colors"
            >
              Unduh lagi
            </button>
          </div>
        ) : null}
      </div>
    </main>
  );
}
