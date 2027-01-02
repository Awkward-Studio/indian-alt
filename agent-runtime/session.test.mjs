import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';

function runSession(sqlitePath, mockPath, startPayload, toolHandler) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ['--import', mockPath, 'session.mjs', sqlitePath], {
      cwd: import.meta.dirname,
      stdio: ['pipe', 'pipe', 'pipe'],
      env: { PATH: process.env.PATH },
    });
    let stderr = '';
    let done = null;
    const calls = [];
    const assistants = [];
    child.stderr.on('data', chunk => {
      stderr += chunk.toString();
    });
    const rl = createInterface({ input: child.stdout, crlfDelay: Infinity });
    rl.on('line', line => {
      if (!line.trim()) return;
      const msg = JSON.parse(line);
      if (msg.type === 'assistant') {
        assistants.push(msg);
      } else if (msg.type === 'tool_call') {
        calls.push(msg);
        Promise.resolve(toolHandler(msg))
          .then(res => child.stdin.write(JSON.stringify({ type: 'tool_result', id: msg.id, ...res }) + '\n'))
          .catch(err =>
            child.stdin.write(
              JSON.stringify({ type: 'tool_result', id: msg.id, ok: false, isError: true, text: err.message }) + '\n',
            ),
          );
      } else if (msg.type === 'done' || msg.type === 'error') {
        done = msg;
      }
    });
    child.on('error', reject);
    child.on('close', code => {
      resolve({ code, stderr, done, calls, assistants });
    });
    child.stdin.write(JSON.stringify(startPayload) + '\n');
  });
}

