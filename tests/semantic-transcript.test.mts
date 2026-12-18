import test from 'node:test';
import assert from 'node:assert/strict';
import { buildTranscript } from '../web/src/transcript.ts';

test('semantic tool calls render concise domain-specific summaries instead of raw JSON', () => {
  const events = [
    { seq: 1, type: 'tool_execution_start', payload: { toolName: 'semantic_map', args: { clusters: 6 } } },
    { seq: 2, type: 'tool_execution_end', payload: { toolName: 'semantic_map', result: { details: { clusters: [] } } } },
    { seq: 3, type: 'tool_execution_start', payload: { toolName: 'semantic_navigate', args: { mode: 'bridge', nodeId: 'n-1111111111', targetId: 'n-2222222222' } } },
    { seq: 4, type: 'tool_execution_end', payload: { toolName: 'semantic_navigate', result: { details: { hits: [{ id: 'n-3333333333', name: 'authenticated_checkout' }] } } } },
    { seq: 5, type: 'tool_execution_start', payload: { toolName: 'semantic_navigate', args: { mode: 'steer', toward: ['n-1111111111'], away: ['n-2222222222'] } } },
    { seq: 6, type: 'tool_execution_end', payload: { toolName: 'semantic_navigate', result: { details: { hits: [] } } } },
    { seq: 7, type: 'tool_execution_start', payload: { toolName: 'semantic_navigate', args: { mode: 'graph', nodeId: 'n-1111111111', relation: 'calls' } } },
    { seq: 8, type: 'tool_execution_end', payload: { toolName: 'semantic_navigate', result: { details: { outgoing: [], incoming: [] } } } },
    { seq: 9, type: 'tool_execution_start', payload: { toolName: 'semantic_expand', args: { nodeIds: ['n-1111111111'], level: 'full', startLine: 120 } } },
    { seq: 10, type: 'tool_execution_end', payload: { toolName: 'semantic_expand', result: { details: { nodes: [] } } } },
    { seq: 11, type: 'tool_execution_start', payload: { toolName: 'semantic_recall', args: {} } },
    { seq: 12, type: 'tool_execution_end', payload: { toolName: 'semantic_recall', result: { details: { turns: [] } } } },
  ];

  const items = buildTranscript(events as any);
  assert.equal(items.length, 6);
  assert.equal((items[0] as any).detail, '6 clusters');
  assert.equal((items[1] as any).detail, 'bridge n-1111111111 ↔ n-2222222222');
  assert.equal((items[2] as any).detail, 'steer +[n-1111111111] −[n-2222222222]');
  assert.equal((items[3] as any).detail, 'graph n-1111111111 (calls)');
  assert.equal((items[4] as any).detail, 'full @L120 · n-1111111111');
  assert.equal((items[5] as any).detail, 'recent compacted turns');
});
