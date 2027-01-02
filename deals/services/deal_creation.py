import json
import logging
from copy import deepcopy
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from deals.models import AnalysisKind, Deal, DealDocument, DealFieldProvenance, DocumentType
from deals.services.field_provenance import record_deal_field_changes
from deals.services.report_assembly import clean_report_text, merge_report_text

logger = logging.getLogger(__name__)

class DealCreationService:
    """
    Domain Service for handling the complex side-effects of Deal Creation.
    Responsible for contact discovery, bank linkage, email threading, 
    and initial document extraction.
    """
    
    @staticmethod
    @transaction.atomic
    def process_deal_creation(deal: Deal, validated_data: dict, request_user=None):
        """
        Orchestrates the post-save creation hooks for a new Deal.
        """
        source_email_id = validated_data.get('source_email_id')
        contact_discovery = validated_data.get('contact_discovery')
        analysis_json = validated_data.get('analysis_json')
        primary_contact_was_explicit = 'primary_contact' in validated_data
        
        # Parse strings to dicts if necessary
        if isinstance(contact_discovery, str):
            try: contact_discovery = json.loads(contact_discovery)
            except: contact_discovery = None
            
        if isinstance(analysis_json, str):
            try: analysis_json = json.loads(analysis_json)
            except: analysis_json = None
            
        # 1. Handle Ambiguities mapping
        DealCreationService._map_ambiguities(deal, analysis_json)
        
        # 2. Handle Contact & Bank Discovery
        DealCreationService._discover_and_link_contacts(deal, contact_discovery)
        
        # 3. Handle Email Linking & Threading
        DealCreationService._link_email_thread(
            deal,
            source_email_id,
            request_user,
            prefer_originator=not primary_contact_was_explicit,
        )

    @staticmethod
    def _get_analysis_model_data(analysis_json: dict | None) -> dict:
        if not isinstance(analysis_json, dict):
            return {}

        portable = analysis_json.get('portable_deal_data')
        if isinstance(portable, dict):
            portable_model_data = portable.get('deal_model_data')
            if isinstance(portable_model_data, dict):
                return portable_model_data

        model_data = analysis_json.get('deal_model_data')
        return model_data if isinstance(model_data, dict) else {}

    @staticmethod
    def _normalize_string_list(value) -> list[str]:
        if not isinstance(value, list):
            return []
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]

    @staticmethod
    def _merge_string_lists(*values) -> list[str]:
        seen = set()
        merged = []
        for value in values:
            for item in DealCreationService._normalize_string_list(value):
                if item not in seen:
                    seen.add(item)
                    merged.append(item)
        return merged

    @staticmethod
    def _merge_reports(previous_report: str | None, next_report: str | None, analysis_kind: str) -> str:
        return merge_report_text(previous_report, next_report, initial=analysis_kind == AnalysisKind.INITIAL)

    @staticmethod
    def build_canonical_snapshot(
        analysis_json: dict | None,
        *,
        previous_snapshot: dict | None = None,
        analysis_kind: str = AnalysisKind.INITIAL,
    ) -> dict:
        previous_snapshot = previous_snapshot if isinstance(previous_snapshot, dict) else {}
        current_payload = analysis_json if isinstance(analysis_json, dict) else {}

        previous_model_data = previous_snapshot.get("deal_model_data") if isinstance(previous_snapshot.get("deal_model_data"), dict) else {}
        next_model_data = DealCreationService._get_analysis_model_data(current_payload)
        merged_model_data = dict(previous_model_data)
        for key, value in next_model_data.items():
            if isinstance(value, str) and value.strip():
                merged_model_data[key] = value.strip()
            elif isinstance(value, list) and value:
                merged_model_data[key] = value

        previous_meta = previous_snapshot.get("metadata") if isinstance(previous_snapshot.get("metadata"), dict) else {}
        next_meta = current_payload.get("metadata") if isinstance(current_payload.get("metadata"), dict) else {}

        return {
            "deal_model_data": merged_model_data,
            "analyst_report": DealCreationService._merge_reports(
                previous_snapshot.get("analyst_report"),
                current_payload.get("analyst_report"),
                analysis_kind,
            ),
            "metadata": {
                "ambiguous_points": DealCreationService._merge_string_lists(
                    previous_meta.get("ambiguous_points"),
                    next_meta.get("ambiguous_points"),
                ),
            },
            "document_evidence": current_payload.get("document_evidence", previous_snapshot.get("document_evidence", [])),
            "cross_document_conflicts": current_payload.get("cross_document_conflicts", previous_snapshot.get("cross_document_conflicts", [])),
            "missing_information_requests": current_payload.get("missing_information_requests", previous_snapshot.get("missing_information_requests", [])),
        }

    @staticmethod
    def normalize_analysis_payload(
        analysis_json: dict | None,
        *,
        previous_snapshot: dict | None = None,
        analysis_kind: str = AnalysisKind.INITIAL,
        documents_analyzed: list[str] | None = None,
        analysis_input_files: list[dict] | None = None,
        failed_files: list[dict] | None = None,
    ) -> dict:
        normalized = deepcopy(analysis_json) if isinstance(analysis_json, dict) else {}
        normalized.setdefault("deal_model_data", {})
        normalized.setdefault("metadata", {})
        normalized.setdefault("analyst_report", "")
        normalized["analyst_report"] = clean_report_text(normalized["analyst_report"])
        normalized.setdefault("document_evidence", [])
        normalized.setdefault("cross_document_conflicts", [])
        normalized.setdefault("missing_information_requests", [])

        metadata = normalized["metadata"] if isinstance(normalized.get("metadata"), dict) else {}
        metadata["ambiguous_points"] = DealCreationService._normalize_string_list(metadata.get("ambiguous_points"))
        metadata["documents_analyzed"] = DealCreationService._normalize_string_list(
            documents_analyzed if documents_analyzed is not None else metadata.get("documents_analyzed")
        )
        metadata["analysis_input_files"] = analysis_input_files if isinstance(analysis_input_files, list) else list(metadata.get("analysis_input_files") or [])
        metadata["failed_files"] = failed_files if isinstance(failed_files, list) else list(metadata.get("failed_files") or [])
        metadata["sources_cited"] = DealCreationService._normalize_string_list(metadata.get("sources_cited"))
        normalized["metadata"] = metadata
        normalized["document_evidence"] = normalized["document_evidence"] if isinstance(normalized.get("document_evidence"), list) else []
        normalized["cross_document_conflicts"] = normalized["cross_document_conflicts"] if isinstance(normalized.get("cross_document_conflicts"), list) else []
        normalized["missing_information_requests"] = normalized["missing_information_requests"] if isinstance(normalized.get("missing_information_requests"), list) else []
        normalized["canonical_snapshot"] = DealCreationService.build_canonical_snapshot(
            normalized,
            previous_snapshot=previous_snapshot,
            analysis_kind=analysis_kind,
        )
        return normalized

    @staticmethod
    def apply_analysis_to_deal(
        deal: Deal,
        analysis_json: dict | None,
        *,
        overwrite: bool = False,
        overwrite_themes: bool = False,
        source_id: str = 'analysis:deal-model-data',
        overwrite_ai_owned: bool = False,
        report_only: bool = False,
    ):
        if not isinstance(analysis_json, dict):
            return

        model_data = DealCreationService._get_analysis_model_data(analysis_json)
        # The ledger description is a field, not the report body or JSON
        # envelope. Report completion may refresh other supported fields.
        analyst_report = model_data.get('deal_summary')
        if not isinstance(analyst_report, str) or not analyst_report.strip():
            analyst_report = None if report_only else analysis_json.get('analyst_report')
        changed_fields = []
        previous_values = {}

        def can_write(field_name, current_value):
            if overwrite or current_value in (None, '', [], {}):
                return True
            if not overwrite_ai_owned:
                return False
            latest = deal.field_provenance.filter(field_name=field_name).order_by('-created_at', '-id').first()
            placeholder = isinstance(current_value, str) and current_value.strip().casefold() in {
                'n/a', 'na', 'unknown', 'not provided', 'not available', 'not specified', 'unspecified', '[verify]', '-', '—',
            }
            if placeholder and (latest is None or latest.source_type != DealFieldProvenance.SourceType.HUMAN):
                return True
            return bool(latest and latest.source_type == DealFieldProvenance.SourceType.AI)

        def can_write_bool(field_name, current_value):
            latest = deal.field_provenance.filter(field_name=field_name).order_by('-created_at', '-id').first()
            return bool(overwrite or latest is None or (overwrite_ai_owned and latest.source_type == DealFieldProvenance.SourceType.AI))

        field_mapping = {
            'industry': 'industry',
            'sector': 'sector',
            'funding_ask': 'funding_ask',
            'funding_ask_for': 'funding_ask_for',
            'priority': 'priority',
            'city': 'city',
            'state': 'state',
            'country': 'country',
            'comments': 'comments',
            'deal_details': 'deal_details',
            'company_details': 'company_details',
            'reasons_for_passing': 'reasons_for_passing',
            'bank_name': 'bank_name',
            'primary_contact_name': 'primary_contact_name',
            'priority_rationale': 'priority_rationale',
        }

        for analysis_key, deal_field in field_mapping.items():
            value = model_data.get(analysis_key)
            if value is None:
                continue
            
            normalized_value = str(value).strip()
            if not normalized_value or normalized_value.casefold() in {'n/a', 'na', 'unknown', 'not provided', 'not available', 'not specified', 'unspecified', '[verify]'}:
                continue

            current_value = getattr(deal, deal_field)
            if can_write(deal_field, current_value):
                if current_value != normalized_value:
                    previous_values[deal_field] = current_value
                    setattr(deal, deal_field, normalized_value)
                    changed_fields.append(deal_field)

        # Handle Boolean Flags
        bool_fields = {
            'is_female_led': 'is_female_led',
            'management_meeting': 'management_meeting',
            'business_proposal_stage': 'business_proposal_stage',
            'ic_stage': 'ic_stage'
        }
        for analysis_key, deal_field in bool_fields.items():
            value = model_data.get(analysis_key)
            if value is not None:
                normalized_bool = str(value).lower() in ('true', 'yes', '1', 'on')
                current_bool = getattr(deal, deal_field)
                if can_write_bool(deal_field, current_bool):
                    if current_bool != normalized_bool:
                        previous_values[deal_field] = current_bool
                        setattr(deal, deal_field, normalized_bool)
                        changed_fields.append(deal_field)

        if isinstance(analyst_report, str):
            normalized_report = analyst_report.strip()
            if normalized_report and can_write('deal_summary', deal.deal_summary):
                if deal.deal_summary != normalized_report:
                    previous_values['deal_summary'] = deal.deal_summary
                    deal.deal_summary = normalized_report
                    changed_fields.append('deal_summary')
        
        # Handle source_relationships (Bank/Contact)
        source_relationships = analysis_json.get("source_relationships") or (analysis_json.get("portable_deal_data") or {}).get("source_relationships")
        if source_relationships:
            # Resolve Bank
            bank_data = source_relationships.get("bank")
            if isinstance(bank_data, dict) and bank_data.get("name") and can_write('bank', deal.bank):
                from banks.models import Bank
                bank_name = str(bank_data["name"]).strip()
                bank_domain = (bank_data.get("website_domain") or "").strip() or None
                bank_description = (bank_data.get("description") or "").strip() or None

                bank = None
                if bank_domain:
                    bank = Bank.objects.filter(website_domain__iexact=bank_domain).order_by("created_at", "id").first()
                if not bank:
                    bank = Bank.objects.filter(name__iexact=bank_name).order_by("created_at", "id").first()
                if not bank:
                    bank = Bank.objects.create(
                        name=bank_name,
                        website_domain=bank_domain,
                        description=bank_description,
                    )
                else:
                    bank_updates = []
                    if bank_domain and not bank.website_domain:
                        bank.website_domain = bank_domain
                        bank_updates.append("website_domain")
                    if bank_description and not bank.description:
                        bank.description = bank_description
                        bank_updates.append("description")
                    if bank_updates:
                        bank.save(update_fields=bank_updates)

                if deal.bank != bank:
                    previous_values['bank'] = deal.bank
                    deal.bank = bank
                    changed_fields.append('bank')

            # Resolve Contact
            contact_data = source_relationships.get("primary_contact")
            if isinstance(contact_data, dict) and (contact_data.get("name") or contact_data.get("email")) and can_write('primary_contact', deal.primary_contact):
                from contacts.models import Contact
                from contacts.services.external_directory import (
                    is_valid_external_contact,
                    sanitize_contact_email,
                )
                raw_email = contact_data.get("email")
                email = sanitize_contact_email(raw_email)
                name = str(contact_data.get("name") or "").strip() or None
                if is_valid_external_contact(name=name, email=raw_email):
                    contact = None
                    if email:
                        contact = Contact.objects.filter(email__iexact=email).first()
                    if not contact and name:
                        contact = Contact.objects.filter(name__iexact=name, bank=deal.bank).first()

                    if not contact:
                        contact = Contact.objects.create(
                            name=name or email,
                            email=email,
                            bank=deal.bank,
                            designation=contact_data.get("designation"),
                            linkedin_url=contact_data.get("linkedin_url"),
                            phone=contact_data.get("phone"),
                            location=contact_data.get("location"),
                        )
                    if deal.primary_contact != contact:
                        previous_values['primary_contact'] = deal.primary_contact
                        deal.primary_contact = contact
                        changed_fields.append('primary_contact')

            # Synthesis can identify more than one external banker. Preserve
            # existing links and add supported contacts without deleting any.
            if analysis_json.get('metadata', {}).get('field_synthesis_key'):
                from contacts.models import Contact
                from contacts.services.external_directory import (
                    is_valid_external_contact,
                    sanitize_contact_email,
                )
                from .contact_linking import sync_deal_contact_links
                prior_ids = list(deal.additional_contacts.values_list('id', flat=True))
                for item in source_relationships.get('additional_contacts') or []:
                    if not isinstance(item, dict) or not (item.get('name') or item.get('email')):
                        continue
                    raw_email = item.get('email')
                    email = sanitize_contact_email(raw_email)
                    item_name = str(item.get('name') or '').strip() or None
                    if not is_valid_external_contact(name=item_name, email=raw_email):
                        continue
                    contact = Contact.objects.filter(email__iexact=email).first() if email else None
                    if contact is None and item_name:
                        contact = Contact.objects.filter(name__iexact=item_name, bank=deal.bank).first()
                    if contact is None:
                        contact = Contact.objects.create(name=item_name or email, email=email,
                            bank=deal.bank, designation=item.get('designation'), linkedin_url=item.get('linkedin_url'),
                            phone=item.get('phone'), location=item.get('location'))
                    if contact.id != deal.primary_contact_id:
                        deal.additional_contacts.add(contact)
                sync_deal_contact_links(deal)
                current_ids = list(deal.additional_contacts.values_list('id', flat=True))
                if set(prior_ids) != set(current_ids):
                    record_deal_field_changes(deal, {'additional_contacts': (prior_ids, current_ids)},
                        source_type=DealFieldProvenance.SourceType.AI, source_id=source_id)

        themes = DealCreationService._normalize_string_list(model_data.get('themes'))
        if themes and (overwrite_themes or can_write('themes', deal.themes)):
            if deal.themes != themes:
                previous_values['themes'] = deal.themes
                deal.themes = themes
                changed_fields.append('themes')

        if changed_fields:
            deal.save(update_fields=list(dict.fromkeys(changed_fields)))
            record_deal_field_changes(
                deal,
                {
                    field: (previous_values.get(field), getattr(deal, field))
                    for field in changed_fields
                },
                source_type=DealFieldProvenance.SourceType.AI,
                source_id=source_id,
            )

    @staticmethod
    def _map_ambiguities(deal: Deal, analysis_json: dict):
        if analysis_json and 'metadata' in analysis_json:
            from deals.models import DealAnalysis
            normalized_analysis = DealCreationService.normalize_analysis_payload(
                analysis_json,
                analysis_kind=AnalysisKind.INITIAL,
            )
            DealCreationService.apply_analysis_to_deal(deal, normalized_analysis)
            ambiguities = normalized_analysis['metadata'].get('ambiguous_points', [])
            thinking = analysis_json.get('thinking', '')

            DealAnalysis.objects.update_or_create(
                deal=deal,
                version=1,
                defaults={
                    "analysis_kind": AnalysisKind.INITIAL,
                    "thinking": thinking,
                    "ambiguities": ambiguities,
                    "analysis_json": normalized_analysis,
                },
            )

    @staticmethod
    def _discover_and_link_contacts(deal: Deal, contact_discovery: dict):
        if not contact_discovery:
            return
            
        from banks.models import Bank
        from contacts.models import Contact
        from deals.services.contact_linking import sync_deal_contact_links
            
        firm_name = contact_discovery.get('firm_name')
        firm_domain = contact_discovery.get('firm_domain')
        banker_name = contact_discovery.get('name')
        banker_email = contact_discovery.get('email')
            
        bank = None
        if firm_domain:
            bank = Bank.objects.filter(website_domain__iexact=firm_domain).first()
        if not bank and firm_name:
            bank = Bank.objects.filter(name__icontains=firm_name).first()
            
        if not bank and firm_name:
            bank = Bank.objects.create(name=firm_name, website_domain=firm_domain)

        if banker_name:
            from contacts.services.external_directory import (
                is_valid_external_contact,
                sanitize_contact_email,
            )
            raw_banker_email = banker_email
            banker_email = sanitize_contact_email(raw_banker_email)
            if not is_valid_external_contact(name=banker_name, email=raw_banker_email):
                return

            contact = None
            if banker_email:
                contact = Contact.objects.filter(email__iexact=banker_email).first()

            if not contact:
                contact = Contact.objects.filter(name__iexact=banker_name, bank=bank).first()

            if not contact:
                contact = Contact.objects.create(
                    name=banker_name,
                    bank=bank,
                    email=banker_email,
                    designation=contact_discovery.get('designation'),
                    linkedin_url=contact_discovery.get('linkedin')
                )
            else:
                updated_fields = []
                if not contact.email and banker_email:
                    contact.email = banker_email
                    updated_fields.append('email')
                if not contact.designation and contact_discovery.get('designation'):
                    contact.designation = contact_discovery.get('designation')
                    updated_fields.append('designation')
                if not contact.linkedin_url and contact_discovery.get('linkedin'):
                    contact.linkedin_url = contact_discovery.get('linkedin')
                    updated_fields.append('linkedin_url')
                if updated_fields:
                    contact.save(update_fields=updated_fields)

            is_new_link = deal.primary_contact_id is None
            if is_new_link:
                deal.primary_contact = contact
                if bank:
                    deal.bank = bank
                contact.source_count += 1
                contact.save(update_fields=['source_count'])
                deal.save(update_fields=['primary_contact', 'bank'])
                sync_deal_contact_links(
                    deal,
                    primary_contact=contact,
                    primary_contact_provided=True,
                )

    @staticmethod
    def _link_email_thread(
        deal: Deal,
        source_email_id: str,
        request_user=None,
        *,
        prefer_originator: bool = True,
    ):
        if not source_email_id:
            return
            
        from microsoft.models import Email
        from ai_orchestrator.services.embedding_processor import EmbeddingService
            
        source_email = Email.objects.filter(id=source_email_id).first()
        if not source_email:
            raise ValueError(f"Source email {source_email_id} does not exist")
                
        source_email.deal = deal
        source_email.is_processed = True
        source_email.save(update_fields=['deal', 'is_processed'])
            
        thread = Email.objects.filter(id=source_email.id)
        if source_email.conversation_id:
            thread = Email.objects.filter(conversation_id=source_email.conversation_id)
        thread_emails = list(thread.select_related("email_account"))
        thread.update(deal=deal)

        if prefer_originator:
            DealCreationService._link_originating_sender(deal, thread_emails)

        for thread_email in thread_emails:
            if thread_email.attachments:
                DealCreationService._extract_documents_from_email(deal, thread_email, request_user)

        if not deal.extracted_text and source_email.extracted_text:
            deal.extracted_text = source_email.extracted_text
            deal.save(update_fields=['extracted_text'])
            
        # Embedding is degradable and must not roll back otherwise valid evidence.
        try:
            embed_service = EmbeddingService()
            embed_service.vectorize_deal(deal)
            embed_service.vectorize_email(source_email)
        except Exception as e:
            logger.error(f"Vectorization failed: {str(e)}")

    @staticmethod
    def _link_originating_sender(deal: Deal, thread_emails: list) -> None:
        from contacts.models import Contact
        from deals.services.contact_linking import sync_deal_contact_links
        from microsoft.services.email_thread_originator import EmailThreadOriginatorResolver

        originator = EmailThreadOriginatorResolver.resolve(thread_emails)
        if not originator:
            return

        contact = Contact.objects.filter(email__iexact=originator.address).first()
        if not contact:
            contact = Contact.objects.create(
                name=originator.address.split("@", 1)[0],
                email=originator.address,
                designation="Auto-created from originating email",
            )

        if deal.primary_contact_id == contact.id:
            return

        deal.primary_contact = contact
        if contact.bank_id:
            deal.bank = contact.bank
        contact.source_count += 1
        contact.save(update_fields=["source_count"])
        deal.save(update_fields=["primary_contact", "bank"])
        sync_deal_contact_links(
            deal,
            primary_contact=contact,
            primary_contact_provided=True,
        )

    @staticmethod
    def _extract_documents_from_email(deal: Deal, source_email, request_user=None):
        for att in source_email.attachments:
            attachment_id = att.get('id')
            duplicate_filter = {"deal": deal, "onedrive_id": attachment_id} if attachment_id else {
                "deal": deal,
                "title": att.get('name'),
            }
            if not DealDocument.objects.filter(**duplicate_filter).exists():
                # Determine type from filename
                name = att.get('name', '').lower()
                doc_type = DocumentType.OTHER
                if 'financial' in name or 'mis' in name or 'model' in name: 
                    doc_type = DocumentType.FINANCIALS
                elif 'legal' in name or 'sha' in name or 'ssa' in name: 
                    doc_type = DocumentType.LEGAL
                elif 'teaser' in name or 'deck' in name or 'pitch' in name: 
                    doc_type = DocumentType.PITCH_DECK
                
                user_profile = request_user.profile if (request_user and hasattr(request_user, 'profile')) else None
                DealDocument.objects.create(
                    deal=deal,
                    title=att.get('name'),
                    document_type=doc_type,
                    onedrive_id=att.get('id'),
                    uploaded_by=user_profile
                )
                print(f"[DOCUMENT] Created DealDocument artifact: {att.get('name')}")