test('single Pi Durable session runs multi-turn tool loop and terminates cleanly on finish_investigation', async t => {
  const dir = mkdtempSync(join(tmpdir(), 'pi-session-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const mock = join(dir, 'mock-studio.mjs');
  writeFileSync(
    mock,
    `
    let turn = 0;
    globalThis.fetch = async (url, init) => {
      if (url !== 'http://192.168.1.35:1234/v1/chat/completions' || init.redirect !== 'error') {
        throw Error('Unexpected URL or redirect mode: ' + url);
      }
      const body = JSON.parse(init.body);
      if (body.reasoning_effort !== 'none') throw Error('Expected reasoning_effort none');
      if (!Array.isArray(body.tools) || body.tools.length < 7) throw Error('Missing registered tools');
      turn += 1;
      if (turn === 1) {
        return Response.json({
          id: 'r1',
          model: 'loaded-27b',
          usage: { prompt_tokens: 100, completion_tokens: 20 },
          choices: [{
            finish_reason: 'tool_calls',
            message: {
              role: 'assistant',
              content: null,
              tool_calls: [{ id: 'c1', type: 'function', function: { name: 'get_case_state', arguments: '{}' } }],
            },
          }],
        });
      }
      if (turn === 2) {
        const last = body.messages[body.messages.length - 1];
        if (last.role !== 'tool' || !last.content.includes('Elm Capital')) {
          throw Error('Tool result missing from next turn: ' + JSON.stringify(last));
        }
        return Response.json({
          id: 'r2',
          model: 'loaded-27b',
          usage: { prompt_tokens: 150, completion_tokens: 25 },
          choices: [{
            finish_reason: 'tool_calls',
            message: {
              role: 'assistant',
              content: null,
              tool_calls: [{
                id: 'c2',
                type: 'function',
                function: {
                  name: 'finish_investigation',
                  arguments: JSON.stringify({
                    status: 'review',
                    employer: 'Elm Capital',
                    title: 'Director',
                    source_ids: [1],
                    basis: 'Official staff entry matches.',
                    stop_reason: 'Verified employer listing',
                  }),
                },
              }],
            },
          }],
        });
      }
      throw Error('Should have terminated after finish_investigation');
    };
    `,
  );

  const dbPath = join(dir, 'banker.sqlite3');
  const start = {
    type: 'start',
    backend: 'studio',
    model: 'qwen/qwen3.8-27b',
    instance: 'loaded-27b',
    requestId: 'req-1',
    instructions: 'Investigate the banker using tools.',
    prompt: 'Investigate Ria Das at Elm Capital.',
    maxTurns: 8,
  };

  const first = await runSession(dbPath, mock, start, msg => {
    if (msg.name === 'get_case_state') {
      return { ok: true, text: JSON.stringify({ name: 'Ria Das', recorded_firm: 'Elm Capital', remaining_paid: 2 }) };
    }
    if (msg.name === 'finish_investigation') {
      return { ok: true, terminate: true, text: JSON.stringify({ accepted: true, status: 'review' }) };
    }
    return { ok: false, isError: true, text: 'Unexpected tool' };
  });

  assert.equal(first.code, 0, first.stderr);
  assert.equal(first.done.status, 'done');
  assert.equal(first.done.accepted, true);
  assert.equal(first.done.reused, false);
  assert.equal(first.done.toolCalls, 2);
  assert.equal(first.calls.length, 2);
  assert.equal(first.assistants.length, 2);
  assert.equal(first.assistants[0].turn, 1);
  assert.equal(first.assistants[0].toolCalls[0].name, 'get_case_state');
  assert.equal(first.done.usage.models['studio/qwen/qwen3.8-27b'].totalTokens, 295);

  // Reopening the same SQLite DB returns the completed session without calling LM Studio again.
  const offlineMock = join(dir, 'mock-offline.mjs');
  writeFileSync(
    offlineMock,
    `globalThis.fetch = async () => { throw Error('Should not hit network on completed session'); };`,
  );
  const second = await runSession(dbPath, offlineMock, start, () => {
    throw Error('Should not invoke tools on completed session');
  });
  assert.equal(second.code, 0, second.stderr);
  assert.equal(second.done.reused, true);
  assert.equal(second.done.accepted, true);
  assert.equal(second.done.toolCalls, 2);
  assert.equal(second.done.entryCount, first.done.entryCount);
});

test('rejected finish_investigation returns error to model so it can correct inside the same session', async t => {
  const dir = mkdtempSync(join(tmpdir(), 'pi-session-retry-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const mock = join(dir, 'mock-retry.mjs');
  writeFileSync(
    mock,
    `
    let turn = 0;
    globalThis.fetch = async (url, init) => {
      const body = JSON.parse(init.body);
      turn += 1;
      if (turn === 1) {
        return Response.json({
          id: 't1',
          usage: { prompt_tokens: 50, completion_tokens: 15 },
          choices: [{
            finish_reason: 'tool_calls',
            message: {
              role: 'assistant',
              content: null,
              tool_calls: [{
                id: 'f1',
                type: 'function',
                function: {
                  name: 'finish_investigation',
                  arguments: JSON.stringify({
                    status: 'review',
                    employer: 'Elm Capital',
                    title: 'CEO',
                    source_ids: [1],
                    basis: 'Guess.',
                    stop_reason: 'Done',
                  }),
                },
              }],
            },
          }],
        });
      }
      if (turn === 2) {
        const last = body.messages[body.messages.length - 1];
        if (!last.content.includes('Unsupported title')) throw Error('Missing rejection feedback');
        return Response.json({
          id: 't2',
          usage: { prompt_tokens: 80, completion_tokens: 15 },
          choices: [{
            finish_reason: 'tool_calls',
            message: {
              role: 'assistant',
              content: null,
              tool_calls: [{
                id: 'f2',
                type: 'function',
                function: {
                  name: 'finish_investigation',
                  arguments: JSON.stringify({
                    status: 'lead',
                    employer: 'Elm Capital',
                    title: '',
                    source_ids: [1],
                    basis: 'Only snippet available.',
                    stop_reason: 'Exhausted',
                  }),
                },
              }],
            },
          }],
        });
      }
      throw Error('Unexpected turn ' + turn);
    };
    `,
  );

  const dbPath = join(dir, 'retry.sqlite3');
  const start = {
    type: 'start',
    backend: 'studio',
    model: 'qwen/qwen3.8-27b',
    instance: 'loaded-27b',
    requestId: 'req-retry',
    instructions: 'Be honest.',
    prompt: 'Check Ria Das.',
    maxTurns: 6,
  };
  let attempts = 0;
  const run = await runSession(dbPath, mock, start, msg => {
    assert.equal(msg.name, 'finish_investigation');
    attempts += 1;
    if (attempts === 1) {
      return { ok: false, isError: true, terminate: false, text: 'Unsupported title: CEO is not in source 1.' };
    }
    return { ok: true, terminate: true, text: JSON.stringify({ accepted: true, status: 'lead' }) };
  });

  assert.equal(run.code, 0, run.stderr);
  assert.equal(run.done.accepted, true);
  assert.equal(attempts, 2);
  assert.equal(run.done.toolCalls, 2);
});

test('interrupted session resumes from committed tool results without repeating earlier tools', async t => {
  const dir = mkdtempSync(join(tmpdir(), 'pi-session-resume-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const failMock = join(dir, 'mock-fail.mjs');
  writeFileSync(
    failMock,
    `
    let turn = 0;
    globalThis.fetch = async () => {
      turn += 1;
      if (turn === 1) {
        return Response.json({
          id: 'r1',
          usage: { prompt_tokens: 40, completion_tokens: 15 },
          choices: [{
            finish_reason: 'tool_calls',
            message: {
              role: 'assistant',
              content: null,
              tool_calls: [{ id: 'c1', type: 'function', function: { name: 'get_case_state', arguments: '{}' } }],
            },
          }],
        });
      }
      return new Response('temporary outage', { status: 500 });
    };
    `,
  );
  const dbPath = join(dir, 'resume.sqlite3');
  const start = {
    type: 'start',
    backend: 'studio',
    model: 'qwen/qwen3.8-27b',
    instance: 'loaded-27b',
    requestId: 'req-resume',
    instructions: 'Investigate.',
    prompt: 'Check Ria Das.',
    maxTurns: 8,
  };
  let firstCalls = 0;
  const first = await runSession(dbPath, failMock, start, msg => {
    firstCalls += 1;
    assert.equal(msg.name, 'get_case_state');
    return { ok: true, text: JSON.stringify({ name: 'Ria Das', remaining_paid_searches: 1 }) };
  });
  assert.equal(first.code, 0, first.stderr);
  assert.equal(first.done.accepted, false);
  assert.equal(firstCalls, 1);

  const resumeMock = join(dir, 'mock-resume.mjs');
  writeFileSync(
    resumeMock,
    `
    globalThis.fetch = async (_url, init) => {
      const body = JSON.parse(init.body);
      const sawTool = body.messages.some(m => m.role === 'tool' && m.content.includes('Ria Das'));
      if (!sawTool) throw Error('Expected persisted tool result on resume');
      return Response.json({
        id: 'r2',
        usage: { prompt_tokens: 90, completion_tokens: 20 },
        choices: [{
          finish_reason: 'tool_calls',
          message: {
            role: 'assistant',
            content: null,
            tool_calls: [{
              id: 'c2',
              type: 'function',
              function: {
                name: 'finish_investigation',
                arguments: JSON.stringify({
                  status: 'unresolved',
                  employer: '',
                  title: '',
                  source_ids: [],
                  basis: 'No matching source.',
                  stop_reason: 'Exhausted',
                }),
              },
            }],
          },
        }],
      });
    };
    `,
  );
  const resumedTools = [];
  const second = await runSession(dbPath, resumeMock, start, msg => {
    resumedTools.push(msg.name);
    assert.equal(msg.name, 'finish_investigation');
    return { ok: true, terminate: true, text: JSON.stringify({ accepted: true, status: 'unresolved' }) };
  });
  assert.equal(second.code, 0, second.stderr);
  assert.equal(second.done.accepted, true);
  assert.deepEqual(resumedTools, ['finish_investigation']);
  assert.equal(second.done.toolCalls, 2);
});

test('empty optional search gap reaches the host without validation failure', async t => {
  const dir = mkdtempSync(join(tmpdir(), 'pi-gap-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const mock = join(dir, 'mock.mjs');
  writeFileSync(mock, `
    globalThis.fetch = async () => Response.json({
      choices: [{finish_reason:'tool_calls', message:{role:'assistant', content:null,
        tool_calls:[{id:'s1',type:'function',function:{name:'search_brave',
          arguments:JSON.stringify({query:'Ria Das Elm Capital',reason:'Verify the employer',gap:''})}}]}}]
    });
  `);
  const result = await runSession(join(dir,'gap.sqlite3'), mock, {
    type:'start', backend:'studio', model:'qwen/qwen3.5-9b', instance:'mock',
    instructions:'Test search', prompt:'Try search', maxTurns:1,
  }, () => ({ok:true,text:'{}'}));
  assert.equal(result.code,0,result.stderr);
  assert.equal(result.calls[0]?.name,'search_brave');
  assert.equal(result.calls[0]?.args.gap,'');
});
