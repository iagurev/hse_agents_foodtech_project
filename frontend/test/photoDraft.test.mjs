import { test } from 'node:test';
import assert from 'node:assert/strict';
import { photoDraft } from '../src/photoDraft.ts';

test('sum independent photos by catalog ID and preserve incomplete rows', () => {
  const product = { product_id: 'milk', unit: 'ml', name: 'Молоко' };
  const milk = { name: 'Молоко', product, amount: 500 };
  const rows = photoDraft([milk, { ...milk, name: 'Молоко 3%', amount: 250 }, { ...milk, amount: null },
    { name: 'Сыр', product: null, amount: null }]);
  assert.deepEqual(rows.map(row => row.amount), ['750', '', '']);
  assert.equal(rows[2].name, 'Сыр');
});
