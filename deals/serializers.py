import re

from rest_framework import serializers
from django.db import transaction
from django.utils import timezone
from datetime import timedelta
from .models import (
    Deal, DealContradiction, DealDocument, DealFieldProvenance, DealGeneratedDocument,
    InitialAnalysisStatus,
    SectorResearchAcquisition, SectorResearchDiscoveryRun, SectorResearchRecommendation,
    SectorResearchSourceRule,
    VentureIntelligenceCompanyProfile, VentureIntelligenceFinancialStatement, VentureIntelligenceCompanyRelation,
    VentureIntelligenceExecutive, VentureIntelligencePEInvestment, VentureIntelligenceAngelInvestment,
    VentureIntelligenceIncubationInvestment, VentureIntelligencePEExit, VentureIntelligencePEIPO,
    VentureIntelligenceMergerAcquisition, VentureIntelligenceEpfoData, VentureIntelligenceSimilarCompany
)
from ai_orchestrator.models import DocumentChunk
from accounts.models import Profile
from contacts.models import Contact
from api_requests.serializers import RequestSerializer
from .services.contact_linking import sync_deal_contact_links
from .services.document_artifacts import DocumentArtifactService
from .services.report_status import is_complete_analyst_report, report_status_for_deal


class DealContradictionSerializer(serializers.ModelSerializer):
    reviewed_by_name = serializers.CharField(
        source="reviewed_by.name",
        read_only=True,
    )

    def validate_review_status(self, value):
        instance = self.instance
        if instance is None:
            raise serializers.ValidationError(
                "Contradiction records can only be created by the detection pipeline."
            )
        current = instance.review_status
        if current == DealContradiction.ReviewStatus.UNREVIEWED:
            if value not in {
                DealContradiction.ReviewStatus.CONFIRMED,
                DealContradiction.ReviewStatus.DISMISSED,
            }:
                raise serializers.ValidationError(
                    "Review status must transition to CONFIRMED or DISMISSED."
                )
        elif value != current:
            raise serializers.ValidationError(
                "A completed contradiction review cannot be changed to another status."
            )
        return value

    def update(self, instance, validated_data):
        requested_status = validated_data.get("review_status")
        if (
            requested_status
            and requested_status != instance.review_status
        ):
            request = self.context.get("request")
            profile = getattr(getattr(request, "user", None), "profile", None)
            if profile is None:
                raise serializers.ValidationError(
                    "The authenticated user does not have an analyst profile."
                )
            instance.reviewed_by = profile
            instance.reviewed_at = timezone.now()
        return super().update(instance, validated_data)

    class Meta:
        model = DealContradiction
        fields = (
            "id", "deal", "fingerprint", "subject", "metric", "period", "unit",
            "classification", "confidence", "materiality", "rationale",
            "left_claim", "right_claim", "classifier_version", "model_used",
            "audit_log", "review_status", "analyst_comment", "reviewed_by",
            "reviewed_by_name", "reviewed_at", "detected_at", "updated_at",
        )
        read_only_fields = (
            "id", "deal", "fingerprint", "subject", "metric", "period", "unit",
            "classification", "confidence", "materiality", "rationale",
            "left_claim", "right_claim", "classifier_version", "model_used",
            "audit_log", "reviewed_by", "reviewed_by_name", "reviewed_at",
            "detected_at", "updated_at",
        )


class SectorResearchRecommendationSerializer(serializers.ModelSerializer):
    is_stale = serializers.SerializerMethodField()
    acquisition = serializers.SerializerMethodField()

    def get_is_stale(self, obj):
        return obj.last_verified_at < timezone.now() - timedelta(days=30)

    def get_acquisition(self, obj):
        acquisition = getattr(obj, "acquisition", None)
        return SectorResearchAcquisitionSerializer(acquisition).data if acquisition else None

    class Meta:
        model = SectorResearchRecommendation
        fields = (
            "id", "title", "publisher", "publisher_domain",
            "publication_date", "url", "canonical_url", "document_type",
            "reason", "snippet", "source_query", "accessibility",
            "content_type", "preferred_source", "relevance_score",
            "credibility_score", "freshness_score", "accessibility_score",
            "total_score", "score_explanation", "retrieved_at",
            "last_verified_at", "is_stale", "acquisition",
        )


class SectorResearchSourceRuleSerializer(serializers.ModelSerializer):
    def validate_domain(self, value):
        domain = value.strip().lower().removeprefix("www.")
        if not domain or "/" in domain or ":" in domain or "." not in domain:
            raise serializers.ValidationError("Enter a publisher domain such as example.org.")
        return domain

    class Meta:
        model = SectorResearchSourceRule
        fields = "__all__"
        read_only_fields = ("id", "created_at", "updated_at")


