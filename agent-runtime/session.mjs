import { BACKGROUND_CONTEXT as ctx } from '@earendil-works/chord/context';
import { createModels, createProvider } from '@earendil-works/pi-ai';
import { createRegistry, defineExtension, defineTool, Harness } from '@earendil-works/pi-durable';
import { openNodeSqliteStorage } from '@earendil-works/pi-durable/storage/sqlite/node';
import { arr, int, obj, oneOf, opt, str } from '@earendil-works/pi-schema';
import { createInterface } from 'node:readline';
import {
  ALLOWED_OLLAMA_MODELS,
  ALLOWED_STUDIO_MODELS,
  createLocalToolApi,
  DEFAULT_OLLAMA_URL,
  DEFAULT_STUDIO_URL,
} from './studio-api.mjs';

process.umask(0o077);

const sqlitePath = process.argv[2];
if (!sqlitePath) {
  process.stderr.write('Usage: node session.mjs <sqlite_path>\n');
  process.exit(1);
}

const lines = createInterface({ input: process.stdin, crlfDelay: Infinity });
const lineQueue = [];
const lineWaiters = [];
let stdinClosed = false;

lines.on('line', line => {
  if (!line.trim()) return;
  let parsed;
  try {
    parsed = JSON.parse(line);
  } catch (err) {
    process.stderr.write(`Invalid JSON from host: ${err.message}\n`);
    return;
  }
  if (parsed.type === 'tool_result' && pendingCalls.has(parsed.id)) {
    const waiter = pendingCalls.get(parsed.id);
    pendingCalls.delete(parsed.id);
    waiter.resolve(parsed);
    return;
  }
  if (lineWaiters.length > 0) {
    lineWaiters.shift().resolve(parsed);
  } else {
    lineQueue.push(parsed);
  }
});

lines.on('close', () => {
  stdinClosed = true;
  while (lineWaiters.length > 0) {
    lineWaiters.shift().reject(Error('Host stdin closed'));
  }
  for (const waiter of pendingCalls.values()) {
    waiter.reject(Error('Host stdin closed while waiting for tool result'));
  }
  pendingCalls.clear();
});

const pendingCalls = new Map();
let nextRpcId = 1;

function nextMessage() {
  if (lineQueue.length > 0) return Promise.resolve(lineQueue.shift());
  if (stdinClosed) return Promise.reject(Error('Host stdin closed'));
  return new Promise((resolve, reject) => lineWaiters.push({ resolve, reject }));
}

function emit(payload) {
  process.stdout.write(JSON.stringify(payload) + '\n');
}

function callHostTool(name, args) {
  return new Promise((resolve, reject) => {
    if (stdinClosed) {
      reject(Error('Host stdin closed'));
      return;
    }
    const id = nextRpcId++;
    pendingCalls.set(id, { resolve, reject });
    emit({ type: 'tool_call', id, name, args });
  });
}

function buildTool(name, description, parameters, { replay = 'unsafe', terminateOnAccept = false } = {}) {
  return defineTool({
    name,
    description,
    parameters,
    replay,
    executionMode: 'sequential',
    async execute(args) {
      const reply = await callHostTool(name, args);
      const text = typeof reply.text === 'string' ? reply.text : JSON.stringify(reply.data ?? {});
      const isError = !reply.ok || Boolean(reply.isError);
      const result = {
        output: [{ type: 'text', text }],
        isError,
        ...(reply.details !== undefined ? { details: reply.details } : {}),
        ...(terminateOnAccept && reply.terminate === true ? { control: { terminate: true } } : {}),
      };
      return result;
    },
  });
}

