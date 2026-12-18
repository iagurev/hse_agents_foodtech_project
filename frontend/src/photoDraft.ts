import type { StockProduct } from './api';

export type Detection = { name: string; product: StockProduct | null; amount: number | null };
export type DraftRow = { name: string; product: StockProduct | null; amount: string };

export function photoDraft(detections: Detection[]): DraftRow[] {
  const totals = new Map<string, DraftRow>();
  const rows: DraftRow[] = [];
  for (const { name, product, amount } of detections) {
    const row = { name, product, amount: amount?.toString() ?? '' };
    if (product && amount !== null) {
      const previous = totals.get(product.product_id);
      if (previous) {
        previous.amount = String(Number((Number(previous.amount) + amount).toFixed(9)));
        continue;
      }
      totals.set(product.product_id, row);
    }
    rows.push(row);
  }
  return rows;
}