class SectorResearchAcquisitionSerializer(serializers.ModelSerializer):
    document_title = serializers.CharField(source="document.title", read_only=True)
    audit_log_id = serializers.UUIDField(source="audit_log.id", read_only=True)

    class Meta:
        model = SectorResearchAcquisition
        fields = (
            "id", "status", "source_url", "final_url", "content_type",
            "content_length", "checksum_sha256", "access_evidence", "citations",
            "error_code", "error_detail", "celery_task_id", "document",
            "document_title", "audit_log_id", "started_at", "completed_at",
            "created_at", "updated_at",
        )


class SectorResearchDiscoveryRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = SectorResearchDiscoveryRun
        fields = (
            "id", "status", "trigger", "context_hash", "celery_task_id",
            "audit_log_id", "queries", "error", "started_at", "completed_at",
            "created_at", "updated_at",
        )


class DealDocumentSerializer(serializers.ModelSerializer):
    deal_title = serializers.CharField(source='deal.title', read_only=True)
    uploaded_by_name = serializers.CharField(source='uploaded_by.name', read_only=True)
    initial_analysis_status = serializers.SerializerMethodField()
    initial_analysis_reason = serializers.SerializerMethodField()
    in_latest_supplemental_analysis = serializers.SerializerMethodField()
    latest_supplemental_version = serializers.SerializerMethodField()
    artifact_status = serializers.SerializerMethodField()
    artifact_complete = serializers.SerializerMethodField()
    chunk_count = serializers.SerializerMethodField()
    source_kind = serializers.SerializerMethodField()

    def _get_initial_analysis_map(self, obj):
        cache = self.context.setdefault('_initial_analysis_map', {})
        deal_id = str(obj.deal_id)
        if deal_id in cache:
            return cache[deal_id]

        analysis = obj.deal.analyses.filter(version=1).first()
        metadata = (analysis.analysis_json or {}).get('metadata', {}) if analysis else {}
        mapping = {
            'passed_by_file_id': {},
            'passed_by_name': {},
            'failed_by_file_id': {},
            'failed_by_name': {},
        }
        for file in metadata.get('analysis_input_files', []) or metadata.get('passed_files', []):
            file_id = file.get('file_id')
            file_name = file.get('file_name')
            if file_id:
                mapping['passed_by_file_id'][str(file_id)] = file
            if file_name:
                mapping['passed_by_name'][str(file_name).strip().lower()] = file
        for file in metadata.get('failed_files', []):
            file_id = file.get('file_id')
            file_name = file.get('file_name')
            if file_id:
                mapping['failed_by_file_id'][str(file_id)] = file
            if file_name:
                mapping['failed_by_name'][str(file_name).strip().lower()] = file
        cache[deal_id] = mapping
        return mapping

    def _get_latest_supplemental_map(self, obj):
        cache = self.context.setdefault('_latest_supplemental_map', {})
        deal_id = str(obj.deal_id)
        if deal_id in cache:
            return cache[deal_id]

        analysis = obj.deal.latest_supplemental_analysis_record
        analysis_json = analysis.analysis_json if analysis and isinstance(analysis.analysis_json, dict) else {}
        metadata = analysis_json.get('metadata') if isinstance(analysis_json.get('metadata'), dict) else {}
        mapping = {
            'version': analysis.version if analysis else None,
            'by_file_id': {},
            'by_name': set(),
        }
        for file in metadata.get('analysis_input_files', []):
            file_id = file.get('file_id')
            file_name = file.get('file_name')
            if file_id:
                mapping['by_file_id'][str(file_id)] = file
            if file_name:
                mapping['by_name'].add(str(file_name).strip().lower())
        for file_name in metadata.get('documents_analyzed', []):
            mapping['by_name'].add(str(file_name).strip().lower())
        cache[deal_id] = mapping
        return mapping

    def get_initial_analysis_status(self, obj):
        if obj.initial_analysis_status and obj.initial_analysis_status != InitialAnalysisStatus.NOT_SELECTED:
            return obj.initial_analysis_status

        mapping = self._get_initial_analysis_map(obj)
        if obj.onedrive_id and str(obj.onedrive_id) in mapping['passed_by_file_id']:
            return InitialAnalysisStatus.SELECTED_AND_ANALYZED
        if obj.onedrive_id and str(obj.onedrive_id) in mapping['failed_by_file_id']:
            return InitialAnalysisStatus.SELECTED_FAILED

        normalized_title = (obj.title or '').strip().lower()
        if normalized_title in mapping['passed_by_name']:
            return InitialAnalysisStatus.SELECTED_AND_ANALYZED
        if normalized_title in mapping['failed_by_name']:
            return InitialAnalysisStatus.SELECTED_FAILED
        return InitialAnalysisStatus.NOT_SELECTED

    def get_initial_analysis_reason(self, obj):
        if obj.initial_analysis_reason:
            return obj.initial_analysis_reason

        mapping = self._get_initial_analysis_map(obj)
        if obj.onedrive_id and str(obj.onedrive_id) in mapping['failed_by_file_id']:
            return mapping['failed_by_file_id'][str(obj.onedrive_id)].get('reason')
        normalized_title = (obj.title or '').strip().lower()
        if normalized_title in mapping['failed_by_name']:
            return mapping['failed_by_name'][normalized_title].get('reason')
        return None

    def get_in_latest_supplemental_analysis(self, obj):
        mapping = self._get_latest_supplemental_map(obj)
        if obj.onedrive_id and str(obj.onedrive_id) in mapping['by_file_id']:
            return True
        normalized_title = (obj.title or '').strip().lower()
        return normalized_title in mapping['by_name']

    def get_latest_supplemental_version(self, obj):
        mapping = self._get_latest_supplemental_map(obj)
        return mapping['version']

    def get_artifact_status(self, obj):
        return DocumentArtifactService.artifact_status(obj)

    def get_artifact_complete(self, obj):
        return DocumentArtifactService.artifact_complete(obj)

    def get_chunk_count(self, obj):
        return DocumentChunk.objects.filter(
            deal_id=obj.deal_id,
            source_type='document',
            source_id=str(obj.id),
        ).count()

    def get_source_kind(self, obj):
        if obj.email_evidence_links.filter(active=True).exists():
            return 'email'
        if obj.onedrive_id:
            return 'onedrive'
        return 'upload'
    
    class Meta:
        model = DealDocument
        fields = (
            'id', 'deal', 'deal_title', 'title', 'document_type', 
            'onedrive_id', 'file_url', 'is_indexed', 'is_ai_analyzed',
            'source_kind',
            'initial_analysis_status', 'initial_analysis_reason',
            'in_latest_supplemental_analysis', 'latest_supplemental_version',
            'artifact_status', 'artifact_complete',
            'normalized_text', 'evidence_json', 'source_map_json', 'table_json',
            'key_metrics_json', 'reasoning', 'extraction_manifest',
            'extraction_mode', 'transcription_status', 'chunking_status', 'chunk_count',
            'error_message',
            'last_transcribed_at', 'last_chunked_at',
            'created_at', 'uploaded_by', 'uploaded_by_name'
        )
        read_only_fields = ('id', 'created_at')


class DealGeneratedDocumentSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source='created_by.name', read_only=True)

    class Meta:
        model = DealGeneratedDocument
        fields = (
            'id', 'deal', 'title', 'kind', 'directive', 'content',
            'selected_deal_ids', 'selected_document_ids', 'selected_chunk_ids',
            'audit_log_id', 'created_by', 'created_by_name', 'created_at',
        )
        read_only_fields = ('id', 'created_at')


class DealSerializer(serializers.ModelSerializer):
    can_manage_responsibility = serializers.SerializerMethodField()
    days_since_sourcing = serializers.SerializerMethodField()
    bank_name = serializers.CharField(source='bank.name', read_only=True)
    primary_contact_name = serializers.CharField(
        source='primary_contact.name',
        read_only=True
    )
    primary_contact_details = serializers.SerializerMethodField()
    additional_contacts = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Contact.objects.all(),
        required=False
    )
    other_contact_details = serializers.SerializerMethodField()
    request_data = RequestSerializer(source='request', read_only=True)
    
    # Write-only field for linking email during creation
    source_email_id = serializers.UUIDField(write_only=True, required=False)
    contact_discovery = serializers.JSONField(write_only=True, required=False)
    analysis_json = serializers.JSONField(write_only=True, required=False)
    field_provenance = serializers.SerializerMethodField()
    
    # Allow passing a list of Profile IDs (UUIDs)
    responsibility = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Profile.objects.all(),
        required=False
    )

    def get_can_manage_responsibility(self, obj):
        request = self.context.get('request')
        profile = getattr(getattr(request, 'user', None), 'profile', None)
        return bool(
            getattr(getattr(request, 'user', None), 'is_staff', False)
            or getattr(profile, 'is_admin', False)
            or getattr(profile, 'can_manage_deal_assignments', False)
        )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if 'responsibility' in attrs:
            request = self.context.get('request')
            profile = getattr(getattr(request, 'user', None), 'profile', None)
            can_manage = bool(
                getattr(getattr(request, 'user', None), 'is_staff', False)
                or getattr(profile, 'is_admin', False)
                or getattr(profile, 'can_manage_deal_assignments', False)
            )
            if not can_manage:
                raise serializers.ValidationError({
                    'responsibility': 'You do not have permission to manage the IA team for this deal.'
                })
        status_supplied = self.instance is None or 'deal_status' in attrs
        if not status_supplied:
            return attrs

        current_status = getattr(self.instance, 'deal_status', None)
        target_status = attrs.get('deal_status') or current_status
        transitioning_to_passed = target_status == 'Passed' and current_status != 'Passed'
        if not transitioning_to_passed:
            return attrs

        effective_reason = (
            attrs.get('reasons_for_passing')
            or getattr(self.instance, 'reasons_for_passing', None)
        )
        normalized_reason = str(effective_reason or '').strip()
        if not normalized_reason:
            raise serializers.ValidationError({
                'reasons_for_passing': 'A non-whitespace reason is required before passing a deal.'
            })
        attrs['reasons_for_passing'] = normalized_reason
        return attrs

    def get_days_since_sourcing(self, obj):
        if not obj.received_at:
            return None
        return max((timezone.localdate() - obj.received_at).days, 0)

    def get_other_contact_details(self, obj):
        contacts = obj.additional_contacts.select_related('bank').all()
        return [
            {
                "id": str(contact.id),
                "name": contact.name,
                "email": contact.email,
                "bank": str(contact.bank_id) if contact.bank_id else None,
                "bank_name": contact.bank.name if contact.bank else None,
            }
            for contact in contacts
        ]

    def get_primary_contact_details(self, obj):
        if not obj.primary_contact:
            return None
        contact = obj.primary_contact
        return {
            "id": str(contact.id),
            "name": contact.name,
            "email": contact.email,
            "bank": str(contact.bank_id) if contact.bank_id else None,
            "bank_name": contact.bank.name if contact.bank else None,
        }

    def get_field_provenance(self, obj):
        return latest_field_provenance(obj)
    
    def create(self, validated_data):
        # Pop fields that are not on the Deal model anymore
        # Use a copy to ensure they remain available for perform_create hooks
        model_data = validated_data.copy()
        if 'fund' in model_data:
            requested_by = getattr(self.context.get('request'), 'user', None)
            model_data.update({
                'fund_classification_state': 'EXPLICIT',
                'fund_classification_source_type': 'USER_INPUT',
                'fund_classification_source_id': 'api:create',
            })
            if getattr(requested_by, 'is_authenticated', False):
                model_data['fund_classification_reviewed_by'] = requested_by
                model_data['fund_classification_reviewed_at'] = timezone.now()
        additional_contacts = model_data.pop('additional_contacts', None)
        legacy_other_contacts = model_data.pop('other_contacts', None)
        model_data.setdefault('deal_status', 'New')
        model_data.pop('source_email_id', None)
        model_data.pop('contact_discovery', None)
        model_data.pop('analysis_json', None)
        deal = super().create(model_data)

        from .services.field_provenance import record_deal_field_changes
        record_deal_field_changes(
            deal,
            {field: (None, getattr(deal, field)) for field in model_data},
            source_type=DealFieldProvenance.SourceType.HUMAN,
            source_id='api:create',
            changed_by=getattr(self.context.get('request'), 'user', None),
        )

        if additional_contacts is None and legacy_other_contacts:
            additional_contacts = Contact.objects.filter(id__in=legacy_other_contacts)

        sync_deal_contact_links(
            deal,
            primary_contact=model_data.get('primary_contact'),
            primary_contact_provided='primary_contact' in model_data,
            additional_contacts=additional_contacts,
            additional_contacts_provided=additional_contacts is not None or legacy_other_contacts is not None,
        )
        if additional_contacts is not None or legacy_other_contacts is not None:
            record_deal_field_changes(
                deal,
                {'additional_contacts': ([], list(deal.additional_contacts.values_list('id', flat=True)))},
                source_type=DealFieldProvenance.SourceType.HUMAN,
                source_id='api:create',
                changed_by=getattr(self.context.get('request'), 'user', None),
            )
        if deal.sector or deal.industry:
            requested_by = getattr(self.context.get("request"), "user", None)
            transaction.on_commit(
                lambda: self._enqueue_research_discovery(
                    deal,
                    "AUTO_CREATE",
                    requested_by,
                )
            )
        return deal

    def update(self, instance, validated_data):
        research_context_changed = any(
            field in validated_data
            and validated_data[field] != getattr(instance, field)
            for field in ("title", "sector", "industry")
        )
        model_data = validated_data.copy()
        previous_additional_contacts = list(
            instance.additional_contacts.values_list('id', flat=True)
        )
        previous_values = {
            field: getattr(instance, field)
            for field in model_data
            if hasattr(instance, field)
        }
        if 'fund' in model_data and model_data['fund'] != instance.fund:
            requested_by = getattr(self.context.get('request'), 'user', None)
            model_data.update({
                'fund_classification_state': 'EXPLICIT',
                'fund_classification_source_type': 'USER_INPUT',
                'fund_classification_source_id': 'api:update',
            })
            if getattr(requested_by, 'is_authenticated', False):
                model_data['fund_classification_reviewed_by'] = requested_by
                model_data['fund_classification_reviewed_at'] = timezone.now()
        additional_contacts = model_data.pop('additional_contacts', None)
        legacy_other_contacts = model_data.pop('other_contacts', None)
        deal = super().update(instance, model_data)

        from .services.field_provenance import record_deal_field_changes
        record_deal_field_changes(
            deal,
            {
                field: (previous_values.get(field), getattr(deal, field))
                for field in model_data
                if hasattr(deal, field)
            },
            source_type=DealFieldProvenance.SourceType.HUMAN,
            source_id='api:update',
            changed_by=getattr(self.context.get('request'), 'user', None),
        )

        if additional_contacts is None and legacy_other_contacts is not None:
            additional_contacts = Contact.objects.filter(id__in=legacy_other_contacts)

        sync_deal_contact_links(
            deal,
            primary_contact=model_data.get('primary_contact', instance.primary_contact),
            primary_contact_provided='primary_contact' in model_data,
            additional_contacts=additional_contacts,
            additional_contacts_provided=additional_contacts is not None or legacy_other_contacts is not None,
        )
        if additional_contacts is not None or legacy_other_contacts is not None:
            record_deal_field_changes(
                deal,
                {
                    'additional_contacts': (
                        previous_additional_contacts,
                        list(deal.additional_contacts.values_list('id', flat=True)),
                    )
                },
                source_type=DealFieldProvenance.SourceType.HUMAN,
                source_id='api:update',
                changed_by=getattr(self.context.get('request'), 'user', None),
            )
        if research_context_changed and (deal.sector or deal.industry):
            requested_by = getattr(self.context.get("request"), "user", None)
            transaction.on_commit(
                lambda: self._enqueue_research_discovery(
                    deal,
                    "AUTO_CONTEXT_CHANGE",
                    requested_by,
                )
            )
        return deal

    @staticmethod
    def _enqueue_research_discovery(deal, trigger, requested_by):
        from .services.research_discovery import ResearchDiscoveryCoordinator

        ResearchDiscoveryCoordinator.enqueue(
            deal=deal,
            trigger=trigger,
            requested_by=(
                requested_by
                if getattr(requested_by, "is_authenticated", False)
                else None
            ),
        )

    class Meta:
        model = Deal
        fields = '__all__'
        read_only_fields = (
            'id', 'created_at', 'updated_at',
            'fund_classification_state', 'fund_classification_source_type',
            'fund_classification_source_id', 'fund_classification_reviewed_by',
            'fund_classification_reviewed_at',
        )


