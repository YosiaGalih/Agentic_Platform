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
  // Phase 2: uploads and asset metadata.
  required: 'Wajib diisi.',
  invalid: 'Nilai tidak valid.',
  too_many: 'Terlalu banyak (maksimal 10 tag).',
  too_large: 'File melebihi batas ukuran untuk jenisnya.',
  unsupported_type: 'Jenis file tidak didukung.',
  mime_mismatch: 'Jenis file tidak cocok dengan ekstensinya.',
  kind_mismatch: 'Jenis file tidak cocok dengan ekstensinya.',
  invisible_characters: 'Mengandung karakter tak terlihat yang tidak diizinkan.',
  not_editable: 'Field ini tidak dapat diubah.',
  // Phase 2: review and delivery.
  out_of_range: 'Nilai di luar rentang yang diizinkan.',
  beyond_duration: 'Momen ini melewati durasi video.',
  int_type: 'Isi dengan bilangan bulat.',
  // Phase 6: evaluations and draft ratings.
  must_be_positive: 'Isi lebih dari 0.',
  below_one_call: 'Terlalu kecil untuk satu panggilan model.',
  only_when_not_used: 'Alasan hanya untuk draf yang tidak dipakai.',
};

export function fieldErrorText(code: string | undefined): string | undefined {
  if (!code) {
    return undefined;
  }
  return FIELD_ERROR_TEXT[code] ?? 'Nilai tidak valid.';
}
