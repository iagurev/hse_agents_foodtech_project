import { useEffect, useState } from 'react';
import { ChevronRight, Plus } from 'lucide-react';
import { api, errorText, number } from '../api';
import { BackHeader, ErrorNote, Loading, Sheet } from '../components/ui';
import { operationId } from '../operationId';
import { positiveNumber } from '../preview';

import type { StockProduct, Usage } from '../api';
type Stock = StockProduct & { amount: number };

const units = { g: 'г', ml: 'мл', pcs: 'шт.' };
export const quantity = (amount: number, unit: StockProduct['unit']) => number(amount, 3) + ' ' + units[unit];

export function Inventory() {
  const [items, setItems] = useState<Stock[]>();
  const [q, setQ] = useState('');
  const [matches, setMatches] = useState<StockProduct[]>();
  const [selected, setSelected] = useState<Stock>();
  const [amount, setAmount] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [editError, setEditError] = useState('');
  useEffect(() => {
    api<Stock[]>('/inventory')
      .then(setItems)
      .catch((e) => setError(errorText(e)));
  }, []);
  useEffect(() => {
    setMatches(undefined);
    if (!q.trim()) return;
    let alive = true;
    const timer = setTimeout(
      () =>
        api<StockProduct[]>('/products/search?q=' + encodeURIComponent(q.trim()))
          .then((rows) => {
            if (alive) setMatches(rows);
          })
          .catch((e) => {
            if (alive) setError(errorText(e));
          }),
      250,
    );
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [q]);
  function edit(product: StockProduct) {
    const current = items?.find((i) => i.product_id === product.product_id);
    setSelected(current ?? { ...product, amount: 0 });
    setAmount(current ? String(current.amount) : '');
    setEditError('');
  }
  async function save(value: number) {
    if (!selected || busy) return;
    setBusy(true);
    try {
      await api('/inventory/' + encodeURIComponent(selected.product_id), 'PUT', {
        amount: value,
        previous: selected.amount,
      });
      const rows = (items ?? []).filter((i) => i.product_id !== selected.product_id);
      if (value > 0) rows.push({ ...selected, amount: value });
      setItems(rows.sort((a, b) => a.name.localeCompare(b.name, 'ru')));
      setSelected(undefined);
      setQ('');
      setError('');
    } catch (e) {
      setEditError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  const searching = !!q.trim();
  const rows = searching ? matches : items;
  const parsed = positiveNumber(amount);
  return (
    <>
      <BackHeader title="Запасы" back="/carts" />
      <div className="page-content stock">
        <input
          type="search"
          aria-label="Найти продукт"
          placeholder="Найти и добавить продукт"
          maxLength={120}
          value={q}
          disabled={!items}
          onChange={(e) => {
            setQ(e.target.value);
            setError('');
          }}
        />
        <ErrorNote text={error} />
        {!rows && !error && <Loading />}
        {rows?.length === 0 && (
          <p>
            {searching
              ? 'Продукт не найден. Попробуйте другое название.'
              : 'Здесь появятся продукты, которые вы отметите как купленные. Можно добавить то, что уже есть дома.'}
          </p>
        )}
        {rows?.map((row) => {
          const current = items?.find((i) => i.product_id === row.product_id);
          return (
            <button key={row.product_id} className="stock-row" onClick={() => edit(row)}>
              <span>{row.name}</span>
              {current ? (
                <>
                  <strong>{quantity(current.amount, row.unit)}</strong>
                  <ChevronRight size={18} />
                </>
              ) : (
                <Plus size={20} />
              )}
            </button>
          );
        })}
      </div>
      {selected && (
        <Sheet title={selected.name} close={() => setSelected(undefined)}>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (parsed) void save(parsed);
            }}
          >
            <label>
              Остаток, {units[selected.unit]}
              <input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
            </label>
            <ErrorNote text={editError} />
            <button className="primary full" disabled={!parsed || busy}>
              Сохранить
            </button>
            {selected.amount > 0 && (
              <button type="button" className="secondary full" disabled={busy} onClick={() => save(0)}>
                Закончилось
              </button>
            )}
          </form>
        </Sheet>
      )}
    </>
  );
}

export function Cooked({ id, servings }: { id: string; servings: number }) {
  const [operation, setOperation] = useState('');
  const [count, setCount] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [report, setReport] = useState<Usage[]>();
  const parsed = positiveNumber(count);
  async function submit() {
    if (!parsed || busy) return;
    setBusy(true);
    try {
      const result = await api<{ items: Usage[] }>('/inventory/consume', 'POST', {
        recipe_id: id,
        servings: parsed,
        operation_id: operation,
      });
      setReport(result.items);
      setError('');
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <button
        className="secondary full"
        disabled={busy}
        onClick={() => {
          setCount(String(servings));
          setOperation(operationId());
          setReport(undefined);
          setError('');
        }}
      >
        Приготовил
      </button>
      {operation && (
        <Sheet
          title={report ? 'Готовка учтена' : 'Списать ингредиенты из запасов?'}
          close={() => setOperation('')}
        >
          {report ? (
            <>
              {report.map((item) => (
                <p key={item.product_id}>
                  {item.name} · списано {quantity(item.used, item.unit)}
                  {item.missing > 0 && ' · не хватило ' + quantity(item.missing, item.unit)}
                </p>
              ))}
              <button className="primary full" onClick={() => setOperation('')}>
                Готово
              </button>
            </>
          ) : (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void submit();
              }}
            >
              <label>
                Сколько порций приготовили?
                <input
                  inputMode="decimal"
                  disabled={busy}
                  value={count}
                  onChange={(e) => setCount(e.target.value)}
                />
              </label>
              <ErrorNote text={error} />
              <button className="primary full" disabled={busy || !parsed}>
                Списать из запасов
              </button>
            </form>
          )}
        </Sheet>
      )}
    </>
  );
}
