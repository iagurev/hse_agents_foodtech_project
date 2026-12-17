import { useState } from 'react';
import { api, errorText, number } from '../api';
import type { RecipeComparison } from '../api';
import { ErrorNote, ExternalLink } from '../components/ui';

const stores = { vkusvill: 'ВкусВилл', metro: 'METRO' };
const units: Record<string, string> = { g: 'г', ml: 'мл', pcs: 'шт.', kg: 'кг', l: 'л' };
const price = (value: number) => `${number(value, 2)} ₽`;
const observedDate = (value: string) => {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleDateString('ru-RU', { timeZone: 'Europe/Moscow' });
};

export function RecipeStorePrices({ id, servings }: { id: string; servings: number }) {
  const [comparison, setComparison] = useState<RecipeComparison>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const load = async () => {
    setLoading(true);
    setError('');
    try {
      setComparison(
        await api<RecipeComparison>(`/recipes/${encodeURIComponent(id)}/store-prices?servings=${servings}`),
      );
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };
  return (
    <section aria-busy={loading}>
      <h2>Цены в магазинах</h2>
      <p>Оценка покупки по снимкам каталогов. Цены и наличие могли измениться.</p>
      <ErrorNote text={error} />
      {!comparison && (
        <button className="secondary full" onClick={load} disabled={loading}>
          {loading ? 'Подбираем товары…' : 'Сравнить цены в магазинах'}
        </button>
      )}
      {comparison?.stores.map((quote) => (
        <div className="store-price-result" key={quote.store}>
          <h3>{stores[quote.store]}</h3>
          <p>
            Подобрано {quote.matched} из {quote.items.length}
          </p>
          {quote.subtotal_rub !== null && (
            <p>
              <strong>
                {quote.matched === quote.items.length ? 'Всего' : 'Сумма найденных позиций'}:{' '}
                {price(quote.subtotal_rub)}
              </strong>
            </p>
          )}
          <ul className="ingredients">
            {quote.items.map(({ product_id, name, product }) => (
              <li key={product_id} className="store-price-item">
                <div>
                  <strong>{name}</strong>
                  {product ? (
                    <>
                      <div>
                        {product.url ? (
                          <ExternalLink href={product.url}>{product.title}</ExternalLink>
                        ) : (
                          product.title
                        )}
                      </div>
                      <small>
                        {product.sale_unit
                          ? `${number(product.quantity, 3)} ${units[product.sale_unit]}`
                          : `Упаковок: ${number(product.quantity)}${
                              product.package_amount && product.package_unit
                                ? ` по ${number(product.package_amount, 3)} ${units[product.package_unit] ?? product.package_unit}`
                                : ''
                            }`}
                        {product.price_observed_at && ` · цена от ${observedDate(product.price_observed_at)}`}
                        {product.conversion_estimated && ' · пересчёт единиц приблизительный'}
                      </small>
                    </>
                  ) : (
                    <div>Позиция не найдена в снимке</div>
                  )}
                </div>
                {product && <strong>{price(product.cost_rub)}</strong>}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}
