import { defineExtension } from '@earendil-works/pi-durable';
import { arr, int, obj, oneOf, str } from '@earendil-works/pi-schema';

export function competitorExtension(tool) {
  const id = int({ minimum: 1 });
  const candidate = obj({
    name: str({ minLength: 2, maxLength: 100 }),
    source_id: id,
    overlap: str({ minLength: 3, maxLength: 240 }),
    category: oneOf(['historical_peer', 'adjacent']),
  });
  return defineExtension({
    name: 'competitor-replay',
    tools: [
      tool('list_sources', 'Inspect the saved evidence index and discovery leads.', obj({}), { replay: 'safe' }),
      tool('read_sources', 'Read up to three saved passages by ID.', obj({ source_ids: arr(id, { maxItems: 3 }) }), { replay: 'safe' }),
      tool('check_evidence', 'Submit the complete shortlist. Validate names against passages you read. Returns a snapshot for final submission.',
        obj({ candidates: arr(candidate, { maxItems: 8 }) })),
      tool('finish_investigation', 'Submit the latest checked snapshot for review and identify evidence gaps.',
        obj({ snapshot: str({ maxLength: 64 }), gaps: str({ minLength: 5, maxLength: 500 }) }),
        { terminateOnAccept: true }),
    ],
  });
}
