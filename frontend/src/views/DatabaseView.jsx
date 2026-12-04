import { useDeferredValue, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight, ClipboardList, Database, Filter,
  Loader2, PenLine, Pencil, Plus, Search, Trash2, X,
} from 'lucide-react';
import { BY_ID } from '../lib/substances.js';
import { SRCL, UL, cx, fold } from '../lib/utils.js';
import { Chip } from '../components/ui/index.jsx';
import BatchStatusReport from '../components/db/BatchStatusReport.jsx';
import { panel, input, btnGhost, btnPrimary } from '../components/ui/styles.js';
import { useI18n } from '../lib/i18n-context.js';
import { reachLabel } from '../lib/rcd.js';
import { api } from '../api.js';

const PER = 50;
const substanceName = (id, language) => language === 'en' ? BY_ID[id]?.en || BY_ID[id]?.n : BY_ID[id]?.n;
const FILTER_COLUMNS = {
  item: {
    label: 'ITEM',
    value: row => [row.k, row.it.i, ...(row.it.al || [])].join(' '),
  },
  description: {
    label: 'Opis / dostawca',
    value: row => [row.it.d, ...(row.it.w || [])].filter(Boolean).join(' '),
  },
  supplier: {
    label: 'Supplier',
    value: row => row.it.sup || '',
  },
  rohs: {
    label: 'RoHS',
    value: row => [row.it.r, ...(row.it.ex || [])].filter(Boolean).join(' '),
  },
  reach: {
    label: 'REACH status',
    value: row => reachLabel(row.it),
  },
  date: {
    label: 'Data dekl.',
    value: row => row.it.dt || '',
  },
  substances: {
    label: 'Substancje',
    value: row => Object.entries(row.it.h || {}).flatMap(([id, [source, evidence]]) => [
      id, BY_ID[id]?.n || '', source, evidence || '',
    ]).join(' '),
  },
  missing: {
    label: 'Braki',
    value: row => (row.it.u || []).flatMap(key => [key, UL[key] || '']).join(' '),
  },
};

