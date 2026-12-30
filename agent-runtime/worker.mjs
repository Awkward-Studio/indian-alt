import {plannerApi} from './ollama.mjs';
import { BACKGROUND_CONTEXT as ctx } from '@earendil-works/chord/context';
import { createModels, createProvider } from '@earendil-works/pi-ai';
import { openAICompletionsApi } from '@earendil-works/pi-ai/api/openai-completions.lazy';
import { AssistantEntry, createRegistry, Harness } from '@earendil-works/pi-durable';
import { openNodeSqliteStorage } from '@earendil-works/pi-durable/storage/sqlite/node';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

process.umask(0o077);
const input = JSON.parse(readFileSync(0, 'utf8'));
const actions = ['alias','division','profile','biography','followup','employer','history','education','filing','independent'];
const research = input.mode === 'offline-research';
if (research && (input.schema?.type !== 'object' || typeof input.prompt !== 'string' ||
    input.prompt.length > 11000 || JSON.stringify(input.schema).length > 5000))
  throw Error('Invalid research request');
const options = research ? [] : actions.filter(key => input.options.includes(key));
if (!research && (options.length < 2 || options.length !== input.options.length)) throw Error('Invalid options');
const facts = { options, profileFound: !!input.profileFound, conflict: !!input.conflict,
  employerDomainKnown: !!input.employerDomainKnown, titleFound: !!input.titleFound,
  firmUncertain: !!input.firmUncertain };
if (Number.isInteger(input.remaining)) {
  facts.remaining = input.remaining;
  facts.ambiguous = !!input.ambiguous;
}
if (input.strategy) {
  for (const key of ['profileSeen','employerSeen','titleDispute','emptyResults','identityGap'])
    facts[key] = !!input.strategy[key];
}
const modelId = input.model ?? 'qwen2.5:1.5b';
const allowed = research ? ['qwen3:4b','qwen3-vl:4b','granite4:3b','gemma4:e2b'] : ['qwen2.5:1.5b','qwen3:4b'];
const studio = research && [
  'qwen/qwen3.8-27b', 'qwen3.5-2b', 'qwen/qwen3-vl-4b-instruct',
  'qwen/qwen3.5-9b', 'google/gemma-4-e4b', 'google/gemma-4-26b-a4b-qat',
  'qwen/qwen3.6-35b-a3b',
].includes(modelId);
if (studio && !process.env.IA_STUDIO_INSTANCE) throw Error('Missing loaded instance');
if (!studio && !allowed.includes(modelId)) throw Error('Invalid model');
if (input.pageSignals) {
  facts.namedPage = !!input.pageSignals.named;
  facts.roleLead = !!input.pageSignals.role;
  facts.educationLead = !!input.pageSignals.education;
  facts.identityLinked = !!input.pageSignals.linked;
}
const reasons = {
  alias: 'search an alternate firm spelling or shorter brand after poor results',
  division: 'check the named business unit or related firm as a lead only',
  biography: 'find the person and firm together',
  followup: 'pursue a specific lead from the previous results',
  profile: 'find a missing LinkedIn profile',
  history: 'resolve conflicting roles or employer changes',
  employer: 'check the current title at the firm',
  education: 'find missing qualifications',
  filing: 'find a dated public document',
  independent: 'seek independent confirmation',
};
const content = research ? input.prompt : [
  'Choose the next public banker search. Reply with one allowed word only.',
  ...(input.pageSignals ? [
    'Find only the current employer and designation. Prefer employer team pages. If the recorded firm may be outdated, check the new firm or an independent current profile. Never infer current employment from a past appointment. /no_think',
  ] : []),
  ...(input.strategy ? [
    'Choose a different evidence source. If titleDispute prefer history. For emptyResults prefer alias. If profileSeen prefer an employer source or dated appointment. Do not assume a related division is the employer.',
  ] : []),
  JSON.stringify(facts),
  ...options.map(key => key + ' = ' + reasons[key]),
  'Allowed answers: ' + (options.includes('biography') ? options : [...options, 'stop']).join(', ') + '. Use stop only if complete.',
].join('\n');
const requestId = createHash('sha256').update((studio && process.env.IA_STUDIO_NATIVE === 'off' ? 'native-off:' : '') + modelId + content + (research ? JSON.stringify(input.schema) : '')).digest('hex');
const baseUrl = studio ? 'http://192.168.1.35:1234/v1' : 'http://127.0.0.1:11434/v1';
const provider = studio ? 'studio' : 'ollama';

const models = createModels();
models.setProvider(createProvider({
  id: provider, name: provider, baseUrl,
  auth: { apiKey: { name: 'Ollama', resolve: async () => ({ auth: {apiKey:'local'} }) } },
  models: [{id:modelId, name:modelId, api:'openai-completions', provider, baseUrl,
    reasoning:false, input:['text'], cost:{input:0,output:0,cacheRead:0,cacheWrite:0},
    contextWindow:8192, maxTokens:research ? 220 : 64}],
  api: research ? plannerApi(content, options, input.schema, studio ? process.env.IA_STUDIO_INSTANCE : null) : input.pageSignals ? plannerApi(content, options) : openAICompletionsApi(),
}));
const harness = await Harness.open(await openNodeSqliteStorage(process.argv[2]), {models,registry:createRegistry()}, ctx);
try {
  const root = await harness.root(ctx, {agent:{model:{provider,modelId}}});
  const submission = await root.submit({type:'input',content,requestId},ctx);
  const result = await submission.wait(ctx);
  if (result.status !== 'done') throw Error(JSON.stringify(result));
  const answer = await root.commit(tx=>tx.entry(AssistantEntry,result.answer),ctx);
  const action = answer.model[0].content.filter(c => c.type === 'text').map(c => c.text).join('').trim();
  if (!research && ![...options,'stop'].includes(action)) throw Error('Unknown choice');
  const output = research ? {result:JSON.parse(action)} : {action};
  console.log(JSON.stringify({...output,requestId,submissionId:submission.id}));
} finally {
  await harness.close(ctx);
}
