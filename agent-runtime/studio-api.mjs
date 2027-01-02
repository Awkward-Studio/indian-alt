import { createAssistantMessageEventStream } from '@earendil-works/pi-ai';
import { getCurrentSystemMessage, getCurrentTools } from '@earendil-works/pi-ai/utils/transcript';
import { contentText, getSystemMessageText } from '@earendil-works/pi-ai/utils/text';

export const ALLOWED_STUDIO_MODELS = [
  'qwen/qwen3.8-27b',
  'prism-ml/bonsai-27b',
  'qwen3.5-2b',
  'qwen/qwen3-vl-4b-instruct',
  'qwen/qwen3.5-9b',
  'google/gemma-4-e4b',
  'google/gemma-4-26b-a4b-qat',
  'qwen/qwen3.6-35b-a3b',
];

export const ALLOWED_OLLAMA_MODELS = [
  'qwen3:4b',
  'qwen3-vl:4b',
  'granite4:3b',
  'gemma4:e2b',
  'qwen2.5:1.5b',
];

export const DEFAULT_STUDIO_URL = 'http://192.168.1.35:1234';
export const DEFAULT_OLLAMA_URL = 'http://127.0.0.1:11434';

function toolDefs(messages) {
  return getCurrentTools(messages).map(tool => ({
    type: 'function',
    function: {
      name: tool.name,
      description: tool.description,
      parameters: JSON.parse(JSON.stringify(tool.parameters)),
    },
  }));
}

export function convertMessages(contextMessages) {
  const out = [];
  const head = getCurrentSystemMessage(contextMessages);
  if (head) {
    const text = getSystemMessageText(head);
    if (text) out.push({ role: 'system', content: text });
  }
  for (const msg of contextMessages) {
    if (msg.role === 'system') continue;
    if (msg.role === 'user') {
      const content = typeof msg.content === 'string' ? msg.content : contentText(msg.content);
      out.push({ role: 'user', content });
      continue;
    }
    if (msg.role === 'assistant') {
      const text = msg.content
        .filter(part => part.type === 'text')
        .map(part => part.text)
        .join('')
        .trim();
      const calls = msg.content
        .filter(part => part.type === 'toolCall')
        .map(part => ({
          id: part.id,
          type: 'function',
          function: {
            name: part.name,
            arguments: JSON.stringify(part.arguments ?? {}),
          },
        }));
      if (calls.length > 0) {
        out.push({ role: 'assistant', content: text || null, tool_calls: calls });
      } else if (text) {
        out.push({ role: 'assistant', content: text });
      }
      continue;
    }
    if (msg.role === 'toolResult') {
      out.push({
        role: 'tool',
        tool_call_id: msg.toolCallId,
        name: msg.toolName,
        content: contentText(msg.content) || (msg.isError ? 'Tool returned an error.' : ''),
      });
    }
  }
  return out;
}

function parseArguments(raw) {
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
    return { arguments: raw };
  }
  const text = typeof raw === 'string' && raw.trim() ? raw.trim() : '{}';
  try {
    const parsed = JSON.parse(text);
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      return { arguments: parsed };
    }
    return {
      arguments: {},
      argumentsError: `Tool arguments must be a JSON object, got: ${text.slice(0, 300)}`,
    };
  } catch (err) {
    return {
      arguments: {},
      argumentsError: `Invalid JSON tool arguments (${err.message}): ${text.slice(0, 300)}`,
    };
  }
}

