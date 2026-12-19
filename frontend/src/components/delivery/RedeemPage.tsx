'use client';

import dynamic from 'next/dynamic';

/**
 * The delivery page, rendered in the browser only: the link's secret is in the URL fragment, which the server
 * never sees, so a server render could only show a placeholder that hydration then contradicts.
 */
export const RedeemPage = dynamic(() => import('./RedeemView').then((module) => module.RedeemView), {
  ssr: false,
  loading: () => (
    <main className="flex min-h-screen items-center justify-center p-6">
      <p className="text-sm text-slate-400">Memeriksa link…</p>
    </main>
  ),
});
