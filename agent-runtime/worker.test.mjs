import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

test('only local inference, same request reopens without a second generation', t => {
  const dir = mkdtempSync(join(tmpdir(), 'pi-test-'));
  t.after(() => rmSync(dir, {recursive:true, force:true}));
  const mock = join(dir,'mock.mjs');
  writeFileSync(mock, `
    globalThis.fetch = async (url) => {
      if (!String(url).startsWith('http://127.0.0.1:11434/v1/') || process.env.OFFLINE) process.exit(91);
      const chunk = {id:'test',model:'qwen2.5:1.5b',object:'chat.completion.chunk',created:1,
        choices:[{index:0,delta:{role:'assistant',content:'profile'},finish_reason:'stop'}]};
      return new Response('data: '+JSON.stringify(chunk)+'\\n\\ndata: [DONE]\\n\\n',
        {headers:{'Content-Type':'text/event-stream'}});
    };
  `);
  function run(options, offline='') {
    return spawnSync(process.execPath,['--import',mock,'worker.mjs',join(dir,'test.sqlite3')],{
      input:JSON.stringify({options}), encoding:'utf8', timeout:8000,env:{OFFLINE:offline},
    });
  }
  const options = ['profile','employer'];
  const first = run(options);
  assert.equal(first.status,0,first.stderr);
  assert.equal(JSON.parse(first.stdout).action,'profile');
  const reopened = run(options,'yes');
  assert.equal(reopened.status,0,reopened.stderr);
  assert.equal(reopened.stdout,first.stdout);
  assert.equal(run(['profile','arbitrary_url'],'yes').status,1);
});

test('read-first uses native structured Ollama and validates the returned choice', t => {
  const dir = mkdtempSync(join(tmpdir(), 'pi-native-'));
  t.after(() => rmSync(dir, {recursive:true, force:true}));
  const mock = join(dir,'mock.mjs');
  writeFileSync(mock, `
    globalThis.fetch = async (url, init) => {
      if (url !== 'http://127.0.0.1:11434/api/chat' || process.env.OFFLINE) process.exit(91);
      const body = JSON.parse(init.body);
      if (body.think !== false || body.model !== 'qwen3:4b' ||
          body.format.properties.action.enum.includes('profile')) process.exit(92);
      return Response.json({message:{content:JSON.stringify({action:'history'})}});
    };
  `);
  function call(offline) {
    return spawnSync(process.execPath,['--import',mock,'worker.mjs',join(dir,'test.sqlite3')],{
      input:JSON.stringify({model:'qwen3:4b',pageSignals:{role:true},options:['filing','history']}),
      encoding:'utf8', timeout:8000, env:{OFFLINE:offline},
    });
  }
  const first = call('');
  assert.equal(first.status,0,first.stderr);
  assert.equal(JSON.parse(first.stdout).action,'history');
  assert.equal(call('yes').stdout,first.stdout);
});

test('offline research uses a local structured reply and resumes from durable storage', t => {
  const dir = mkdtempSync(join(tmpdir(), 'pi-research-'));
  t.after(() => rmSync(dir, {recursive:true, force:true}));
  const mock = join(dir,'mock.mjs');
  writeFileSync(mock, `
    globalThis.fetch = async (url, init) => {
      if (url !== 'http://127.0.0.1:11434/api/chat' || process.env.OFFLINE ||
          init.redirect !== 'error') process.exit(91);
      const body = JSON.parse(init.body);
      if (body.format.properties.title.type !== 'string' ||
          body.messages[0].content !== 'Saved page') process.exit(92);
      return Response.json({message:{content:'{"title":"Partner"}'}});
    };`);
  const request = {mode:'offline-research',model:'qwen3:4b',prompt:'Saved page',
    schema:{type:'object',properties:{title:{type:'string'}}}};
  function call(input, offline='') {
    return spawnSync(process.execPath,['--import',mock,'worker.mjs',join(dir,'test.sqlite3')],{
      input:JSON.stringify(input),encoding:'utf8',timeout:10000,env:{OFFLINE:offline},
    });
  }
  const first = call(request);
  assert.equal(first.status,0,first.stderr);
  assert.deepEqual(JSON.parse(first.stdout).result,{title:'Partner'});
  assert.equal(call(request,'yes').stdout,first.stdout);
  assert.equal(call({...request, model:'cloud'},'yes').status,1);
  assert.equal(call({...request, schema:null},'yes').status,1);
});

test('Studio research needs a loaded instance and reopens offline', t => {
  const dir = mkdtempSync(join(tmpdir(), 'pi-studio-'));
  t.after(() => rmSync(dir, {recursive:true, force:true}));
  const mock = join(dir, 'mock.mjs');
  writeFileSync(mock, `
    globalThis.fetch = async (url, init) => {
      if (url !== 'http://192.168.1.35:1234/v1/chat/completions' ||
          process.env.OFFLINE || init.redirect !== 'error') process.exit(91);
      const body = JSON.parse(init.body);
      if (body.model !== 'loaded-id' || body.response_format.json_schema.schema.properties.title.type !== 'string') process.exit(92);
      return Response.json({choices:[{message:{content:'{"title":"Partner"}'}}]});
    };`);
  function run(instance, offline = '') {
    return spawnSync(process.execPath, ['--import',mock,'worker.mjs',join(dir,'test.sqlite3')], {
      input:JSON.stringify({mode:'offline-research',model:'qwen/qwen3.8-27b',prompt:'Saved page',
        schema:{type:'object',properties:{title:{type:'string'}}}}),
      encoding:'utf8',timeout:10000,env:{IA_STUDIO_INSTANCE:instance,OFFLINE:offline},
    });
  }
  assert.equal(run('', 'yes').status, 1);
  const first = run('loaded-id');
  assert.equal(first.status, 0, first.stderr);
  assert.deepEqual(JSON.parse(first.stdout).result, {title:'Partner'});
  assert.equal(run('loaded-id', 'yes').stdout, first.stdout);
});

test('native Studio disables reasoning, rejects reasoning output and sends no tools', async () => {
  const {plannerApi} = await import('./ollama.mjs');
  const original = globalThis.fetch;
  const previous = process.env.IA_STUDIO_NATIVE;
  process.env.IA_STUDIO_NATIVE = 'off';
  try {
    const model = {id:'qwen3.5-2b',provider:'studio',cost:{}};
    const api = plannerApi('Choose a page.',[],{type:'object'},'loaded');
    for (const unexpected of [false,true]) {
      let request;
      globalThis.fetch = async (url, init) => {
        request = [url,JSON.parse(init.body)];
        const output = [{type:'message',content:'{"action":"hold"}'}];
        if (unexpected) output.unshift({type:'reasoning',content:'unexpected'});
        return Response.json({output});
      };
      const reply = await api.stream(model,{}).result();
      assert.equal(request[0],'http://192.168.1.35:1234/api/v1/chat');
      assert.equal(request[1].reasoning,'off');
      assert.equal(request[1].store,false);
      assert.equal(request[1].tools,undefined);
      assert.equal(reply.stopReason,unexpected ? 'error' : 'stop');
    }
  } finally {
    globalThis.fetch = original;
    if (previous===undefined) delete process.env.IA_STUDIO_NATIVE;
    else process.env.IA_STUDIO_NATIVE = previous;
  }
});