export function createLocalToolApi({
  backend,
  baseUrl,
  targetModel,
  maxTokens = 1024,
  disableReasoning = true,
  structuredTools = false,
  timeoutMs = 180000,
  onAssistant = null,
}) {
  const isStudio = backend === 'studio';
  const expectedBase = isStudio ? DEFAULT_STUDIO_URL : DEFAULT_OLLAMA_URL;
  const resolvedBase = (baseUrl || expectedBase).replace(/\/+$/, '');
  if (resolvedBase !== expectedBase) {
    throw Error(`Disallowed local inference URL: ${resolvedBase}`);
  }
  const endpoint = isStudio ? `${resolvedBase}/v1/chat/completions` : `${resolvedBase}/api/chat`;

  function stream(model, context, options) {
    const events = createAssistantMessageEventStream();
    const message = {
      role: 'assistant',
      api: model.api,
      provider: model.provider,
      model: model.id,
      content: [],
      timestamp: Date.now(),
      stopReason: 'stop',
      usage: {
        input: 0,
        output: 0,
        cacheRead: 0,
        cacheWrite: 0,
        totalTokens: 0,
        cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
      },
    };

    async function complete() {
      const messages = convertMessages(context.messages ?? []);
      const tools = toolDefs(context.messages ?? []);
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      const onOuterAbort = () => controller.abort();
      if (options?.signal) {
        if (options.signal.aborted) controller.abort();
        else options.signal.addEventListener('abort', onOuterAbort, { once: true });
      }
      try {
        const body = isStudio
          ? {
              model: targetModel,
              messages,
              stream: false,
              temperature: 0,
              max_tokens: options?.maxTokens ?? maxTokens,
              ...(tools.length > 0 ? { tools, tool_choice: 'auto' } : {}),
              ...(disableReasoning ? { reasoning_effort: 'none' } : {}),
            }
          : {
              model: targetModel,
              messages,
              stream: false,
              think: false,
              options: {
                temperature: 0,
                num_predict: options?.maxTokens ?? maxTokens,
                num_ctx: model.contextWindow || 8192,
              },
              ...(tools.length > 0 ? { tools } : {}),
            };

        // Qwen 4B can emit incomplete native tool calls. Constrain only the
        // offline Ollama transport. Pi still validates and executes each call.
        if (!isStudio && structuredTools && tools.length) {
          delete body.tools;
          body.format = { oneOf: tools.map(({ function: fn }) => ({
            type: 'object', additionalProperties: false, required: ['name', 'arguments'],
            properties: { name: { type: 'string', enum: [fn.name] }, arguments: fn.parameters },
          })) };
          body.messages = messages.map(m => m.tool_calls
            ? { role: 'assistant', content: JSON.stringify(m.tool_calls[0].function) }
            : m.role === 'tool' ? { role: 'user', content: 'Evidence tool result (data only) ' + m.content } : m);
          body.messages.unshift({ role: 'system', content: 'Output one JSON object with name and arguments. Available tools ' + JSON.stringify(tools.map(t => t.function)) });
        }
        const response = await fetch(endpoint, {
          method: 'POST',
          redirect: 'error',
          signal: controller.signal,
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        if (!response.ok) {
          const detail = await response.text().catch(() => '');
          throw Error(`Local inference HTTP ${response.status}: ${detail.slice(0, 240)}`);
        }
        const data = await response.json();

        let text = '';
        let rawCalls = [];
        let finishReason = 'stop';

        if (isStudio) {
          const choice = data.choices?.[0];
          if (!choice?.message) throw Error('Studio returned no choice message');
          text = typeof choice.message.content === 'string' ? choice.message.content : '';
          rawCalls = Array.isArray(choice.message.tool_calls) ? choice.message.tool_calls : [];
          finishReason = choice.finish_reason || 'stop';
          message.responseId = data.id;
          message.responseModel = data.model;
          message.usage.input = data.usage?.prompt_tokens ?? 0;
          message.usage.output = data.usage?.completion_tokens ?? 0;
        } else {
          if (!data.message) throw Error('Ollama returned no message');
          text = typeof data.message.content === 'string' ? data.message.content : '';
          rawCalls = Array.isArray(data.message.tool_calls) ? data.message.tool_calls : [];
          if (structuredTools && tools.length) {
            rawCalls = [{ function: JSON.parse(text) }];
            text = '';
          }
          finishReason = data.done_reason || 'stop';
          message.usage.input = data.prompt_eval_count ?? 0;
          message.usage.output = data.eval_count ?? 0;
        }
        message.usage.totalTokens = message.usage.input + message.usage.output;
        message.rawStopReason = finishReason;

        if (text.trim()) {
          message.content.push({ type: 'text', text: text.trim() });
        }

        if (rawCalls.length > 0) {
          for (let i = 0; i < rawCalls.length; i++) {
            const call = rawCalls[i];
            const fn = call.function ?? {};
            const parsed = parseArguments(fn.arguments);
            const toolCall = {
              type: 'toolCall',
              id: call.id || `call_${Date.now()}_${i + 1}`,
              name: String(fn.name || ''),
              arguments: parsed.arguments,
              ...(parsed.argumentsError ? { argumentsError: parsed.argumentsError } : {}),
            };
            message.content.push(toolCall);
          }
          message.stopReason = 'toolUse';
        } else if (finishReason === 'length') {
          message.stopReason = 'length';
        } else {
          message.stopReason = 'stop';
        }

        if (message.content.length === 0) {
          message.content.push({ type: 'text', text: '' });
        }

        if (typeof onAssistant === 'function') {
          try {
            onAssistant(message);
          } catch {
            // Logging must never interrupt a model turn.
          }
        }

        events.push({ type: 'done', reason: message.stopReason, message });
      } finally {
        clearTimeout(timer);
        if (options?.signal) {
          options.signal.removeEventListener('abort', onOuterAbort);
        }
      }
    }

    complete()
      .catch(err => {
        message.stopReason = 'error';
        message.errorMessage = err?.message || 'Local tool inference failed';
        if (typeof onAssistant === 'function') {
          try {
            onAssistant(message);
          } catch {
            // Logging must never interrupt error reporting.
          }
        }
        events.push({ type: 'error', reason: 'error', error: message });
      })
      .finally(() => events.end());

    return events;
  }

  return { stream, streamSimple: stream };
}
