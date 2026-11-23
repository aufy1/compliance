import { useEffect, useState } from 'react';
import { AlertTriangle, Loader2, RefreshCw, ScrollText } from 'lucide-react';
import { api } from '../api.js';
import { btnGhost, panel } from '../components/ui/styles.js';
import { useI18n } from '../lib/i18n-context.js';

export default function AuditView() {
  const { t, language } = useI18n();
  const [operations, setOperations] = useState(null);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let active = true;
    setError('');
    api.audit()
      .then(result => { if (active) setOperations(result.operations); })
      .catch(cause => { if (active) setError(cause.message); });
    return () => { active = false; };
  }, [reload]);

  return (
    <div className="mx-auto max-w-6xl space-y-4 p-4 md:p-8">
      <header className="flex flex-wrap items-center gap-3">
        <div className="mr-auto flex items-center gap-3">
          <ScrollText size={20} className="text-indigo-300" />
          <div>
            <h1 className="text-xl font-semibold text-white">{t('Dziennik operacji')}</h1>
            <p className="mt-1 text-sm text-zinc-400">{t('Ostatnie operacje wykonane przez użytkowników.')}</p>
          </div>
        </div>
        <button type="button" className={btnGhost} onClick={() => setReload(value => value + 1)}>
          <RefreshCw size={14} />{t('Odśwież')}
        </button>
      </header>
      {error && <p role="alert" className="flex items-center gap-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-200"><AlertTriangle size={16} />{error}</p>}
      <section className={`${panel} overflow-x-auto`}>
        {operations === null && !error ? (
          <div className="flex items-center gap-2 p-5 text-sm text-zinc-400"><Loader2 size={16} className="animate-spin" />{t('Wczytywanie dziennika…')}</div>
        ) : operations?.length ? (
          <table className="w-full min-w-[720px] text-left text-xs">
            <thead className="border-b border-zinc-800 bg-zinc-950/50 text-zinc-500">
              <tr>
                <th className="px-4 py-3 font-medium">{t('Data')}</th>
                <th className="px-4 py-3 font-medium">{t('Użytkownik')}</th>
                <th className="px-4 py-3 font-medium">{t('Operacja')}</th>
                <th className="px-4 py-3 font-medium">{t('Wynik')}</th>
                <th className="px-4 py-3 font-medium">{t('Adres IP')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800">
              {operations.map((operation, index) => (
                <tr key={`${operation.occurredAt}-${index}`} className="text-zinc-300">
                  <td className="whitespace-nowrap px-4 py-3 text-zinc-400">{new Date(operation.occurredAt).toLocaleString(language === 'en' ? 'en-US' : 'pl-PL')}</td>
                  <td className="px-4 py-3">{operation.username || '—'}</td>
                  <td className="px-4 py-3"><span className="font-mono text-indigo-300">{operation.method}</span> <span className="break-all">{operation.action}</span></td>
                  <td className={`px-4 py-3 ${operation.statusCode >= 400 ? 'text-red-300' : 'text-emerald-300'}`}>{operation.statusCode}</td>
                  <td className="px-4 py-3 font-mono text-zinc-500">{operation.clientIp || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : !error ? (
          <p className="p-5 text-sm text-zinc-400">{t('Brak zarejestrowanych operacji.')}</p>
        ) : null}
      </section>
    </div>
  );
}
