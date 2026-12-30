import {createAssistantMessageEventStream} from '@earendil-works/pi-ai';

// One bounded decision per Pi session. Only the validated prompt and schema reach the selected local server.
export function plannerApi(prompt, actions, schema = null, studio = null) {
  function stream(model, context, options) {
    const events = createAssistantMessageEventStream();
    const message = {
      role:'assistant', api:model.api, provider:model.provider, model:model.id,
      content:[], timestamp:Date.now(), stopReason:'stop',
      usage:{input:0,output:0,totalTokens:0,cacheRead:0,cacheWrite:0,cost:model.cost},
    };
    async function complete() {
      const native = studio && process.env.IA_STUDIO_NATIVE === 'off';
      const response = await fetch(native ? 'http://192.168.1.35:1234/api/v1/chat' : studio ? 'http://192.168.1.35:1234/v1/chat/completions' : 'http://127.0.0.1:11434/api/chat', {
        method:'POST', redirect:'error', signal:options?.signal,
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify(native ? {
          model:studio, store:false, temperature:0, max_output_tokens:192,
          ...(process.env.IA_NO_REASONING_OPTION ? {} : {reasoning:'off'}),
          input: prompt + '\nReturn just one JSON object matching this schema. No Markdown.\n' + JSON.stringify(schema),
        } : studio ? {
          model:studio,stream:false,temperature:0,max_tokens:768,reasoning_effort:'none',
          messages:[{role:'user',content:prompt}],
          response_format:{type:'json_schema',json_schema:{name:'review',strict:true,schema}},
        } : {
          model:model.id, think:false, stream:false,
          messages:[{role:'user',content:prompt}],
          options:{temperature:0,num_predict:schema ? 220 : 64, num_ctx:4096},
          format:schema ?? {type:'object',properties:{action:{type:'string',enum:actions}},
                  required:['action'],additionalProperties:false},
        }),
      });
      if (!response.ok) throw Error('Local inference unavailable');
      const data = await response.json();
      if (native && data.output.some(part => part.type === 'reasoning' && part.content?.trim()))
        throw Error('Unexpected reasoning output');
      const content = native ? data.output.filter(x=>x.type==='message').map(x=>x.content).join('').trim()
        .replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/, '') : studio ? data.choices[0].message.content : data.message.content;
      const parsed = JSON.parse(content);
      const text = schema ? JSON.stringify(parsed) : parsed.action;
      if (!schema && !actions.includes(text)) throw Error('Invalid choice');
      message.usage.input = data.prompt_eval_count ?? data.usage?.prompt_tokens ?? 0;
      message.usage.output = data.eval_count ?? data.usage?.completion_tokens ?? 0;
      message.usage.totalTokens = message.usage.input + message.usage.output;
      message.content.push({type:'text',text});
      events.push({type:'done',reason:'stop',message});
    }
    complete().catch(() => {
      message.stopReason = 'error';
      message.errorMessage = 'Local decision failed';
      events.push({type:'error',reason:'error',error:message});
    }).finally(() => events.end());
    return events;
  }
  return {stream,streamSimple:stream};
}