class VentureIntelligenceFinancialStatementSerializer(serializers.ModelSerializer):
    class Meta:
        model = VentureIntelligenceFinancialStatement
        fields = '__all__'


class VentureIntelligenceExecutiveSerializer(serializers.ModelSerializer):
    class Meta:
        model = VentureIntelligenceExecutive
        fields = '__all__'


class VentureIntelligencePEInvestmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = VentureIntelligencePEInvestment
        fields = '__all__'


class VentureIntelligenceAngelInvestmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = VentureIntelligenceAngelInvestment
        fields = '__all__'


class VentureIntelligenceIncubationInvestmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = VentureIntelligenceIncubationInvestment
        fields = '__all__'


class VentureIntelligencePEExitSerializer(serializers.ModelSerializer):
    class Meta:
        model = VentureIntelligencePEExit
        fields = '__all__'


class VentureIntelligencePEIPOSerializer(serializers.ModelSerializer):
    class Meta:
        model = VentureIntelligencePEIPO
        fields = '__all__'


class VentureIntelligenceMergerAcquisitionSerializer(serializers.ModelSerializer):
    class Meta:
        model = VentureIntelligenceMergerAcquisition
        fields = '__all__'


class VentureIntelligenceEpfoDataSerializer(serializers.ModelSerializer):
    class Meta:
        model = VentureIntelligenceEpfoData
        fields = '__all__'