function buildExtension(storedOnly = false) {
  return defineExtension({
    name: 'banker-research',
    tools: [
      buildTool(
        'get_investigation_summary',
        'Get the saved verdict, source IDs, remaining budgets, ranked next URLs, and recent actions.',
        obj({}), { replay: 'safe' },
      ),
      buildTool(
        'find_evidence',
        'Locate literal professional terms or the subject name within saved pages and passages. Never fetches URLs.',
        obj({ phrase: opt(str({ minLength: 2, maxLength: 100 })), offset: opt(int({ minimum: 0 })) }),
        { replay: 'safe' },
      ),
      buildTool(
        'compare_claims',
        'Compare competing employer, designation and publisher evidence with source IDs.',
        obj({}), { replay: 'safe' },
      ),
      buildTool(
        'get_case_state',
        'Inspect the current banker investigation state: today_local, today_utc, current_year, recent_years, contact name, recorded firm, known employer domain, remaining paid Brave searches, remaining page reads (or "unlimited"), counts of sources and unread URLs, and queries already attempted.',
        obj({}),
        { replay: 'safe' },
      ),
      buildTool(
        'list_sources',
        'List numbered evidence passages collected so far for this banker, including observed_at, age_days, and year_mentions. Use filter "named" for passages mentioning the banker, "employer" for employer-owned pages, or "all" for everything. Returns rich previews; use read_sources to inspect windows around the named banker.',
        obj({
          filter: opt(oneOf(['named', 'employer', 'all'])),
          offset: opt(int({ minimum: 0 })),
          limit: opt(int({ minimum: 1, maximum: 15 })),
        }),
        { replay: 'safe' },
      ),
      buildTool(
        'read_sources',
        'Read evidence windows around the named person. Up to 8000 characters total. Use offset=0 to begin at the start or next_offset to continue one source.',
        obj({
          source_ids: arr(int({ minimum: 1 }), { minItems: 1, maxItems: 10 }),
          offset: opt(int({ minimum: 0 })),
        }),
        { replay: 'safe' },
      ),
      buildTool(
        'list_unread_pages',
        'List eligible public URLs discovered from archives or searches that have not been opened yet.',
        obj({
          limit: opt(int({ minimum: 1, maximum: 30 })),
        }),
        { replay: 'safe' },
      ),
      buildTool(
        'open_page',
        'Open one eligible public URL (uses cache first; respects read budget and public URL safety policy) and add any extracted passages to the evidence register.',
        obj({
          url: str({ minLength: 8, maxLength: 500 }),
        }),
        { replay: 'unsafe' },
      ),
      buildTool(
        'open_all_eligible_pages',
        'Read a ranked batch of up to four pages initially, then two at a time. Stops early for strong evidence or a conflict. Reassess before requesting another batch.',
        obj({}),
        { replay: 'unsafe' },
      ),
      buildTool(
        'search_brave',
        'Run one materially different public web search via Brave whenever you need fresh evidence, dated proof, or move confirmation (no need to read every unread page or pass check_evidence first). Costs one paid credit from the capped SQLite ledger. Use quoted full name (e.g. "Abhishek Agarwal"). To search an official firm site, use site:<domain> "Full Name" (not a bare domain). ALWAYS use freshness="any" for your first search on a banker so evergreen team pages and profiles are not dropped; reserve freshness="py" or "pm" for follow-up recency checks.',
        obj({
          query: str({ minLength: 3, maxLength: 150 }),
          gap: opt(str({ maxLength: 200 })),
          reason: str({ minLength: 3, maxLength: 200 }),
          freshness: opt(oneOf(['any', 'pw', 'pm', 'py'])),
        }),
        { replay: 'unsafe' },
      ),
      buildTool(
        'check_evidence',
        'Run deterministic evidence verification and return ONE authoritative verdict (status, employer, title, source_ids, basis, next_step) plus title_discrepancies, education_leads, past_work, and recency guidance. Always call this before finish_investigation.',
        obj({}),
        { replay: 'safe' },
      ),
      buildTool(
        'finish_investigation',
        'Submit your final grounded conclusion for human review and end the session. Rejected if status, title, employer, or source_ids violate the evidence rules; inspect the error message and revise or search further if rejected.',
        obj({
          snapshot: opt(str({ maxLength: 128 })),
          status: oneOf(['review', 'corroborated', 'title_lead', 'lead', 'conflict', 'unresolved']),
          employer: str({ maxLength: 120 }),
          title: str({ maxLength: 160 }),
          source_ids: arr(int({ minimum: 1 }), { maxItems: 10 }),
          basis: str({ minLength: 3, maxLength: 900 }),
          stop_reason: str({ minLength: 3, maxLength: 200 }),
        }),
        { replay: 'safe', terminateOnAccept: true },
      ),
      buildTool(
        'propose_claim',
        'Submit an exact employer appointment, staff card or career-change biography for human review. Quote the name and full role verbatim.',
        obj({source_id: int({ minimum: 1 }), employer: str({maxLength: 160}), title: str({maxLength: 180}), quote: str({maxLength: 700})}),
        { replay: 'safe' },
      ),
    ].filter(tool => !storedOnly || ['check_evidence', 'read_sources', 'propose_claim', 'finish_investigation'].includes(tool.name)),
  });
}

