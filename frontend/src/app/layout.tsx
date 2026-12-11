import type { Metadata } from 'next';
import { connection } from 'next/server';
import type { ReactNode } from 'react';

import './globals.css';

export const metadata: Metadata = {
  title: 'KOPI BUKA TUTUP — AI Creative Office',
  description: 'Kantor digital terintegrasi untuk Stock Video, Client Video Services, dan KOPI BUKA TUTUP.',
  robots: { index: false, follow: false },
};

export default async function RootLayout({ children }: { children: ReactNode }) {
  // Render every page per request so Next.js can apply the CSP nonce set in src/proxy.ts.
  await connection();
  return (
    <html lang="id">
      <body className="min-h-screen font-sans text-slate-100 antialiased">{children}</body>
    </html>
  );
}
