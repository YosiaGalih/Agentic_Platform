'use client';

import { useEffect, useRef, useState, type FormEvent } from 'react';

import { api, ApiError } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { useApiResource, useFocusFirstInvalid } from '@/lib/hooks';
import { describeVoiceError } from '@/lib/marketingFormat';
import { kopiUnitsWith, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { BrandVoice as Voice, BrandVoiceVersion } from '@/lib/types';

import { kopiFieldText } from '../kopi/fields';
import { buttonClass, ErrorBanner, FieldHint, Forbidden, inputClass, labelClass, LoadingState, PageHeader, Panel, SuccessBanner, UntrustedText } from '../ui';

const PATH = '/api/v1/marketing/brand-voice';
const TEXT_MAX = 1_500;

const writtenBy = (version: BrandVoiceVersion) => `Ditulis ${visibleText(version.written_by.display_name)}, ${formatDateTime(version.written_at)}`;

/** Saves against the version the person read: the page may know a newer one, but the person who types does not. */
function VoiceForm({ unitId, voice, onSaved, reloadVoice }: { unitId: string; voice: Voice; onSaved: (voice: Voice) => void; reloadVoice: () => Promise<Voice> }) {
  const [read, setRead] = useState(voice.current);
  const [text, setText] = useState(voice.current?.text ?? '');
  const [replaced, setReplaced] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const form = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(form, error);
  const wrong = kopiFieldText(error, 'text');
  const length = [...text.trim()].length;

  async function attempt(action: () => Promise<void>) {
    setBusy(true);
    setError(undefined);
    try {
      await action();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  const save = (event: FormEvent) => {
    event.preventDefault();
    void attempt(async () => {
      const saved = await api.post<Voice>(PATH, { business_unit_id: unitId, text: text.trim(), expected_version: read?.version ?? 0 });
      setRead(saved.current);
      setText(saved.current?.text ?? '');
      setReplaced(false);
      onSaved(saved);
    });
  };
  const reload = () =>
    void attempt(async () => {
      setRead((await reloadVoice()).current);
      setReplaced(true);
    });

  return (
    <form ref={form} className="space-y-3" onSubmit={save} noValidate>
      <div>
        <label htmlFor="voice-text" className={labelClass}>
          Gaya bahasa
        </label>
        <textarea
          id="voice-text"
          rows={8}
          className={inputClass}
          value={text}
          onChange={(event) => setText(event.target.value)}
          aria-invalid={wrong ? true : undefined}
          aria-describedby={wrong ? 'voice-text-error' : 'voice-text-length'}
          placeholder={'Hangat dan santai, seperti teman satu meja. Sapa pembaca dengan “kamu”.\nKalimat pendek. Hindari huruf besar semua.'}
        />
        <p id="voice-text-length" className={`mt-1 text-xs ${length > TEXT_MAX ? 'text-rose-300' : 'text-slate-500'}`}>
          {`${length.toLocaleString('id-ID')} dari ${TEXT_MAX.toLocaleString('id-ID')} huruf`}
        </p>
        <FieldHint id="voice-text-error" error={wrong} />
      </div>
      {error && !wrong ? <ErrorBanner message={describeVoiceError(error)} /> : null}
      {error instanceof ApiError && error.code === 'VERSION_CONFLICT' ? (
        <button type="button" className={buttonClass.secondary} disabled={busy} onClick={reload}>
          Muat yang terbaru
        </button>
      ) : null}
      {replaced && read ? (
        <div className="space-y-1 text-sm text-slate-300">
          <p>Tulisan Anda tetap ada di atas. Yang terbaru sekarang:</p>
          <UntrustedText text={read.text} testId="voice-newest" />
        </div>
      ) : null}
      <button type="submit" className={buttonClass.primary} disabled={busy || length === 0 || length > TEXT_MAX || text.trim() === (read?.text ?? '')}>
        Simpan gaya bahasa
      </button>
    </form>
  );
}

/** How KOPI BUKA TUTUP speaks: one short text the AI reads before it drafts a post (docs/phase-8/DESIGN.md section 6). */
export function BrandVoice() {
  const me = useMe();
  const unit = kopiUnitsWith(me, PERMISSIONS.marketingRead)[0];
  const mayEdit = kopiUnitsWith(me, PERMISSIONS.marketingEdit).some((one) => one.id === unit?.id);
  const query = { business_unit_id: unit?.id };
  const resource = useApiResource<Voice>(unit ? PATH : null, query);
  const [newer, setNewer] = useState<{ voice: Voice; saved: boolean } | null>(null); // than what the page opened with
  const said = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (newer?.saved) {
      said.current?.focus();
    }
  }, [newer]);
  const voice = newer?.voice ?? resource.data;
  const reloadVoice = async () => {
    const voice = await api.get<Voice>(PATH, query);
    setNewer({ voice, saved: false });
    return voice;
  };

  if (!unit) {
    return (
      <>
        <PageHeader title="Gaya bahasa" />
        <Forbidden message="Gaya bahasa terbuka bagi yang membaca marketing di KOPI BUKA TUTUP." />
      </>
    );
  }
  const earlier = voice?.history.slice(1) ?? [];
  return (
    <div className="space-y-6">
      <PageHeader title="Gaya bahasa" description="Cara KOPI BUKA TUTUP berbicara. AI membacanya sebelum menulis draf kiriman. Isinya soal gaya saja; harga dan promo diambil dari aplikasi." />
      {newer?.saved ? <SuccessBanner ref={said} message="Gaya bahasa tersimpan. Draf berikutnya memakainya." /> : null}
      <Panel title="Yang dipakai sekarang" titleId="voice-heading">
        {resource.error ? <ErrorBanner message={describeVoiceError(resource.error)} /> : null}
        {resource.loading && !voice ? <LoadingState label="Memuat gaya bahasa…" /> : null}
        {voice ? (
          <div className="space-y-3">
            {mayEdit ? (
              <VoiceForm unitId={unit.id} voice={voice} onSaved={(voice) => setNewer({ voice, saved: true })} reloadVoice={reloadVoice} />
            ) : voice.current ? (
              <UntrustedText text={voice.current.text} testId="voice-current" />
            ) : (
              <p className="text-sm text-slate-400">Belum ada yang menulisnya.</p>
            )}
            {voice.current ? <p className="text-xs text-slate-500">{writtenBy(voice.current)}</p> : null}
          </div>
        ) : null}
      </Panel>
      {voice && earlier.length > 0 ? (
        <Panel title="Sebelumnya" titleId="voice-history-heading">
          <ol className="space-y-3" data-testid="voice-history">
            {earlier.map((version) => (
              <li key={version.id}>
                <details className="text-sm">
                  <summary className="cursor-pointer text-slate-300">{writtenBy(version)}</summary>
                  <div className="mt-2 rounded-lg border border-white/10 bg-slate-950/40 p-3">
                    <UntrustedText text={version.text} />
                  </div>
                </details>
              </li>
            ))}
          </ol>
          {voice.truncated ? <p className="mt-2 text-xs text-slate-500">Yang lebih lama tidak tampil.</p> : null}
        </Panel>
      ) : null}
    </div>
  );
}