export default function DatabaseView({ db, reloadSequence, onEdit, onDelete, onNew, canWrite, notify }) {
  const { t, language } = useI18n();
  const [q, setQ] = useState('');
  const [filters, setFilters] = useState(() => Object.fromEntries(
    Object.keys(FILTER_COLUMNS).map(key => [key, { mode: 'all', query: '', match: 'contains' }]),
  ));
  const [sort, setSort] = useState({ key: 'item', direction: 'asc' });
  const [batchReportOpen, setBatchReportOpen] = useState(false);
  const [openFilter, setOpenFilter] = useState(null);
  const filterPopupRef = useRef(null);
  const [page, setPage] = useState(0);
  const [pageData, setPageData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const dq = useDeferredValue(q);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setLoadError('');
    const requestFilters = Object.fromEntries(Object.entries(filters).map(([field, criteria]) => {
      if (criteria.mode !== 'text' || !['substances', 'missing'].includes(field)) {
        return [field, criteria];
      }
      const terms = fold(criteria.query.trim()).split(/\s+/).filter(Boolean);
      const labels = field === 'substances'
        ? Object.fromEntries(Object.entries(BY_ID)
          .filter(([id, substance]) => terms.some(term => fold(`${id} ${substance.n || ''}`).includes(term)))
          .map(([id, substance]) => [id, substance.n || id]))
        : Object.fromEntries(Object.entries(UL)
          .filter(([id, label]) => terms.some(term => fold(`${id} ${label}`).includes(term))));
      return [field, { ...criteria, labels }];
    }));
    api.itemsPage({ page, pageSize: PER, query: dq, filters: requestFilters, sort })
      .then(result => {
        if (!active) return;
        setPageData(result);
        if (page >= result.pages) setPage(Math.max(0, result.pages - 1));
      })
      .catch(error => { if (active) setLoadError(error.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [db?.updated, reloadSequence, page, dq, filters, sort]);
  useEffect(() => {
    if (!openFilter) return undefined;
    const onPointerDown = event => {
      if (event.target.closest('[data-filter-trigger]')) return;
      if (!filterPopupRef.current?.contains(event.target)) setOpenFilter(null);
    };
    const onKeyDown = event => {
      if (event.key === 'Escape') setOpenFilter(null);
    };
    const onScroll = () => setOpenFilter(null);
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    window.addEventListener('scroll', onScroll, true);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('scroll', onScroll, true);
    };
  }, [openFilter]);
  const toggleSort = key => {
    setSort(current => ({
      key,
      direction: current.key === key && current.direction === 'asc' ? 'desc' : 'asc',
    }));
    setPage(0);
  };

  const total = pageData?.total ?? 0;
  const pages = pageData?.pages ?? 1;
  const p = Math.min(page, pages - 1);
  const view = Object.entries(pageData?.items || {}).map(([k, it]) => ({ k, it }));
  const anyFilter = Boolean(q) || Object.values(filters).some(filter => filter.mode !== 'all');
  const updateFilter = (key, patch) => {
    setFilters(current => ({ ...current, [key]: { ...current[key], ...patch } }));
    setPage(0);
  };
  const clearFilters = () => {
    setQ('');
    setFilters(Object.fromEntries(Object.keys(FILTER_COLUMNS).map(key => [key, { mode: 'all', query: '', match: 'contains' }])));
    setPage(0);
  };
  const filterControl = key => {
    if (key === 'descriptionSupplier') {
      const description = filters.description;
      const supplier = filters.supplier;
      const controls = (field, filter) => (
        <>
          <label className="block text-[11px] font-medium text-zinc-400">
            {t(FILTER_COLUMNS[field].label)}
            <select
              aria-label={`${t('Typ filtra')}: ${t(FILTER_COLUMNS[field].label)}`}
              value={filter.mode}
              onChange={event => updateFilter(field, { mode: event.target.value })}
              className={cx(input, 'mt-1')}
            >
              <option value="all">{t('Wszystkie wartości')}</option>
              <option value="nonempty">{t('Tylko niepuste')}</option>
              <option value="empty">{t('Tylko puste')}</option>
              <option value="text">{t('Szukaj słów')}</option>
            </select>
          </label>
          {filter.mode === 'text' && (
            <>
              <input
                value={filter.query}
                onChange={event => updateFilter(field, { query: event.target.value })}
                placeholder={t(field === 'supplier' ? 'Enter supplier name…' : 'Wpisz słowa do wyszukania…')}
                aria-label={`${t('Szukaj w kolumnie')} ${t(FILTER_COLUMNS[field].label)}`}
                className={input}
              />
              {field === 'supplier' && (
                <select
                  aria-label={t('Supplier match')}
                  value={filter.match}
                  onChange={event => updateFilter(field, { match: event.target.value })}
                  className={input}
                >
                  <option value="contains">{t('Contains text')}</option>
                  <option value="exact">{t('Exact match')}</option>
                </select>
              )}
            </>
          )}
        </>
      );
      return (
        <div className="w-72 space-y-3">
          {controls('description', description)}
          <div className="border-t border-zinc-700 pt-3">
            {controls('supplier', supplier)}
          </div>
        </div>
      );
    }
    const filter = filters[key];
    const label = FILTER_COLUMNS[key].label;
    return (
      <div className="w-64 space-y-2">
        <label className="block text-[11px] font-medium text-zinc-400">
          {t('Filtr:')} {t(label)}
          <select
            aria-label={`Typ filtra: ${label}`}
            value={filter.mode}
            onChange={event => updateFilter(key, { mode: event.target.value })}
            className={cx(input, 'mt-1')}
          >
            <option value="all">{t('Wszystkie wartości')}</option>
            <option value="nonempty">{t('Tylko niepuste')}</option>
            <option value="empty">{t('Tylko puste')}</option>
            <option value="text">{t('Szukaj słów')}</option>
          </select>
        </label>
        {filter.mode === 'text' && (
          <>
            <input
              autoFocus
              value={filter.query}
              onChange={event => updateFilter(key, { query: event.target.value })}
              placeholder={t(key === 'supplier' ? 'Enter supplier name…' : 'Wpisz słowa do wyszukania…')}
              aria-label={`${t('Szukaj w kolumnie')} ${t(label)}`}
              className={input}
            />
            {key === 'supplier' && (
              <label className="block text-[11px] font-medium text-zinc-400">
                {t('Supplier match')}
                <select
                  value={filter.match}
                  onChange={event => updateFilter(key, { match: event.target.value })}
                  className={cx(input, 'mt-1')}
                >
                  <option value="contains">{t('Contains text')}</option>
                  <option value="exact">{t('Exact match')}</option>
                </select>
              </label>
            )}
          </>
        )}
      </div>
    );
  };
  const sortHeader = (label, key, className = '', filterKey = null) => {
    const filterKeys = Array.isArray(filterKey) ? filterKey : filterKey ? [filterKey] : [];
    const active = sort.key === key;
    const Icon = !active ? ArrowUpDown : sort.direction === 'asc' ? ArrowUp : ArrowDown;
    return (
      <th aria-sort={active ? (sort.direction === 'asc' ? 'ascending' : 'descending') : 'none'} className={`px-3 py-2.5 text-left ${className}`}>
        <div className="min-w-28">
          <div className="flex items-center gap-1 whitespace-nowrap">
            <button
              type="button"
              onClick={() => toggleSort(key)}
              className={`inline-flex items-center gap-1.5 font-semibold transition-colors ${active ? 'text-indigo-200' : 'text-zinc-300 hover:text-white'}`}
            >
              {t(label)}<Icon size={13} className={active ? 'text-indigo-300' : 'text-zinc-500'} />
            </button>
            {filterKeys.map(activeFilterKey => {
              const activeFilter = activeFilterKey === 'descriptionSupplier'
                ? filters.description.mode !== 'all' || filters.supplier.mode !== 'all'
                : filters[activeFilterKey].mode !== 'all';
              return (
              <button
                key={activeFilterKey}
                type="button"
                data-filter-trigger
                onClick={event => {
                  if (openFilter?.key === activeFilterKey) {
                    setOpenFilter(null);
                    return;
                  }
                  const rect = event.currentTarget.getBoundingClientRect();
                  setOpenFilter({
                    key: activeFilterKey,
                    top: rect.bottom + 6,
                    left: Math.max(8, Math.min(rect.left, window.innerWidth - 280)),
                  });
                }}
                aria-label={activeFilterKey === 'descriptionSupplier'
                  ? `${t('Otwórz filtr:')} ${t(FILTER_COLUMNS.description.label)} / ${t(FILTER_COLUMNS.supplier.label)}`
                  : `${t('Otwórz filtr:')} ${t(FILTER_COLUMNS[activeFilterKey].label)}`}
                aria-expanded={openFilter?.key === activeFilterKey}
                title={activeFilterKey === 'descriptionSupplier'
                  ? `${t('Filtruj')}: ${t(FILTER_COLUMNS.description.label)} / ${t(FILTER_COLUMNS.supplier.label)}`
                  : `${t('Filtruj')}: ${t(FILTER_COLUMNS[activeFilterKey].label)}`}
                className={cx(
                  'rounded p-1 transition-colors',
                  activeFilter
                    ? 'bg-indigo-500/20 text-indigo-300'
                    : 'text-zinc-500 hover:bg-zinc-700 hover:text-zinc-200',
                )}
              >
                <Filter size={13} />
              </button>
            );})}
          </div>
        </div>
      </th>
    );
  };

  return (
    <div className="max-w-[1800px] mx-auto">
      <header className="sticky top-0 z-20 border-b border-zinc-700 bg-zinc-950/95 px-4 py-3 backdrop-blur md:px-6">
        <div className="flex flex-wrap items-center gap-3 xl:flex-nowrap">
          <div className="relative min-w-[180px] flex-1 basis-48">
            <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-zinc-400" />
            <input
              value={q}
              onChange={e => { setQ(e.target.value); setPage(0); }}
              className={cx(input, 'pl-10 pr-9 py-2.5')}
              placeholder={t('Szukaj ITEM, opisu, dostawcy…')}
              aria-label={t('Szukaj w bazie materiałów')}
            />
            {q && (
              <button
                type="button"
                onClick={() => { setQ(''); setPage(0); }}
                aria-label={t('Wyczyść wyszukiwanie')}
                className="absolute right-3 top-1/2 -translate-y-1/2 text-zinc-300 hover:text-white"
              >
                <X size={15} />
              </button>
            )}
          </div>
          {anyFilter && (
            <button type="button" className={btnGhost} onClick={clearFilters}>
              <X size={14} /> {t('Wyczyść filtry')}
            </button>
          )}
          {canWrite && <button type="button" className={`${btnPrimary} shrink-0`} onClick={onNew}>
            <Plus size={15} /> {t('Nowy rekord')}
          </button>}
          <button type="button" className={`${btnGhost} shrink-0`} onClick={() => setBatchReportOpen(true)}>
            <ClipboardList size={15} /> {t('Batch statuses')}
          </button>
        </div>
        <p className="mt-2 text-xs text-zinc-500">
          {t('Baza materiałów')} · {total.toLocaleString(language === 'en' ? 'en-US' : 'pl-PL')} {t('pasujących rekordów')}
          {loading && <span className="ml-2 text-indigo-300">{t('Wczytywanie…')}</span>}
          {loadError && <span role="alert" className="ml-2 text-red-300">{loadError}</span>}
        </p>
      </header>
      {openFilter && createPortal(
        <div
          ref={filterPopupRef}
          className="fixed z-40 rounded-lg border border-zinc-700 bg-zinc-900 p-2 shadow-2xl shadow-black/50"
          style={{ top: openFilter.top, left: openFilter.left }}
        >
          {filterControl(openFilter.key)}
        </div>,
        document.body,
      )}

      <div className="p-4 md:p-6 space-y-4">
      {/* tabela */}
      <section className={cx(panel, 'overflow-hidden')}>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="bg-zinc-950/60 text-zinc-500 border-b border-zinc-800">
              <tr className="text-left">
                {sortHeader('ITEM', 'item', '', 'item')}
                {sortHeader('Opis / dostawca', 'description', '', 'descriptionSupplier')}
                {sortHeader('RoHS', 'rohs', '', 'rohs')}
                {sortHeader('REACH status', 'reach', '', 'reach')}
                {sortHeader('Data dekl.', 'date', 'whitespace-nowrap', 'date')}
                {sortHeader('Substancje', 'substances', '', 'substances')}
                {sortHeader('Braki', 'missing', '', 'missing')}
                <th className="px-3 py-2.5" />
              </tr>
            </thead>
            <tbody>
              {view.map(({ k, it }) => (
                <tr key={k} onClick={canWrite ? () => onEdit(k, it) : undefined} className={cx('border-t border-zinc-800/70 align-top group', canWrite && 'hover:bg-zinc-800/40 cursor-pointer')}>
                  <td className="px-3 py-2 font-mono whitespace-nowrap text-zinc-100">
                    <div className="flex items-center gap-1.5">{it.i}{it.mod && <span title={`${t('zmieniony ręcznie')} ${new Date(it.mod).toLocaleString(language === 'en' ? 'en-US' : 'pl-PL')}${it.updatedBy ? ` · ${t('Ostatnio edytował: {username}', { username: it.updatedBy })}` : ''}`}><PenLine size={12} className="text-indigo-400" /></span>}</div>
                    {(it.al || []).length > 0 && <div className="text-[10px] text-zinc-500" title={it.al.join(', ')}>{t('alias:')} {it.al[0]}{it.al.length > 1 ? ` +${it.al.length - 1}` : ''}</div>}
                  </td>
                  <td className="px-3 py-2 text-zinc-300 min-w-[260px]">
                    {it.d || <span className="text-zinc-600">—</span>}
                    {it.sup && <div className="text-[10px] text-zinc-500">{it.sup}</div>}
                    {(it.w || []).length > 0 && <div className="text-[10px] text-amber-400/90 truncate max-w-md" title={it.w.join('\n')}>⚠ {it.w[0]}</div>}
                  </td>
                  <td className="px-3 py-2 text-zinc-400 max-w-[180px]"><div className="truncate" title={it.r}>{it.r}</div>
                    {(it.ex || []).length > 0 && <div className="text-[10px] text-orange-300">{t('wyj.')} {it.ex.join(', ')}</div>}</td>
                  <td className="px-3 py-2 text-zinc-400 max-w-[200px]">
                    <div className="truncate" title={reachLabel(it, language)}>{reachLabel(it, language)}</div>
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap text-zinc-500">{it.dt}</td>
                  <td className="px-3 py-2"><div className="flex flex-wrap gap-0.5 max-w-xs">
                    {Object.entries(it.h || {}).map(([id, [s, ev]]) => {
                      const name = substanceName(id, language) || id;
                      return <Chip key={id} className={`${SRCL[s]?.[1]} max-w-44 truncate`} title={`${name}${s === 'p' ? '?' : ''} — ${t(SRCL[s]?.[0])}: ${ev}`}>
                        <span className="truncate">{name}{s === 'p' ? '?' : ''}</span>
                      </Chip>;
                    })}
                  </div></td>
                  <td className="px-3 py-2"><div className="flex flex-wrap gap-0.5">{(it.u || []).map(u => <Chip key={u}>{UL[u]}</Chip>)}</div></td>
                  <td className="px-3 py-2 whitespace-nowrap text-right">
                    {canWrite && <span className="inline-flex gap-1 opacity-40 group-hover:opacity-100 transition-opacity">
                      <button onClick={e => { e.stopPropagation(); onEdit(k, it); }} title={t('Edytuj')} className="p-1.5 rounded-md text-zinc-400 hover:text-indigo-300 hover:bg-zinc-800"><Pencil size={13} /></button>
                      <button onClick={e => { e.stopPropagation(); onDelete(k, it); }} title={t('Usuń')} className="p-1.5 rounded-md text-zinc-400 hover:text-red-300 hover:bg-red-500/10"><Trash2 size={13} /></button>
                    </span>}
                  </td>
                </tr>
              ))}
              {loading && !pageData && (
                <tr>
                  <td colSpan={8} role="status" className="px-3 py-10 text-center text-zinc-400">
                    <span className="inline-flex items-center gap-2"><Loader2 size={15} className="animate-spin" />{t('Wczytywanie…')}</span>
                  </td>
                </tr>
              )}
              {!view.length && !loading && !loadError && (
                <tr><td colSpan={8} className="px-3 py-10 text-center text-zinc-500">
                  <Database size={22} className="mx-auto mb-2 text-zinc-700" />
                  {t('Brak rekordów dla wybranych filtrów.')}
                </td></tr>
              )}
            </tbody>
          </table>
        </div>
        <div className="flex items-center justify-between px-3 py-2 border-t border-zinc-800 bg-zinc-950/40 text-xs text-zinc-500">
          <span>{total ? `${p * PER + 1}–${Math.min(total, (p + 1) * PER)} ${t('z')} ${total}` : '0'}</span>
          <div className="flex items-center gap-1">
            <button className={cx(btnGhost, 'px-2 py-1.5')} disabled={p === 0} onClick={() => setPage(p - 1)}><ChevronLeft size={14} /></button>
            <span className="px-2">{p + 1} / {pages}</span>
            <button className={cx(btnGhost, 'px-2 py-1.5')} disabled={p >= pages - 1} onClick={() => setPage(p + 1)}><ChevronRight size={14} /></button>
          </div>
        </div>
      </section>
      </div>
      {batchReportOpen && <BatchStatusReport onClose={() => setBatchReportOpen(false)} notify={notify} />}
    </div>
  );
}