class VentureIntelligenceSimilarCompanySerializer(serializers.ModelSerializer):
    class Meta:
        model = VentureIntelligenceSimilarCompany
        fields = '__all__'


class VentureIntelligenceCompanyProfileSerializer(serializers.ModelSerializer):
    company_type = serializers.SerializerMethodField()

    def get_company_type(self, obj):
        from .services.venture_intelligence import classify_company
        return classify_company(obj.name, obj.listing_status, obj.cin, ticker=obj.ticker, screener_url=obj.screener_url)

    financial_statements = VentureIntelligenceFinancialStatementSerializer(many=True, read_only=True)
    executives = VentureIntelligenceExecutiveSerializer(many=True, read_only=True)
    pe_investments = VentureIntelligencePEInvestmentSerializer(many=True, read_only=True)
    angel_investments = VentureIntelligenceAngelInvestmentSerializer(many=True, read_only=True)
    incubation_investments = VentureIntelligenceIncubationInvestmentSerializer(many=True, read_only=True)
    pe_exits = VentureIntelligencePEExitSerializer(many=True, read_only=True)
    pe_ipos = VentureIntelligencePEIPOSerializer(many=True, read_only=True)
    mergers_acquisitions = VentureIntelligenceMergerAcquisitionSerializer(many=True, read_only=True)
    epfo_data = VentureIntelligenceEpfoDataSerializer(many=True, read_only=True)
    similar_companies = VentureIntelligenceSimilarCompanySerializer(many=True, read_only=True)

    class Meta:
        model = VentureIntelligenceCompanyProfile
        fields = '__all__'