async function readAllEntries(conversation) {
  const entries = [];
  let cursor = undefined;
  while (true) {
    const page = await conversation.entries({ order: 'ascending' }, 200, cursor, ctx);
    entries.push(...page.items);
    if (!page.next || page.items.length === 0) break;
    cursor = page.next;
  }
  return entries;
}

function summarizeEntries(entries) {
  const steps = [];
  for (const entry of entries) {
    const modelMsgs = entry.model ?? [];
    for (const msg of modelMsgs) {
      if (msg.role === 'assistant') {
        const text = (msg.content ?? [])
          .filter(c => c.type === 'text')
          .map(c => c.text)
          .join('')
          .trim();
        const calls = (msg.content ?? [])
          .filter(c => c.type === 'toolCall')
          .map(c => ({ id: c.id, name: c.name, arguments: c.arguments, ...(c.argumentsError ? { argumentsError: c.argumentsError } : {}) }));
        steps.push({
          entryId: entry.id,
          role: 'assistant',
          stopReason: msg.stopReason,
          ...(text ? { text: text.slice(0, 4000) } : {}),
          ...(calls.length > 0 ? { toolCalls: calls } : {}),
          ...(msg.usage ? { usage: msg.usage } : {}),
        });
      } else if (msg.role === 'toolResult') {
        const text = (msg.content ?? [])
          .filter(c => c.type === 'text')
          .map(c => c.text)
          .join('')
          .trim();
        steps.push({
          entryId: entry.id,
          role: 'toolResult',
          toolCallId: msg.toolCallId,
          toolName: msg.toolName,
          isError: Boolean(msg.isError),
          text: text.slice(0, 2000),
          ...(msg.durationMs !== undefined ? { durationMs: msg.durationMs } : {}),
        });
      } else if (msg.role === 'user') {
        steps.push({
          entryId: entry.id,
          role: 'user',
          text: (typeof msg.content === 'string' ? msg.content : '').slice(0, 600),
        });
      }
    }
  }
  return steps;
}

function hasAcceptedFinish(entries) {
  for (let i = entries.length - 1; i >= 0; i--) {
    for (const msg of entries[i].model ?? []) {
      if (msg.role === 'toolResult' && msg.toolName === 'finish_investigation' && !msg.isError) {
        return true;
      }
    }
  }
  return false;
}

function lastMessageRole(entries) {
  for (let i = entries.length - 1; i >= 0; i--) {
    const list = entries[i].model ?? [];
    if (list.length > 0) return list[list.length - 1].role;
  }
  return null;
}

