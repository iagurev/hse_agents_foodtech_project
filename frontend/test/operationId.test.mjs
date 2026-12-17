import { test } from 'node:test';
import assert from 'node:assert/strict';
import { operationId } from '../src/operationId.ts';

test('LAN operation ids remain UUIDv4 without randomUUID', () => {
  const source = { getRandomValues: (buffer) => buffer.fill(0xff) };
  assert.equal(operationId(source), 'ffffffff-ffff-4fff-bfff-ffffffffffff');
  const local = { getRandomValues: crypto.getRandomValues.bind(crypto) };
  assert.notEqual(operationId(local), operationId(local));
  assert.match(operationId(), /^[a-f0-9-]{36}$/);
});