class VentureIntelligenceCompanyRelationSerializer(serializers.ModelSerializer):
    company_profile = VentureIntelligenceCompanyProfileSerializer(read_only=True)
    company_profile_id = serializers.PrimaryKeyRelatedField(
        queryset=VentureIntelligenceCompanyProfile.objects.all(),
        source='company_profile',
        write_only=True
    )

    class Meta:
        model = VentureIntelligenceCompanyRelation
        fields = ['id', 'deal', 'company_profile', 'company_profile_id', 'relation_type', 'notes', 'created_at']
        read_only_fields = ('id', 'created_at')


class DealDetailSerializer(DealSerializer):
    documents = DealDocumentSerializer(many=True, read_only=True)
    generated_documents = DealGeneratedDocumentSerializer(many=True, read_only=True)
    file_tree = serializers.SerializerMethodField()
    vi_relations = VentureIntelligenceCompanyRelationSerializer(many=True, read_only=True)
    competitor_candidates = serializers.SerializerMethodField()
    report_status = serializers.SerializerMethodField()
    report_coverage = serializers.SerializerMethodField()
    financial_coverage = serializers.SerializerMethodField()

    def get_file_tree(self, obj):
        from .services.folder_analysis import FolderAnalysisService

        return FolderAnalysisService.get_persisted_file_tree_for_deal(obj)
    
    def get_competitor_candidates(self, obj):
        if not obj.competitor_candidates:
            return []
        from .services.competitor_intelligence import annotate_existing_competitors
        return annotate_existing_competitors(obj, obj.competitor_candidates)

    def get_report_status(self, obj):
        return report_status_for_deal(obj)

    def get_financial_coverage(self, obj):
        from .services.financial_snapshot import financial_coverage_for_deal
        return financial_coverage_for_deal(obj)

    def get_report_coverage(self, obj):
        from .services.report_coverage import report_coverage_for_deal
        return report_coverage_for_deal(obj)
    
    class Meta:
        model = Deal
        fields = (
            'id', 'title', 'bank', 'bank_name', 'primary_contact',
            'primary_contact_name', 'primary_contact_details', 'priority', 'deal_status', 'fund', 'themes', 'responsibility',
            'funding_ask', 'funding_ask_for', 'industry',
            'sector', 'is_female_led', 'management_meeting', 'business_proposal_stage',
            'ic_stage', 'city', 'country', 'received_at', 'days_since_sourcing', 'created_at', 'deal_summary',
            'deal_details', 'company_details', 'comments', 'reasons_for_passing',
            'legacy_investment_bank', 'other_contacts', 'other_contact_details', 'additional_contacts', 'priority_rationale', 'state', 'request_data', 'documents',
            'generated_documents', 'analysis_prompt',
            'source_onedrive_id',
            'source_drive_id', 'source_email_id', 'processing_status', 'processing_error',
            'file_tree', 'vi_relations', 'competitor_candidates',
            'report_status', 'report_coverage', 'financial_coverage',
            'field_provenance', 'can_manage_responsibility',
        )
        read_only_fields = ('id',)


