/**
 * The TOON envelope is the contract between the MCP server and this extension:
 * a change there must fail here, not surface as `undefined` in the editor.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { encode } from '@toon-format/toon';
import { decodeToolText } from '../src/mcp';

test('a wrapped result is unwrapped', () => {
  const text = encode({ result: { target: 'src/a.py', callers: [], callees: [] } });
  assert.deepEqual(decodeToolText(text), { target: 'src/a.py', callers: [], callees: [] });
});

test('a bare list round-trips through the envelope', () => {
  const text = encode({ result: ['src/a.py', 'src/b.py'] });
  assert.deepEqual(decodeToolText(text), ['src/a.py', 'src/b.py']);
});

test('a payload without the envelope is returned as-is', () => {
  const text = encode(['src/a.py']);
  assert.deepEqual(decodeToolText(text), ['src/a.py']);
});

test('the shape the server returns for imported_by decodes to a path list', () => {
  // Captured from aletheore 0.15.0: `result[3]: src/aletheore/cli.py,...`
  const text = 'result[3]: src/aletheore/cli.py,src/aletheore/shield/guard_evidence.py,src/aletheore/tool_router.py';
  assert.deepEqual(decodeToolText(text), [
    'src/aletheore/cli.py',
    'src/aletheore/shield/guard_evidence.py',
    'src/aletheore/tool_router.py',
  ]);
});