async function run() {
  const start = await nextMessage();
  if (start.type !== 'start') throw Error('Expected start message');

  const backend = start.backend === 'ollama' ? 'ollama' : 'studio';
  const modelId = String(start.model || (backend === 'studio' ? 'qwen/qwen3.8-27b' : 'qwen3:4b'));
  const allowed = backend === 'studio' ? ALLOWED_STUDIO_MODELS : ALLOWED_OLLAMA_MODELS;
  if (!allowed.includes(modelId)) throw Error(`Disallowed model for ${backend}: ${modelId}`);

  const targetModel = backend === 'studio' ? (start.instance || process.env.IA_STUDIO_INSTANCE || '') : modelId;
  if (backend === 'studio' && !targetModel) throw Error('Missing loaded LM Studio instance ID');

  const baseUrl = start.baseUrl || (backend === 'studio' ? DEFAULT_STUDIO_URL : DEFAULT_OLLAMA_URL);
  const contextWindow = Number.isInteger(start.contextWindow) && start.contextWindow >= 2048 ? start.contextWindow : 8192;
  const maxTokens = Number.isInteger(start.maxTokens) && start.maxTokens >= 128 ? start.maxTokens : 2048;
  const maxTurns = Number.isInteger(start.maxTurns) && start.maxTurns >= 1 ? start.maxTurns : 200;
  const requestId = String(start.requestId || 'session');
  const prompt = String(start.prompt || '');
  const instructions = String(start.instructions || '');
  const disableReasoning = start.disableReasoning !== false;

  const registry = createRegistry();
  const competitor = start.workflow === 'competitor-replay';
  const ext = competitor
    ? (await import('./competitor-replay.mjs')).competitorExtension(buildTool)
    : buildExtension(start.storedEvidenceOnly === true);
  registry.install(ext);

  let assistantTurn = 0;
  const models = createModels();
  models.setProvider(
    createProvider({
      id: backend,
      name: backend,
      baseUrl,
      auth: { apiKey: { name: 'Local', resolve: async () => ({ auth: { apiKey: 'local' } }) } },
      models: [
        {
          id: modelId,
          name: modelId,
          api: 'openai-completions',
          provider: backend,
          baseUrl,
          reasoning: false,
          input: ['text'],
          cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
          contextWindow,
          maxTokens,
        },
      ],
      api: createLocalToolApi({
        structuredTools: backend === "ollama" && start.storedEvidenceOnly === true,
        backend,
        baseUrl,
        targetModel,
        maxTokens,
        disableReasoning,
        timeoutMs: Number.isInteger(start.timeoutMs) ? start.timeoutMs : 180000,
        onAssistant: message => {
          assistantTurn += 1;
          const text = (message.content ?? [])
            .filter(part => part.type === 'text')
            .map(part => part.text)
            .join('')
            .trim();
          const toolCalls = (message.content ?? [])
            .filter(part => part.type === 'toolCall')
            .map(part => ({
              id: part.id,
              name: part.name,
              arguments: part.arguments,
              ...(part.argumentsError ? { argumentsError: part.argumentsError } : {}),
            }));
          emit({
            type: 'assistant',
            turn: assistantTurn,
            stopReason: message.stopReason,
            text,
            toolCalls,
            usage: message.usage,
            ...(message.errorMessage ? { errorMessage: message.errorMessage } : {}),
            durationMs: Date.now() - message.timestamp,
          });
        },
      }),
    }),
  );

  const storage = await openNodeSqliteStorage(sqlitePath);
  const harness = await Harness.open(
    storage,
    {
      models,
      registry,
      settings: {
        extensions: [ext],
        toolExecution: 'sequential',
        retry: { enabled: false, maxRetries: 0, baseDelayMs: 500 },
        compaction: { enabled: false },
      },
    },
    ctx,
  );

  try {
    const root = await harness.root(ctx, {
      agent: {
        model: { provider: backend, modelId },
        instructions,
        maxTurns,
      },
    });
    await root.configure(
      {
        model: { provider: backend, modelId },
        instructions,
        maxTurns,
      },
      ctx,
    );

    const existing = await readAllEntries(root);
    let submission = null;
    let result = null;
    let reused = false;

    if (start.resumeAccepted !== false && existing.length > 0 && hasAcceptedFinish(existing)) {
      reused = true;
      result = { status: 'done', reason: 'already_finished' };
    } else if (existing.length > 0 && start.resume !== false) {
      const tailRole = lastMessageRole(existing);
      if (tailRole === 'user' || tailRole === 'toolResult') {
        submission = await root.submit({ type: 'continue', requestId: `${requestId}-continue-${existing.length}` }, ctx);
      } else {
        submission = await root.submit(
          {
            type: 'input',
            content:
              competitor ? 'Continue the saved competitor investigation. Review evidence before finishing.' : 'Continue this banker investigation from the tool results above. Do not repeat completed searches or page reads. Call check_evidence, then call finish_investigation once ready.',
            requestId: `${requestId}-resume-${existing.length}`,
          },
          ctx,
        );
      }
      result = await submission.wait(ctx);
    } else {
      submission = await root.submit({ type: 'input', content: prompt, requestId }, ctx);
      result = await submission.wait(ctx);
    }

    const entries = await readAllEntries(root);
    const usage = await harness.usage(ctx);
    const transcript = summarizeEntries(entries);
    const accepted = hasAcceptedFinish(entries);
    const toolCalls = transcript.reduce((n, item) => n + (item.role === 'toolResult' ? 1 : 0), 0);
    let lastError = null;
    for (let i = entries.length - 1; i >= 0; i--) {
      for (const msg of entries[i].model ?? []) {
        if (msg.role === 'assistant' && msg.stopReason === 'error' && msg.errorMessage) {
          lastError = msg.errorMessage;
          break;
        }
      }
      if (lastError) break;
    }

    emit({
      type: 'done',
      status: result?.status ?? 'done',
      ...(result?.reason ? { reason: result.reason } : {}),
      ...(result?.detail ? { detail: result.detail } : {}),
      ...(lastError && !accepted ? { errorMessage: lastError } : {}),
      accepted,
      reused,
      requestId,
      submissionId: submission?.id ?? null,
      conversationId: root.id,
      entryCount: entries.length,
      toolCalls,
      usage,
      transcript,
    });
  } finally {
    await harness.close(ctx);
    lines.close();
  }
}

run().catch(err => {
  emit({ type: 'error', error: err?.message || String(err) });
  process.stderr.write((err?.stack || String(err)) + '\n');
  lines.close();
  process.exit(1);
});
