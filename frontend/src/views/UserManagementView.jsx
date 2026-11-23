import { useEffect, useState } from 'react';
import { KeyRound, Loader2, Plus, Save, Shield, Trash2, UserRound, Users } from 'lucide-react';
import { api } from '../api.js';
import { btnDanger, btnGhost, btnPrimary, input, panel } from '../components/ui/styles.js';
import { useI18n } from '../lib/i18n-context.js';

const PERMISSIONS = [
  ['materials.read', 'Materiały — odczyt'],
  ['materials.write', 'Materiały — zapis'],
  ['ppwr.read', 'PPWR — odczyt'],
  ['ppwr.write', 'PPWR — zapis'],
  ['documents.read', 'Dokumenty PDF — odczyt'],
  ['documents.write', 'Dokumenty PDF — zapis'],
  ['backups.read', 'Backupy — odczyt'],
  ['backups.manage', 'Backupy — zarządzanie'],
  ['audit.read', 'Dziennik operacji — odczyt'],
  ['users.manage', 'Użytkownicy — zarządzanie'],
  ['roles.manage', 'ACL — zarządzanie'],
];

const permissionDraftsFor = users => Object.fromEntries(
  users.map(account => [account.username, [...account.permissions]]),
);

export default function UserManagementView({ user, notify }) {
  const { t } = useI18n();
  const canManagePermissions = user.permissions.includes('roles.manage');
  const [users, setUsers] = useState([]);
  const [permissionDrafts, setPermissionDrafts] = useState({});
  const [form, setForm] = useState({ username: '', password: '' });
  const [passwordTarget, setPasswordTarget] = useState(null);
  const [newPassword, setNewPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const refresh = async () => {
    const result = await api.adminUsers();
    setUsers(result.users);
    setPermissionDrafts(permissionDraftsFor(result.users));
  };

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const result = await api.adminUsers();
        if (!active) return;
        setUsers(result.users);
        setPermissionDrafts(permissionDraftsFor(result.users));
      } catch (cause) {
        if (active) setError(cause.message);
      } finally {
        if (active) setLoading(false);
      }
    };
    void load();
    return () => { active = false; };
  }, []);

  const run = async action => {
    setBusy(true);
    setError('');
    try {
      await action();
      await refresh();
    } catch (cause) {
      setError(cause.message);
    } finally {
      setBusy(false);
    }
  };

  const createUser = event => {
    event.preventDefault();
    void run(async () => {
      await api.createAdminUser(form);
      setForm({ username: '', password: '' });
      notify(t('Utworzono konto {username}', { username: form.username }));
    });
  };

  const updateAccess = (target, enabled) => {
    void run(() => api.updateAdminUser(target.username, { enabled }));
  };

  const setPermission = (username, permission, checked) => {
    setPermissionDrafts(current => {
      const currentPermissions = current[username] || [];
      const next = checked
        ? [...currentPermissions, permission]
        : currentPermissions.filter(value => value !== permission);
      return { ...current, [username]: next };
    });
  };

  const savePermissions = target => {
    void run(async () => {
      await api.updateAdminUserPermissions(
        target.username,
        permissionDrafts[target.username] || [],
      );
      notify(t('Zapisano uprawnienia użytkownika {username}', { username: target.username }));
    });
  };

  const resetPassword = event => {
    event.preventDefault();
    if (!passwordTarget) return;
    void run(async () => {
      await api.resetAdminUserPassword(passwordTarget, newPassword);
      notify(t('Zmieniono hasło użytkownika {username}', { username: passwordTarget }));
      setPasswordTarget(null);
      setNewPassword('');
    });
  };

  const deleteUser = target => {
    if (!window.confirm(t('Usunąć konto {username}? Tej operacji nie można cofnąć.', { username: target.username }))) return;
    void run(async () => {
      await api.deleteAdminUser(target.username);
      notify(t('Usunięto konto {username}', { username: target.username }));
    });
  };

  return (
    <div className="mx-auto max-w-full space-y-5 p-4 md:p-8">
      <header className="flex items-center gap-3">
        <Users size={20} className="text-indigo-300" />
        <div>
          <h1 className="text-xl font-semibold text-white">{t('Użytkownicy i uprawnienia')}</h1>
          <p className="mt-1 text-sm text-zinc-400">{t('Uprawnienia są przypisane bezpośrednio do każdego konta.')}</p>
        </div>
      </header>

      {error && <p role="alert" className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-200">{error}</p>}

      <section className={`${panel} overflow-hidden`}>
        <h2 className="border-b border-zinc-800 px-4 py-3 text-sm font-semibold text-zinc-200">{t('Konta użytkowników i ACL')}</h2>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[1500px] divide-y divide-zinc-800 text-left text-xs">
            <thead className="bg-zinc-950/50 text-zinc-500">
              <tr>
                <th scope="col" className="sticky left-0 z-10 min-w-36 bg-zinc-950 px-3 py-3">{t('Użytkownik')}</th>
                <th scope="col" className="min-w-24 px-3 py-3">{t('Status')}</th>
                <th scope="col" className="min-w-32 px-3 py-3">{t('Utworzono')}</th>
                {PERMISSIONS.map(([permission, label]) => (
                  <th key={permission} scope="col" title={t(label)} className="min-w-24 px-2 py-3 text-center">
                    {t(label)}
                  </th>
                ))}
                <th scope="col" className="sticky right-0 z-10 min-w-64 bg-zinc-950 px-3 py-3">{t('Akcje')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800">
              {loading && <tr><td colSpan={PERMISSIONS.length + 4} className="px-4 py-6 text-center text-zinc-500">{t('Wczytywanie użytkowników…')}</td></tr>}
              {!loading && users.length === 0 && <tr><td colSpan={PERMISSIONS.length + 4} className="px-4 py-6 text-center text-zinc-500">{t('Brak użytkowników.')}</td></tr>}
              {users.map(target => {
                const draft = permissionDrafts[target.username] || [];
                const permissionsChanged = PERMISSIONS.some(([permission]) =>
                  draft.includes(permission) !== target.permissions.includes(permission));
                const editingSelf = target.username === user.username;
                return (
                  <tr key={target.username} className="text-zinc-300">
                    <th scope="row" className="sticky left-0 z-10 bg-zinc-900 px-3 py-3 text-left font-medium text-zinc-100">
                      <span className="inline-flex items-center gap-2"><UserRound size={14} className="text-zinc-500" />{target.username}</span>
                    </th>
                    <td className="px-3 py-3">
                      <span className={target.enabled ? 'text-emerald-300' : 'text-zinc-500'}>
                        {target.enabled ? t('Aktywne') : t('Wyłączone')}
                      </span>
                    </td>
                    <td className="whitespace-nowrap px-3 py-3 text-zinc-500">
                      {target.createdAt ? new Date(target.createdAt).toLocaleDateString() : '—'}
                    </td>
                    {PERMISSIONS.map(([permission, label]) => (
                      <td key={permission} className="px-2 py-3 text-center">
                        <input
                          type="checkbox"
                          checked={draft.includes(permission)}
                          disabled={busy || !canManagePermissions || editingSelf}
                          aria-label={`${target.username}: ${t(label)}`}
                          onChange={event => setPermission(target.username, permission, event.target.checked)}
                          className="accent-indigo-500"
                        />
                      </td>
                    ))}
                    <td className="sticky right-0 z-10 bg-zinc-900 px-3 py-2">
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          className={btnPrimary}
                          disabled={busy || !canManagePermissions || editingSelf || !permissionsChanged}
                          onClick={() => savePermissions(target)}
                          title={editingSelf ? t('Poproś innego ACL managera o zmianę własnych uprawnień.') : undefined}
                        >
                          {busy ? <Loader2 size={14} className="animate-spin" /> : <Save size={14} />}
                          {t('Zapisz ACL')}
                        </button>
                        <button
                          type="button"
                          className={btnGhost}
                          disabled={busy || editingSelf}
                          onClick={() => updateAccess(target, !target.enabled)}
                        >
                          {target.enabled ? t('Wyłącz') : t('Włącz')}
                        </button>
                        <button type="button" className={btnGhost} disabled={busy} onClick={() => { setPasswordTarget(target.username); setNewPassword(''); }}>
                          <KeyRound size={14} />
                        </button>
                        <button type="button" className={btnDanger} disabled={busy || editingSelf} onClick={() => deleteUser(target)}>
                          <Trash2 size={14} />
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {passwordTarget && (
          <form onSubmit={resetPassword} className="flex flex-wrap items-end gap-2 border-t border-zinc-800 bg-zinc-950/40 p-4">
            <label className="min-w-56 flex-1 space-y-1 text-xs text-zinc-400">
              <span>{t('Nowe hasło dla {username}', { username: passwordTarget })}</span>
              <input required minLength={12} maxLength={256} type="password" autoComplete="new-password" value={newPassword} onChange={event => setNewPassword(event.target.value)} className={input} />
            </label>
            <button type="submit" className={btnPrimary} disabled={busy || newPassword.length < 12}>
              {busy ? <Loader2 size={14} className="animate-spin" /> : <KeyRound size={14} />}{t('Ustaw hasło')}
            </button>
            <button type="button" className={btnGhost} onClick={() => setPasswordTarget(null)}>{t('Anuluj')}</button>
          </form>
        )}
      </section>

      <form onSubmit={createUser} className={`${panel} space-y-3 p-4`}>
        <h2 className="flex items-center gap-2 text-sm font-semibold text-zinc-200"><Plus size={15} />{t('Dodaj użytkownika')}</h2>
        <div className="grid gap-3 sm:grid-cols-2">
          <input required maxLength={80} pattern="[A-Za-z0-9._@-]+" value={form.username} onChange={event => setForm(current => ({ ...current, username: event.target.value }))} placeholder={t('Nazwa użytkownika')} className={input} />
          <input required minLength={12} maxLength={256} type="password" autoComplete="new-password" value={form.password} onChange={event => setForm(current => ({ ...current, password: event.target.value }))} placeholder={t('Hasło (min. 12 znaków)')} className={input} />
        </div>
        <button type="submit" className={btnPrimary} disabled={busy}>
          {busy ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />}{t('Utwórz konto')}
        </button>
      </form>

      <p className="flex items-center gap-2 text-xs text-zinc-500">
        <Shield size={14} />{t('Co najmniej jedno aktywne konto musi zachować uprawnienia do zarządzania użytkownikami i ACL.')}
      </p>
    </div>
  );
}
