"""Shared classification and existing-deal resolution for both email branches."""
import json
import re
from difflib import SequenceMatcher

from django.conf import settings
from ai_orchestrator.services.token_budget import expanded_context_chars
from django.db.models import Q
from microsoft.models import Email
from .email_contributions import normalize


import logging
logger = logging.getLogger(__name__)


class EmailDecisionUnavailable(RuntimeError):
    """Transient model/provider failure that should be retried, not reviewed."""


class EmailDecisionService:
    MAX_SOURCE_INPUT_BYTES = 18_000
    MAX_DECISION_INPUT_BYTES = 48_000

    @staticmethod
    def _clean_deal_title(value):
        """Keep the company/project identifier, not an email-subject tagline."""
        title = re.sub(r'^(?:(?:re|fw|fwd)\s*:\s*)+', '', str(value or '').strip(), flags=re.I)
        title = title.split("\n", 1)[0].strip()
        # Mail subjects commonly use a pipe to separate the entity from a deal
        # description, round, or marketing sentence. The left side is the
        # stable identifier and works for any company/project name.
        if ' | ' in title:
            identifier = title.split(' | ', 1)[0].strip()
            if len(identifier) >= 2:
                title = identifier
        return title.strip(' \t|:-–—')

    @staticmethod
    def _exact_excerpt(source, proposed):
        """Map a whitespace-normalized VM quote back to the exact source text."""
        source = str(source or '')
        proposed = str(proposed or '').strip()
        if not proposed:
            return ''
        if proposed in source:
            return proposed
        candidates = [proposed]
        # Models sometimes append an ellipsis to a verbatim prefix. The dots are
        # not source evidence, but the prefix still is. Only trim terminal
        # truncation punctuation; do not accept a paraphrase.
        without_ellipsis = re.sub(r'(?:\.{2,}|…)+$', '', proposed).rstrip()
        if without_ellipsis and without_ellipsis != proposed:
            candidates.append(without_ellipsis)
        for candidate in candidates:
            tokens = re.findall(r'\w+|[^\w\s]', candidate, flags=re.UNICODE)
            if not tokens:
                continue
            pattern = re.escape(tokens[0])
            for previous, token in zip(tokens, tokens[1:]):
                separator = r'\s+' if previous[-1].isalnum() and token[0].isalnum() else r'\s*'
                pattern += separator + re.escape(token)
            match = re.search(pattern, source, flags=re.IGNORECASE)
            if match:
                return match.group(0)
        return ''

    @staticmethod
    def _source_excerpt(source, limit=500):
        """Return a bounded verbatim prefix when model-supplied evidence is not mappable."""
        source = str(source or '')
        match = re.search(r'\S(?:.|\n){0,%d}' % max(0, limit - 1), source)
        return match.group(0).rstrip() if match else ''

    @staticmethod
    def _decision_text(email, parts, supplemental_text=''):
        # Put captured-document identity before long quoted threads so semantic
        # retrieval's bounded query always sees attachment/link filenames and text.
        sections = [email.subject or '']
        if supplemental_text:
            sections.append(supplemental_text)
        sections.append('\n\n'.join(part.text for part in parts))
        return '\n'.join(section for section in sections if section)

    @classmethod
    def _bounded_payload(cls, stage, payload, source_id):
        """Reduce oversized private source text without dropping its tail."""
        field = 'text' if stage == 'classify' else 'email' if stage in ('match', 'route', 'initialize') else None
        bounded = dict(payload)
        if stage in ('match', 'route') and isinstance(payload.get('candidates'), list):
            bounded['candidates'] = [
                {
                    **candidate,
                    'context': str(candidate.get('context') or '')[:1200],
                }
                if isinstance(candidate, dict) else candidate
                for candidate in payload['candidates']
            ]
        source_text = bounded.get(field) if field else None
        serialized = json.dumps(bounded, ensure_ascii=False)
        if (
            len(serialized.encode('utf-8')) <= expanded_context_chars(cls.MAX_DECISION_INPUT_BYTES)
            and len(str(source_text or '').encode('utf-8')) <= expanded_context_chars(cls.MAX_SOURCE_INPUT_BYTES)
        ):
            return bounded

        if not isinstance(source_text, str) or not source_text:
            raise ValueError('Email decision input exceeds the safe model context budget.')

        from ai_orchestrator.services.chat_document_chunks import ChatDocumentChunkService
        question = (
            'Determine whether this is a normal email or meeting notes/transcript. '
            'Preserve exact source excerpts that prove the classification.'
            if stage == 'classify'
            else 'Classify the email and identify the company or deal it concerns. Preserve exact source '
                 'excerpts containing meeting structure, company names, project names, domains, and relationship evidence.'
        )
        reduced, _ = ChatDocumentChunkService(
            cache_scope=f'email-ingestion:{source_id}:{stage}',
        ).build_context(
            [{'id': str(source_id), 'name': 'Email body', 'text': source_text}],
            question,
        )
        bounded[field] = reduced
        if len(json.dumps(bounded, ensure_ascii=False).encode('utf-8')) > expanded_context_chars(cls.MAX_DECISION_INPUT_BYTES):
            raise ValueError('Reduced email decision input still exceeds the safe model context budget.')
        return bounded

    @staticmethod
    def ai(stage, payload, source_id):
        from ai_orchestrator.services.ai_processor import AIProcessorService
        payload = EmailDecisionService._bounded_payload(stage, payload, source_id)
        result = AIProcessorService().process_content(
            content=json.dumps(payload, ensure_ascii=False), source_type='email_ingestion', source_id=str(source_id),
            metadata={'pipeline_key': 'email_evidence', 'stage_key': stage,
                      'response_mode': 'json', 'response_format': {'type': 'json_object'},
                      'temperature': 0,
                      'request_timeout': int(getattr(settings, 'EMAIL_DECISION_TIMEOUT', 300)),
                      'max_tokens': 2000,
                      'enforce_context_budget': True})
        value = result.get('parsed_json', result) if isinstance(result, dict) else {}
        if not isinstance(value, dict) or value.get('error'):
            detail = value.get('error') if isinstance(value, dict) else None
            raise EmailDecisionUnavailable(
                str(detail or 'Email decision service returned no valid decision.')
            )
        return value

    @classmethod
    def classify(cls, parts, *, source_id, use_ai=True):
        roles = []
        for part in parts:
            text = part.text
            meeting = bool(re.search(r'(?im)^\s*#{0,6}\s*(transcript|meeting notes|meeting summary|summary|action items)\s*:?', text))
            strong = bool(re.search(r'(?im)^\s*#{0,6}\s*(transcript|notes)\s*:?\s*$', text)) and meeting
            if strong:
                roles.append({'type': 'MEETING_NOTE', 'method': 'structure', 'evidence': text[:250]})
            elif meeting:
                if not use_ai:
                    roles.append({'type': 'UNKNOWN', 'method': 'waiting_service', 'evidence': ''})
                    continue
                result = cls.ai('classify', {'text': text}, source_id)
                kind = result.get('type')
                excerpt = result.get('evidence', '')
                if kind not in ('MEETING_NOTE', 'NORMAL_EMAIL') or not isinstance(excerpt, str) or not excerpt or excerpt not in text:
                    raise ValueError('Classification must contain a supported type and an exact source excerpt.')
                roles.append({'type': kind, 'method': 'ai', 'evidence': excerpt})
            else:
                roles.append({'type': 'NORMAL_EMAIL', 'method': 'structure', 'evidence': text[:250]})
        kind = roles[0]['type'] if roles else 'NORMAL_EMAIL'
        # A forwarding wrapper with no business content need not hide its meeting.
        if roles and any(r['type'] == 'MEETING_NOTE' for r in roles) and len(parts[0].text) < 40:
            kind = 'MEETING_NOTE'
        return {'type': kind, 'segment_roles': roles, 'revision': 1,
                'status': 'waiting_service' if any(r['type'] == 'UNKNOWN' for r in roles) else 'completed'}

    @staticmethod
    def candidates(text, deals, *, use_semantic=True, limit=12):
        """
        Primary path: Query the VM embedding service for semantic deal profiles,
        then rerank candidates using the VM cross-encoder reranker.
        Fallback path: Word matching and SequenceMatcher if semantic services are offline or return no hits.
        """
        semantic_candidates = []

        if use_semantic:
            try:
                from ai_orchestrator.services.embedding_processor import EmbeddingService
                service = EmbeddingService()
                if service.is_embedding_available(timeout=2):
                    hits = service.search_deal_profiles(text[:12000], limit=max(limit * 2, 24))
                    permitted_ids = set(deals.filter(id__in=[d.id for d in hits]).values_list('id', flat=True))
                    filtered_hits = [d for d in hits if d.id in permitted_ids]

                    if filtered_hits:
                        reranked_hits = filtered_hits
                        if service.reranker_model and getattr(service, 'reranker', None):
                            try:
                                candidate_docs = []
                                for d in filtered_hits:
                                    profile = getattr(d, 'retrieval_profile', None)
                                    prof_text = str(getattr(profile, 'profile_text', '') or d.deal_summary or '')
                                    candidate_docs.append(f"{d.title}. Sector: {d.sector or ''}. Industry: {d.industry or ''}. {prof_text}"[:1500])

                                rerank_results = service.reranker.rerank(
                                    model=service.reranker_model,
                                    query=text[:4000],
                                    documents=candidate_docs,
                                )
                                if rerank_results:
                                    index_to_score = {
                                        item.get('index'): float(item.get('score', 0))
                                        for item in rerank_results
                                        if item.get('index') is not None
                                    }
                                    reranked_hits = sorted(
                                        filtered_hits,
                                        key=lambda d: index_to_score.get(filtered_hits.index(d), -999.0),
                                        reverse=True,
                                    )
                            except Exception as exc:
                                logger.warning("Reranker failed during candidate ranking: %s", exc)

                        for rank, deal in enumerate(reranked_hits[:limit]):
                            profile = getattr(deal, 'retrieval_profile', None)
                            prof_text = str(getattr(profile, 'profile_text', '') or deal.deal_summary or '')
                            haystack = ' '.join([deal.title, deal.sector or '', deal.industry or '', prof_text])
                            score = max(1.0, 100.0 - (rank * 5.0))
                            semantic_candidates.append({
                                'deal_id': str(deal.id),
                                'title': deal.title,
                                'score': score,
                                'context': haystack[:3000],
                                'evidence': 'VM embedding + reranking',
                            })
            except Exception as exc:
                logger.warning("Semantic candidate retrieval failed, falling back: %s", exc)

        if semantic_candidates:
            return semantic_candidates

        # Fallback: word / token matching when semantic search is unavailable or yields no candidates
        terms = set(re.findall(r'[\w-]{3,}', text.casefold()))
        scored = {}
        for deal in deals.select_related('retrieval_profile', 'primary_contact').iterator():
            title = normalize(deal.title).casefold()
            profile = getattr(deal, 'retrieval_profile', None)
            profile_text = str(getattr(profile, 'profile_text', '') or '')
            haystack = ' '.join([title, deal.sector or '', deal.industry or '', profile_text]).casefold()
            score = len(terms & set(re.findall(r'[\w-]{3,}', haystack)))
            if title and re.search(r'(?<!\w)' + re.escape(title) + r'(?!\w)', text.casefold()):
                score += 100
            score += SequenceMatcher(None, text[:300].casefold(), title).ratio()
            if score > 1:
                scored[str(deal.id)] = {'deal_id': str(deal.id), 'title': deal.title, 'score': score,
                    'context': haystack[:3000], 'evidence': 'name/profile terms (fallback)'}
        return sorted(scored.values(), key=lambda x: (-x['score'], x['deal_id']))[:limit]

    @classmethod
    def match(cls, email, text, deals, *, use_ai=True):
        scoped_thread = Email.objects.filter(email_account_id=email.email_account_id)
        scoped_thread = scoped_thread.filter(conversation_id=email.conversation_id) if email.conversation_id else scoped_thread.filter(pk=email.pk)
        linked = {str(x) for x in scoped_thread.exclude(deal=None).values_list('deal_id', flat=True)}
        allowed = {str(x) for x in deals.filter(pk__in=linked).values_list('pk', flat=True)}
        explicit = re.search(r'deal_name\s*=\s*[\"\']?([^\"\'\r\n;|]+)', text, re.I)
        names = list(deals.filter(title__iexact=explicit.group(1).strip()).values_list('id', flat=True)) if explicit else []
        identities = linked | {str(x) for x in names}
        if len(identities) > 1 or linked != allowed:
            return {'status': 'needs_review', 'deal_id': None, 'candidates': [], 'evidence': 'Conflicting or unavailable linked deal identities.'}
        if len(identities) == 1:
            return {'status': 'matched', 'deal_id': next(iter(identities)), 'candidates': [],
                    'evidence': explicit.group(0) if explicit else 'Verified mailbox-scoped email.deal relationship', 'decision_source': 'deterministic'}
        candidates = cls.candidates(text, deals, use_semantic=use_ai)
        result = {'status': 'needs_review' if candidates else 'unmatched', 'deal_id': None,
                  'candidates': candidates, 'evidence': '', 'decision_source': 'retrieval'}
        if use_ai and candidates:
            ranked = cls.ai('match', {'email': text, 'candidates': candidates}, email.id)
            picked = str(ranked.get('deal_id') or '')
            excerpt = ranked.get('evidence', '')
            if picked and picked not in {c['deal_id'] for c in candidates}:
                raise ValueError('Matcher selected an unauthorized or nonexistent candidate.')
            if not isinstance(excerpt, str) or (excerpt and excerpt not in text):
                raise ValueError('Matcher evidence does not occur in the email.')
            result.update(suggested_deal_id=picked or None, evidence=excerpt, decision_source='ai')
            if picked:
                result['status'] = 'needs_review'
        return result

    @classmethod
    def route(cls, email, parts, deals, *, use_ai=True, supplemental_text=''):
        """Classify content and propose existing/new-deal routing in one VM call."""
        text = cls._decision_text(email, parts, supplemental_text)
        scoped_thread = Email.objects.filter(email_account_id=email.email_account_id)
        scoped_thread = (
            scoped_thread.filter(conversation_id=email.conversation_id)
            if email.conversation_id else scoped_thread.filter(pk=email.pk)
        )
        linked = {str(value) for value in scoped_thread.exclude(deal=None).values_list('deal_id', flat=True)}
        allowed = {str(value) for value in deals.filter(pk__in=linked).values_list('pk', flat=True)}
        if len(linked) > 1 or linked != allowed:
            classification = cls.classify(parts, source_id=email.id, use_ai=False)
            return {
                'classification': classification,
                'match': {
                    'status': 'needs_review', 'deal_id': None, 'candidates': [],
                    'evidence': 'Conflicting or unavailable linked deal identities.',
                    'decision_source': 'deterministic',
                },
            }

        candidates = cls.candidates(text, deals, use_semantic=use_ai)
        if len(linked) == 1:
            linked_id = next(iter(linked))
            linked_deal = deals.filter(pk=linked_id).first()
            if linked_deal and linked_id not in {item['deal_id'] for item in candidates}:
                candidates.insert(0, {
                    'deal_id': linked_id,
                    'title': linked_deal.title,
                    'score': 1000.0,
                    'context': (linked_deal.deal_summary or '')[:3000],
                    'evidence': 'Verified mailbox-scoped conversation relationship',
                })

        if not use_ai:
            return {
                'classification': cls.classify(parts, source_id=email.id, use_ai=False),
                'match': cls.match(email, text, deals, use_ai=False),
            }

        result = cls.ai('route', {'email': text, 'candidates': candidates}, email.id)
        kind = result.get('type')
        proposed_classification_evidence = result.get('classification_evidence') or result.get('evidence') or ''
        classification_evidence = cls._exact_excerpt(text, proposed_classification_evidence)
        if kind not in ('NORMAL_EMAIL', 'MEETING_NOTE'):
            raise ValueError('Email route must classify the source as NORMAL_EMAIL or MEETING_NOTE.')
        if not classification_evidence:
            classification_evidence = cls._source_excerpt(text)
        if not classification_evidence:
            raise ValueError('Email route has no source text that can support classification.')

        picked = str(result.get('deal_id') or '')
        candidate_ids = {item['deal_id'] for item in candidates}
        if picked and picked not in candidate_ids:
            raise ValueError('Email route selected an unauthorized or nonexistent candidate.')
        proposed_match_evidence = result.get('match_evidence') or ''
        match_evidence = cls._exact_excerpt(text, proposed_match_evidence)

        route = str(result.get('route') or '').upper()
        if len(linked) == 1:
            # A previously confirmed conversation relationship is inherited unless
            # the deterministic conflict guard above detects more than one identity.
            linked_id = next(iter(linked))
            match = {
                'status': 'matched', 'deal_id': linked_id, 'suggested_deal_id': linked_id,
                'candidates': candidates, 'evidence': match_evidence or 'Verified mailbox-scoped conversation relationship',
                'decision_source': 'conversation_inheritance', 'route': 'EXISTING_DEAL',
            }
        elif picked:
            match = {
                'status': 'needs_review', 'deal_id': None, 'suggested_deal_id': picked,
                'candidates': candidates, 'evidence': match_evidence,
                'decision_source': 'ai', 'route': 'EXISTING_DEAL',
            }
        else:
            match = {
                'status': 'needs_review', 'deal_id': None, 'suggested_deal_id': None,
                'candidates': candidates, 'evidence': match_evidence,
                'decision_source': 'ai',
                'route': 'NEW_DEAL' if route == 'NEW_DEAL' else 'REVIEW',
            }

        roles = [
            {'type': kind, 'method': 'ai_route', 'evidence': classification_evidence}
            for _part in parts
        ]
        return {
            'classification': {
                'type': kind, 'segment_roles': roles, 'revision': 1,
                'status': 'completed', 'method': 'ai_route', 'evidence': classification_evidence,
            },
            'match': match,
        }

    @classmethod
    def initialize_name_only(cls, email, parts, *, supplemental_text=''):
        """Propose a title from a bare legal company name for manual review."""
        if supplemental_text.strip():
            return None
        subject = str(email.subject or '').strip()
        if '|' in subject:
            return None
        title = cls._clean_deal_title(subject)
        if not re.fullmatch(r"[\w][\w &.'()-]{1,195}\s(?:private limited|pvt\.? ltd\.?|limited|ltd\.?|llp)", title, re.I):
            return None
        lines = [line.strip() for part in parts for line in part.text.splitlines() if line.strip()]
        if any(line.casefold() != title.casefold() for line in lines):
            return None
        return {
            'deal_model_data': {'title': title},
            'metadata': {'initialization_source': 'email_evidence', 'name_only': True,
                         'ambiguous_points': ['Confirm the legal entity before adding public company information.']},
        }

    @classmethod
    def initialize(cls, email, parts, *, supplemental_text=''):
        """Extract a small, reviewable seed for a proposed new deal."""
        text = cls._decision_text(email, parts, supplemental_text)
        result = cls.ai('initialize', {'email': text}, email.id)
        model_data = result.get('deal_model_data')
        if not isinstance(model_data, dict):
            raise ValueError('New-deal initialization must return deal_model_data.')
        allowed = {
            'title', 'industry', 'sector', 'funding_ask', 'funding_ask_for',
            'city', 'state', 'country', 'company_details', 'bank_name',
            'primary_contact_name', 'themes',
        }
        cleaned = {
            key: value for key, value in model_data.items()
            if key in allowed and value not in (None, '', [], {})
        }
        title = cls._clean_deal_title(cleaned.get('title'))
        if not title:
            raise ValueError('New-deal initialization must identify a title for review.')
        cleaned['title'] = title[:200]
        return {
            'deal_model_data': cleaned,
            'metadata': {
                'ambiguous_points': result.get('ambiguous_points')
                if isinstance(result.get('ambiguous_points'), list) else [],
                'initialization_source': 'email_evidence',
            },
        }
