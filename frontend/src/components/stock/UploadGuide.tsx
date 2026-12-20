import { visibleText } from '@/lib/safeText';
import type { StockPlatformKey } from '@/lib/types';

/**
 * How a person uploads an approved package by hand (DESIGN section 5.7; no marketplace credential is held by
 * the platform). The steps name the marketplace's own tools; its pages remain the authority.
 */
export function UploadGuide({
  platformKey,
  aiGenerated,
  packageFilename,
}: {
  platformKey: StockPlatformKey | string;
  aiGenerated: boolean;
  packageFilename: string;
}) {
  const file = visibleText(packageFilename);
  const steps =
    platformKey === 'adobe_stock'
      ? [
          `Unduh file paket (${file}) dan CSV metadata dari halaman ini. Jangan mengganti nama file.`,
          'Unggah file lewat portal kontributor Adobe Stock (Upload) atau lewat SFTP Adobe Stock.',
          'Di portal, unggah CSV metadata (Upload CSV) agar judul dan kata kunci terisi sesuai yang disetujui.',
          ...(aiGenerated
            ? [
                'Centang "Created using generative AI tools"; bila klip memuat orang atau properti, centang juga "People and Property are fictional".',
              ]
            : []),
          'Pilih kategori, lampirkan release bila diminta, lalu kirim (Submit) di portal.',
          'Kembali ke sini dan tandai "Sudah dikirim".',
        ]
      : [
          `Unduh file paket (${file}) dan CSV metadata dari halaman ini. Jangan mengganti nama file.`,
          'Unggah file lewat uploader web Shutterstock Contributor atau lewat FTPS Shutterstock.',
          'Unggah CSV metadata di daftar file yang belum diajukan agar judul, kata kunci, dan kategori terisi.',
          'Lampirkan release bila diminta, lalu kirim (Submit) di Shutterstock.',
          'Kembali ke sini dan tandai "Sudah dikirim".',
        ];
  return (
    <div className="space-y-2" data-testid="upload-guide">
      <ol className="list-decimal space-y-1 pl-5 text-sm text-slate-300">
        {steps.map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
      <p className="text-xs text-slate-500">Panduan ini ringkasan; halaman resmi marketplace tetap acuannya.</p>
    </div>
  );
}