class DealHeavyFieldsSerializer(serializers.ModelSerializer):
    thinking = serializers.SerializerMethodField()
    ambiguities = serializers.SerializerMethodField()
    analysis_json = serializers.SerializerMethodField()
    initial_analysis = serializers.SerializerMethodField()
    current_analysis = serializers.SerializerMethodField()
    analysis_history = serializers.SerializerMethodField()

    def get_thinking(self, obj):
        return obj.thinking

    def get_ambiguities(self, obj):
        return obj.ambiguities if isinstance(obj.ambiguities, list) else []

    def get_analysis_json(self, obj):
        return obj.analysis_json if isinstance(obj.analysis_json, dict) else {}

    def get_initial_analysis(self, obj):
        return obj.initial_analysis

    def get_current_analysis(self, obj):
        return obj.current_analysis

    def get_analysis_history(self, obj):
        return obj.analysis_history if isinstance(obj.analysis_history, list) else []

    class Meta:
        model = Deal
        fields = (
            'id', 'extracted_text', 'thinking', 'ambiguities', 
            'analysis_json', 'initial_analysis', 'current_analysis', 
            'analysis_history'
        )


class DealListSerializer(serializers.ModelSerializer):
    ledger_financials = serializers.SerializerMethodField()

    def get_ledger_financials(self, obj):
        from .services.ledger_financials import for_deal
        return for_deal(obj)

    banker_names = serializers.SerializerMethodField()
    competitor_names = serializers.SerializerMethodField()
    analysis_risks = serializers.SerializerMethodField()
    ambiguities = serializers.SerializerMethodField()
    pending_task_count = serializers.IntegerField(read_only=True)
    pending_task_suggestion_count = serializers.IntegerField(read_only=True)
    pipeline_insights = serializers.SerializerMethodField()
    days_since_sourcing = serializers.SerializerMethodField()
    receipt_date_state = serializers.SerializerMethodField()
    receipt_date_has_evidence = serializers.BooleanField(
        source='has_receipt_date_suggestions',
        read_only=True,
    )
    has_analysis = serializers.BooleanField(read_only=True)
    has_complete_analysis = serializers.SerializerMethodField()
    has_vi_data = serializers.BooleanField(read_only=True)
    has_competitors = serializers.SerializerMethodField()
    folder_linked = serializers.SerializerMethodField()
    deal_document_count = serializers.IntegerField(read_only=True)
    folder_document_count = serializers.IntegerField(read_only=True, allow_null=True)
    indexed_document_count = serializers.IntegerField(read_only=True)
    last_analysis_at = serializers.DateTimeField(read_only=True, allow_null=True)
    bank_name = serializers.CharField(source='bank.name', read_only=True)
    primary_contact_name = serializers.CharField(
        source='primary_contact.name',
        read_only=True
    )
    field_provenance = serializers.SerializerMethodField()

    def get_field_provenance(self, obj):
        return latest_field_provenance(obj)

    def get_banker_names(self, obj):
        names = []
        primary_name = (
            getattr(getattr(obj, 'primary_contact', None), 'name', None)
            or getattr(obj, 'primary_contact_name', None)
        )
        if primary_name:
            names.append(primary_name)
        for contact in obj.additional_contacts.all():
            if contact.name and contact.name not in names:
                names.append(contact.name)
        return names

    def get_competitor_names(self, obj):
        names = []
        relations = getattr(obj, 'selected_competitor_relations', None)
        if relations is None:
            relations = obj.vi_relations.filter(
                relation_type='competitor',
            ).select_related('company_profile')
        for relation in relations:
            profile = relation.company_profile
            name = str(profile.name or profile.registered_name or '').strip()
            if name and name not in names:
                names.append(name)
        return names

    def get_analysis_risks(self, obj):
        analysis_json = getattr(obj, 'latest_analysis_json', None)
        if not isinstance(analysis_json, dict):
            return []

        canonical = analysis_json.get('canonical_snapshot')
        canonical_report = canonical.get('analyst_report') if isinstance(canonical, dict) else None
        report = analysis_json.get('analyst_report') or canonical_report
        if not isinstance(report, str) or not report.strip():
            return []

        section_match = re.search(
            r'(?ims)^#{1,3}\s+(?:risk factors?|risk matrix(?:\s*\([^\n]*\))?|red flags?(?:\s*&\s*warning signs?)?)\s*$'
            r'(?P<body>.*?)(?=^#{1,3}\s+|\Z)',
            report,
        )
        if not section_match:
            return []

        risks = []
        for raw_line in section_match.group('body').splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith('|') and line.endswith('|'):
                cells = [cell.strip() for cell in line.strip('|').split('|')]
                if not cells or all(re.fullmatch(r':?-{3,}:?', cell) for cell in cells):
                    continue
                risk = cells[0]
                if risk.lower() in {'key risk', 'risk', 'risk factor'}:
                    continue
            else:
                risk = re.sub(r'^[-*+]\s+|^\d+[.)]\s+', '', line)
            risk = re.sub(r'[*_`]', '', risk).strip()
            if risk and risk not in risks:
                risks.append(risk)
            if len(risks) == 8:
                break
        return risks

    def get_has_complete_analysis(self, obj):
        payload = getattr(obj, 'latest_analysis_json', None)
        if payload is None:
            latest = getattr(obj, 'latest_analysis', None)
            payload = getattr(latest, 'analysis_json', None)
        return is_complete_analyst_report(payload)

    def get_ambiguities(self, obj):
        ambiguities = getattr(obj, 'latest_analysis_ambiguities', None)
        if ambiguities is None:
            ambiguities = obj.ambiguities
        return ambiguities if isinstance(ambiguities, list) else []

    def get_pipeline_insights(self, obj):
        source_map = getattr(obj, 'latest_news_source_map', None)
        if not isinstance(source_map, dict):
            return {}
        insights = source_map.get('ledger_insights')
        return insights if isinstance(insights, dict) else {}

    def get_days_since_sourcing(self, obj):
        if not obj.received_at:
            return None
        return max((timezone.localdate() - obj.received_at).days, 0)

    def get_has_competitors(self, obj):
        return bool(getattr(obj, 'has_vi_competitors', False))

    def get_folder_linked(self, obj):
        return bool((obj.source_onedrive_id or '').strip())

    def get_receipt_date_state(self, obj):
        if obj.received_at:
            return 'CANONICAL'
        if getattr(obj, 'has_receipt_date_conflicts', False):
            return 'CONFLICTING'
        if getattr(obj, 'has_receipt_date_suggestions', False):
            return 'SUGGESTED'
        if getattr(obj, 'has_receipt_date_rejections', False):
            return 'REJECTED'
        return 'UNKNOWN'
    
    class Meta:
        model = Deal
        fields = (
            'id', 'title', 'bank', 'bank_name', 'priority', 'deal_status',
            'received_at', 'days_since_sourcing', 'receipt_date_state',
            'receipt_date_has_evidence', 'created_at', 'updated_at',
            'has_analysis', 'has_complete_analysis', 'has_vi_data', 'has_competitors',
            'folder_linked', 'deal_document_count', 'folder_document_count',
            'indexed_document_count', 'last_analysis_at', 'processing_status', 'processing_error',
            'deal_summary', 'industry', 'sector', 'city', 'primary_contact',
            'primary_contact_name', 'banker_names', 'fund', 'themes', 'responsibility',
            'funding_ask', 'funding_ask_for', 'legacy_investment_bank',
            'is_female_led', 'management_meeting', 'business_proposal_stage', 'ic_stage',
            'rejection_reason', 'reasons_for_passing',
            'fund_classification_state', 'fund_classification_source_type',
            'fund_classification_source_id', 'fund_classification_reviewed_by',
            'fund_classification_reviewed_at',
            'deal_summary', 'company_details', 'priority_rationale', 'comments', 'ambiguities',
            'state', 'country', 'competitor_names', 'analysis_risks', 'pipeline_insights',
            'pending_task_count', 'pending_task_suggestion_count', 'field_provenance', 'ledger_financials',
        )
        read_only_fields = ('id', 'created_at', 'updated_at', 'days_since_sourcing')


def latest_field_provenance(obj):
    records = getattr(obj, '_prefetched_objects_cache', {}).get('field_provenance')
    if records is None:
        records = obj.field_provenance.all()
    latest = {}
    for record in records:
        if record.field_name in latest:
            continue
        latest[record.field_name] = {
            'source_type': record.source_type,
            'source_id': record.source_id,
            'changed_by': record.changed_by_id,
            'changed_at': record.created_at,
        }
    return latest
