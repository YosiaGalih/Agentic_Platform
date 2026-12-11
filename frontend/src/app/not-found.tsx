import Link from 'next/link';

export default function NotFound() {
  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      <div className="text-center">
        <h1 className="text-xl font-semibold text-white">Halaman tidak ditemukan</h1>
        <p className="mt-2 text-sm text-slate-400">Alamat yang Anda buka tidak tersedia.</p>
        <Link href="/" className="mt-4 inline-block text-sm text-cyan-300 underline underline-offset-4">
          Kembali ke Office
        </Link>
      </div>
    </main>
  );
}
