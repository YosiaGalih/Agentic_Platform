import type { Tone } from './format';
import { formatDateTime } from './format';
import { visibleText } from './safeText';
import type { Integration, IntegrationKey } from './types';

/** The services of others in plain words (docs/phase-9/DESIGN.md section 7). What a connection needs comes from
 *  ADR-016, ADR-018, ADR-022, ADR-028 and docs/phase-7/DESIGN.md section 5.8. */

interface Words {
  name: string;
  /** What it is for, or how people do it today. */
  now: string;
  /** What a real connection needs. */
  needs: string;
}

const WORDS: Record<IntegrationKey, Words> = {
  CLAUDE: {
    name: 'AI (Claude)',
    now: 'Merencanakan pekerjaan, menulis draf, dan membuat video otomatis.',
    needs: 'Kunci API Anthropic yang dipasang di server oleh orang yang menjalankannya. Setiap panggilan berbayar dan dibatasi anggaran harian.',
  },
  LOGIN: {
    name: 'Login',
    now: 'Memeriksa siapa yang masuk.',
    needs: 'Penyedia login sungguhan (OIDC) dengan verifikasi dua langkah. Selama masih simulasi, siapa pun yang bisa membuka aplikasi ini bisa masuk sebagai siapa pun, jadi jangan dipasang di internet.',
  },
  FACEBOOK: {
    name: 'Facebook',
    now: 'Video dan foto yang sudah disetujui diunduh lalu diunggah sendiri, dan alamat kirimannya dicatat.',
    needs: 'Halaman Facebook (bukan profil pribadi), aplikasi developer Meta atas nama usaha Anda dengan izin menulis ke Halaman itu, dan aplikasi ini sudah terpasang online.',
  },
  INSTAGRAM: {
    name: 'Instagram',
    now: 'Video dan foto yang sudah disetujui diunduh lalu diunggah sendiri, dan alamat kirimannya dicatat.',
    needs: 'Akun Instagram bisnis atau kreator, aplikasi developer Meta dengan izin menerbitkan, dan aplikasi ini sudah terpasang online.',
  },
  TIKTOK: {
    name: 'TikTok',
    now: 'Video dan foto yang sudah disetujui diunduh lalu diunggah sendiri, dan alamat kirimannya dicatat.',
    needs: 'Aplikasi developer TikTok yang lolos audit. Sebelum lolos, unggahannya hanya bisa privat, dan alat untuk akun sendiri kemungkinan besar tidak diterima.',
  },
  ADOBE_STOCK: {
    name: 'Adobe Stock',
    now: 'File dan metadatanya disiapkan di sini, lalu diunggah sendiri di portal kontributor. Status dan royalti dicatat dari sana.',
    needs: 'Perjanjian dengan Adobe. Tanpa itu tidak ada API pengajuan; jalan resminya portal atau SFTP dengan akun kontributor Anda.',
  },
  SHUTTERSTOCK: {
    name: 'Shutterstock',
    now: 'File dan metadatanya disiapkan di sini, lalu diunggah sendiri di portal kontributor. Status dan royalti dicatat dari sana.',
    needs: 'Perjanjian dengan Shutterstock. Tanpa itu tidak ada API pengajuan; jalan resminya portal atau FTPS dengan akun kontributor Anda.',
  },
  SALES_CHANNELS: {
    name: 'Marketplace dan aplikasi antar',
    now: 'Pesanannya diketik di kasir, pencairannya dicatat dari laporan mereka.',
    needs: 'Akun penjual yang memenuhi syarat API penjual resmi di masing-masing marketplace.',
  },
  PAYMENTS: {
    name: 'QRIS, transfer, dan mutasi bank',
    now: 'Pembayaran dicatat oleh orang. Pembayaran klien diperiksa orang kedua dengan mutasi bank.',
    needs: 'Akun payment gateway yang mengirim pemberitahuan bertanda tangan.',
  },
  MESSAGES: {
    name: 'WhatsApp dan email',
    now: 'Penawaran, invoice, preview, dan pesan disiapkan di sini, lalu dikirim sendiri.',
    needs: 'Akun WhatsApp Business Platform atau layanan pengirim email, dan keputusan pesan mana yang boleh dikirim.',
  },
};

export const INTEGRATION_KEYS = Object.keys(WORDS) as IntegrationKey[];
export const integrationWords = (key: IntegrationKey) => WORDS[key];

export const STATE_CHIPS: Record<Integration['state'], { label: string; tone: Tone }> = {
  CONNECTED: { label: 'Tersambung', tone: 'success' },
  UNPROVEN: { label: 'Belum terbukti', tone: 'danger' },
  SIMULATED: { label: 'Simulasi', tone: 'warning' },
  MANUAL: { label: 'Dengan tangan', tone: 'neutral' },
  UNKNOWN: { label: 'Tidak diketahui', tone: 'danger' },
};

/** What is known about it right now, beyond its state. */
export function integrationNote({ key, state, model_id, last_answer_at }: Integration): string | null {
  if (state === 'UNKNOWN') {
    return 'Pekerja AI tidak melapor, atau yang melapor lebih dari satu dan berbeda. Selama tidak ada yang bekerja, permintaan ke AI menunggu.';
  }
  if (key === 'CLAUDE' && state === 'SIMULATED') {
    return 'Jawaban AI dibuat oleh kode, tanpa biaya, untuk mencoba aplikasi.';
  }
  if (key !== 'CLAUDE' || state === 'MANUAL') {
    return null;
  }
  const model = visibleText(model_id ?? '');
  const last = last_answer_at === null ? null : `Terakhir menjawab ${formatDateTime(last_answer_at)}.`;
  if (state === 'CONNECTED') {
    return [`Model ${model}.`, last].filter(Boolean).join(' ');
  }
  return last === null
    ? `Model ${model} terpasang, tetapi belum pernah menjawab, jadi kuncinya belum terbukti berfungsi.`
    : `Panggilan terakhir ke model ${model} tidak dijawab. ${last} Bila terus begitu, periksa kunci dan saldonya di Anthropic.`;
}
