import { test } from 'node:test';
import assert from 'node:assert/strict';
import { nextReplyText } from '../src/replyText.ts';

test('a complete reply is revealed progressively and catches up even for long text', () => {
  for (const output of ['На 🍽️ ужин подойдёт суп.', 'Меню на неделю. '.repeat(500)]) {
    let shown = nextReplyText('', output, false);
    assert.ok(shown.length > 0 && shown.length < output.length);
    for (let frame = 0; frame < 100 && shown !== output; frame++) {
      assert.ok(shown.isWellFormed());
      const next = nextReplyText(shown, output, false);
      assert.ok(next.startsWith(shown) && next.length > shown.length);
      shown = next;
    }
    assert.equal(shown, output);
  }
});

test('stream snapshots extend the visible prefix and final corrections replace stale text', () => {
  const first = nextReplyText('', 'Первые блюда', true);
  const second = nextReplyText(first, 'Первые блюда и десерты', true);
  assert.ok(second.startsWith(first) && second.length > first.length);
  assert.equal(nextReplyText(second, 'Только десерты', false), 'Только десерты');
});
