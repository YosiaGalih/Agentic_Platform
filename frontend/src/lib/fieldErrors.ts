/** Indonesian text for the `field_errors[].code` values the API returns (never server-provided text). */
const FIELD_ERROR_TEXT: Record<string, string> = {
  missing: 'Wajib diisi.',
  string_too_long: 'Terlalu panjang.',
  string_too_short: 'Terlalu pendek.',
  too_long: 'Terlalu panjang.',
  too_short: 'Wajib diisi.',
  string_pattern_mismatch: 'Format tidak valid.',
  extra_forbidden: 'Field tidak diizinkan.',
  less_than_equal: 'Nilai terlalu besar.',
  greater_than_equal: 'Nilai terlalu kecil.',
  control_characters: 'Mengandung karakter kontrol yang tidak diizinkan.',
  bidi_control_characters: 'Mengandung karakter pengubah arah teks yang tidak diizinkan.',
  timezone_required: 'Waktu harus menyertakan zona waktu.',
  null_not_allowed: 'Tidak boleh dikosongkan.',
  no_changes: 'Tidak ada perubahan untuk disimpan.',
  literal_error: 'Pilihan tidak valid.',
};

export function fieldErrorText(code: string | undefined): string | undefined {
  if (!code) {
    return undefined;
  }
  return FIELD_ERROR_TEXT[code] ?? 'Nilai tidak valid.';
}
