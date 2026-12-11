import { loginErrorMessage } from '@/lib/loginErrors';
import { sanitizeReturnTo, ssoLoginUrl } from '@/lib/returnTo';

type SearchParams = Record<string, string | string[] | undefined>;

function first(value: string | string[] | undefined): string | null {
  if (Array.isArray(value)) {
    return value[0] ?? null;
  }
  return value ?? null;
}

export default async function LoginPage({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const params = await searchParams;
  const errorMessage = loginErrorMessage(first(params.error));
  const returnTo = sanitizeReturnTo(first(params.return_to));

  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      <div className="w-full max-w-md rounded-2xl border border-white/10 bg-slate-900/70 p-8 shadow-2xl shadow-black/40 backdrop-blur-sm">
        <p className="text-xs font-semibold uppercase tracking-[0.2em] text-amber-300">Kantor Digital</p>
        <h1 className="mt-2 text-2xl font-semibold leading-tight text-white">KOPI BUKA TUTUP — AI Creative Office</h1>
        <p className="mt-2 text-sm text-slate-400">
          Satu kantor, tiga bisnis: Stock Video, Client Video Services, dan KOPI BUKA TUTUP.
        </p>

        {errorMessage ? (
          <div
            role="alert"
            data-testid="login-error"
            className="mt-6 rounded-lg border border-rose-400/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-100"
          >
            {errorMessage}
          </div>
        ) : null}

        <a
          href={ssoLoginUrl(returnTo)}
          className="mt-8 flex w-full items-center justify-center rounded-lg bg-violet-600 px-4 py-3 text-sm font-semibold text-white shadow-lg shadow-violet-900/40 hover:bg-violet-500 motion-safe:transition-colors"
        >
          Masuk dengan SSO
        </a>
        <p className="mt-4 text-xs text-slate-500">
          Autentikasi dilakukan oleh penyedia identitas perusahaan (OIDC). Owner dan Administrator wajib menggunakan MFA.
        </p>
      </div>
    </main>
  );
}
