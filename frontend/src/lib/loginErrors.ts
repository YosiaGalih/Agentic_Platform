/**
 * Fixed messages for the `error` query parameter set by the backend callback
 * (docs/phase-0/DESIGN.md §6). Unknown values map to a generic message; the raw
 * query value is never rendered.
 */
export const LOGIN_ERROR_MESSAGES: Readonly<Record<string, string>> = {
  invalid_state: 'Sesi masuk tidak valid atau sudah kedaluwarsa. Silakan coba masuk lagi.',
  idp_error: 'Penyedia identitas membatalkan atau menolak proses masuk.',
  login_failed: 'Proses masuk gagal. Silakan coba lagi.',
  access_denied: 'Akun Anda tidak terdaftar atau sedang dinonaktifkan. Hubungi Owner untuk mendapatkan akses.',
  mfa_required:
    'Akun Anda perlu kode dari HP, dan proses masuk tadi belum menunjukkan kode dari aplikasi autentikator. ' +
    'Kalau Anda baru saja memasang kodenya, masuk sekali lagi dan tunggu kode berikutnya muncul di HP.',
  rate_limited: 'Terlalu banyak percobaan masuk. Tunggu sebentar lalu coba lagi.',
  unavailable: 'Layanan masuk sedang tidak tersedia. Coba beberapa saat lagi.',
};

const GENERIC_LOGIN_ERROR = 'Proses masuk gagal. Silakan coba lagi.';

export function loginErrorMessage(code: string | null | undefined): string | null {
  if (!code) {
    return null;
  }
  return Object.prototype.hasOwnProperty.call(LOGIN_ERROR_MESSAGES, code)
    ? (LOGIN_ERROR_MESSAGES[code] ?? GENERIC_LOGIN_ERROR)
    : GENERIC_LOGIN_ERROR;
}
