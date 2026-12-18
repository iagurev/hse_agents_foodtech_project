import type { RecipeCoverage } from '../api';

const units = { g: 'г', ml: 'мл', pcs: 'шт.' };

export function StockNote({ coverage }: { coverage: RecipeCoverage }) {
  const missing = coverage.missing.map(
    (item) =>
      `${item.name} — ${item.amount.toLocaleString('ru-RU', { maximumSignificantDigits: 6 })} ${units[item.unit]}`,
  );
  return (
    <span className="stock-note">
      В запасах {coverage.percent.toLocaleString('ru-RU')}% на {coverage.servings.toLocaleString('ru-RU')}{' '}
      порц.
      {missing.length > 0 && <span>Докупить {missing.join(', ')}</span>}
    </span>
  );
}
