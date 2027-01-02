"""Actions shared by the existing authenticated email viewset."""
import io
from pathlib import PurePath

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.models import Profile
from ai_orchestrator.models import AIAuditLog, DocumentChunk
from deals.models import AnalysisKind, Deal, DealAnalysis, DealFieldProvenance
from deals.services.deal_creation import DealCreationService
from deals.services.field_provenance import record_deal_field_changes
from .models import Email, EmailIngestionRun, EmailEvidenceLink
from .services.email_ingestion import EmailIngestionService
from .services.email_ingestion_review import confirm_decision, run_status, StaleEmailDecision
from .services.email_deal_relationships import EmailDealRelationshipService


class EmailIngestionActions:
    @action(detail=True, methods=['post'], url_path='ingestion-reset')
    def ingestion_reset(self, request, pk=None):
        """Return one source email to the first manual ingestion stage."""
        with transaction.atomic():
            email = Email.objects.select_for_update().get(pk=self.get_object().pk)
            links = list(EmailEvidenceLink.objects.filter(occurrences__run__email=email).distinct())
            for link in links:
                link.occurrences.filter(run__email=email).update(evidence=None, status='pending')
                if link.occurrences.exists():
                    continue
                if link.document_id:
                    DocumentChunk.objects.filter(
                        source_type='document', source_id=str(link.document_id),
                    ).delete()
                    link.document.delete()
                if link.meeting_note_id:
                    DocumentChunk.objects.filter(
                        source_type='meeting_note', source_id=str(link.meeting_note_id), deal=link.deal,
                    ).delete()
                    link.meeting_note.deals.remove(link.deal)
                link.delete()

            active_audits = AIAuditLog.objects.filter(
                source_type='email_ingestion', source_id=str(email.id),
                status__in=['PENDING', 'PROCESSING'],
            )
            task_ids = list(active_audits.filter(celery_task_id__isnull=False).exclude(
                celery_task_id='',
            ).values_list('celery_task_id', flat=True))
            if task_ids:
                from config.celery import app as celery_app
                for task_id in task_ids:
                    try:
                        celery_app.control.revoke(task_id, terminate=True, signal='SIGKILL')
                    except Exception:
                        # Durable state reset must still work during a broker outage.
                        pass
            active_audits.update(
                status='FAILED', is_success=False,
                error_message='Email processing was reset by the analyst.', completed_at=timezone.now(),
            )
            EmailIngestionRun.objects.filter(email=email).delete()
            Email.objects.filter(pk=email.pk).update(
                deal=None, extracted_text=None, is_processed=False, is_indexed=False,
                analysis_result={}, processing_status='idle', processing_error=None, processed_at=None,
            )
        return Response({'status': 'reset', 'email_id': str(email.id)})

    @staticmethod
    def _apply_reviewed_initialization(deal, run, *, title, actor=None):
        initialization = run.match.get('initialization') if isinstance(run.match, dict) else None
        if not isinstance(initialization, dict):
            initialization = {'deal_model_data': {}}
        payload = dict(initialization)
        payload['deal_model_data'] = {
            **(payload.get('deal_model_data') or {}),
            'title': title,
        }
        normalized = DealCreationService.normalize_analysis_payload(
            payload, analysis_kind=AnalysisKind.INITIAL,
        )
        DealCreationService.apply_analysis_to_deal(
            deal, normalized, source_id=f'email-ingestion:{run.id}',
        )
        if deal.title != title:
            previous = deal.title
            deal.title = title
            deal.save(update_fields=['title'])
            record_deal_field_changes(
                deal, {'title': (previous, title)},
                source_type=DealFieldProvenance.SourceType.HUMAN,
                source_id=f'email-ingestion:{run.id}', changed_by=actor,
            )
        return normalized

    @staticmethod
    def _hydrate_new_deal_from_latest_analysis(deal, email):
        audit_log = (
            AIAuditLog.objects.filter(
                source_type="email",
                source_id=str(email.id),
                status="COMPLETED",
                is_success=True,
            )
            .exclude(parsed_json=None)
            .order_by("-created_at")
            .first()
        )
        payload = audit_log.parsed_json if audit_log and isinstance(audit_log.parsed_json, dict) else None
        if not payload or not isinstance(payload.get("deal_model_data"), dict):
            return None
        normalized = DealCreationService.normalize_analysis_payload(
            payload,
            analysis_kind=AnalysisKind.INITIAL,
        )
        normalized.setdefault("metadata", {})["audit_log_id"] = str(audit_log.id)
        analysis, _ = DealAnalysis.objects.update_or_create(
            deal=deal,
            version=1,
            defaults={
                "analysis_kind": AnalysisKind.INITIAL,
                "thinking": payload.get("thinking", ""),
                "ambiguities": normalized.get("metadata", {}).get("ambiguous_points", []),
                "analysis_json": normalized,
            },
        )
        DealCreationService.apply_analysis_to_deal(deal, normalized)
        if email.graph_id and not deal.source_email_id:
            deal.source_email_id = email.graph_id
            deal.save(update_fields=["source_email_id"])
        return analysis

    @action(detail=True, methods=['get', 'post'])
    def ingestion(self, request, pk=None):
        email = self.get_object()
        enabled = getattr(settings, 'EMAIL_INGESTION_ENABLED', False)
        if request.method == 'POST':
            if not enabled:
                return Response({'error': 'Email ingestion is not enabled.'}, status=503)
            run, audit = EmailIngestionService.start(email, requested_by=request.user)
        else:
            run = email.ingestion_runs.first()
            audit = EmailIngestionService._audit_log_for_run(run) if run else None
        payload = {**run_status(run, include_content=True), 'enabled': enabled}
        payload['audit_log_id'] = str(audit.id) if audit else None
        return Response(payload, status=202 if request.method == 'POST' else 200)

    @action(detail=True, methods=['post'], url_path='ingestion-confirm')
    def ingestion_confirm(self, request, pk=None):
        if not getattr(settings, 'EMAIL_INGESTION_ENABLED', False):
            return Response({'error': 'Email ingestion is not enabled.'}, status=503)
        try:
            with transaction.atomic():
                email = Email.objects.select_for_update().get(pk=self.get_object().pk)
                deal_id = request.data.get('deal_id')
                create_new_deal = request.data.get('create_new_deal', False)
                new_deal_title = (request.data.get('new_deal_title') or '').strip()
                new_deal_fund = (request.data.get('new_deal_fund') or '').strip()
                responsibility_id = request.data.get('responsibility_id')

                run_id = request.data.get('run_id')
                revision = request.data.get('expected_revision')
                if not run_id:
                    run = email.ingestion_runs.first() or EmailIngestionService.enqueue(email, dispatch=False)
                    run_id = run.id
                    revision = run.revision
                elif not isinstance(revision, int):
                    return Response({'error': 'run_id and expected_revision are required.'}, status=400)
                else:
                    run = get_object_or_404(EmailIngestionRun, pk=run_id, email=email)

                if create_new_deal or (new_deal_title and not deal_id):
                    # Treat a repeated create request for the same email as an
                    # idempotent confirmation instead of leaving an orphan deal.
                    deal = email.deal
                    initialization = run.match.get('initialization') if isinstance(run.match, dict) else {}
                    model_data = initialization.get('deal_model_data') if isinstance(initialization, dict) else {}
                    vm_title = str((model_data or {}).get('title') or '').strip()
                    if not deal and not vm_title:
                        raise ValidationError(
                            'The VM has not produced a deal name and initial fields. Run the first stage again.'
                        )
                    title = deal.title if deal else vm_title
                    if not deal and isinstance(initialization, dict) and (initialization.get('metadata') or {}).get('name_only'):
                        # Serialize separate forwards for a bare legal name.
                        # Keep the choice of existing deal with the reviewer.
                        with connection.cursor() as cursor:
                            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                                           [f"email-name-only:{title.casefold()}"])
                        if Deal.objects.filter(title__iexact=title).exists():
                            return Response({
                                'error': 'A deal with this legal name already exists. Review the match and select the existing deal.',
                            }, status=409)
                    if not deal:
                        deal = Deal.objects.create(
                            title=title,
                            received_at=(email.date_received or email.date_sent).date()
                            if (email.date_received or email.date_sent) else None,
                        )
                        record_deal_field_changes(
                            deal, {'title': (None, title)},
                            source_type=DealFieldProvenance.SourceType.HUMAN,
                            source_id=f'email-ingestion:{run.id}', changed_by=request.user,
                        )
                    self._apply_reviewed_initialization(
                        deal, run, title=title, actor=request.user,
                    )
                    if not run.match.get('initialization') and not deal.deal_summary and not deal.analyses.exists():
                        self._hydrate_new_deal_from_latest_analysis(deal, email)
                    if not deal.received_at and (email.date_received or email.date_sent):
                        deal.received_at = (email.date_received or email.date_sent).date()
                        deal.save(update_fields=['received_at'])
                    if email.graph_id and not deal.source_email_id:
                        deal.source_email_id = email.graph_id
                        deal.save(update_fields=['source_email_id'])
                    if new_deal_fund:
                        if new_deal_fund not in ('FUND1', 'FUND2', 'FUND3'):
                            raise ValidationError('Choose a valid fund.')
                        previous_fund = deal.fund
                        deal.fund = new_deal_fund
                        deal.fund_classification_state = 'EXPLICIT'
                        deal.fund_classification_source_type = 'USER_INPUT'
                        deal.fund_classification_source_id = f'email-ingestion:{run.id}'
                        deal.fund_classification_reviewed_by = request.user
                        deal.fund_classification_reviewed_at = timezone.now()
                        deal.save(update_fields=[
                            'fund', 'fund_classification_state', 'fund_classification_source_type',
                            'fund_classification_source_id', 'fund_classification_reviewed_by',
                            'fund_classification_reviewed_at',
                        ])
                        record_deal_field_changes(
                            deal, {'fund': (previous_fund, new_deal_fund)},
                            source_type=DealFieldProvenance.SourceType.HUMAN,
                            source_id=f'email-ingestion:{run.id}', changed_by=request.user,
                        )
                    profile = None
                    if responsibility_id:
                        profile = get_object_or_404(Profile, pk=responsibility_id, is_disabled=False)
                    EmailDealRelationshipService.assign_ia_team(
                        deal,
                        email,
                        fallback_user=request.user,
                        explicit_profile=profile,
                    )
                    EmailDealRelationshipService.link_primary_contact(deal, email)
                elif deal_id:
                    deal = get_object_or_404(Deal, pk=deal_id)
                else:
                    return Response({'error': 'Either deal_id or create_new_deal with new_deal_title is required.'}, status=400)

                run = confirm_decision(run_id, email=email, deal=deal, expected_revision=revision,
                    kind=request.data.get('classification'), actor=request.user)
                audit = EmailIngestionService.ensure_audit_log(run, requested_by=request.user)
                transaction.on_commit(
                    lambda run_id=run.id, audit_id=audit.id:
                    EmailIngestionService.dispatch(run_id, audit_log_id=str(audit_id))
                )
        except StaleEmailDecision as exc:
            return Response({'error': str(exc)}, status=409)
        except (ValueError, TypeError, ValidationError) as exc:
            return Response({'error': str(exc)}, status=400)
        return Response({
            **run_status(run, include_content=True),
            'audit_log_id': str(audit.id),
            'enabled': True,
        })

    @action(detail=True, methods=['get'], url_path='evidence-source')
    def evidence_source(self, request, pk=None):
        email = self.get_object()
        run = get_object_or_404(EmailIngestionRun, pk=request.query_params.get('run_id'), email=email)
        occurrence = get_object_or_404(
            run.occurrences.select_related('blob', 'contribution'),
            pk=request.query_params.get('occurrence_id'))
        if occurrence.blob_id:
            try:
                stream = io.BytesIO(occurrence.blob.read_bytes())
            except (OSError, ValueError):
                return Response({'error': 'The original email attachment is unavailable.'}, status=404)
            filename = PurePath(occurrence.metadata.get('name') or 'attachment').name
        elif occurrence.contribution_id:
            stream = io.BytesIO(occurrence.contribution.text.encode('utf-8'))
            filename = 'email-message.txt'
        else:
            return Response({'error': 'Source capture is pending.'}, status=409)
        response = FileResponse(stream, as_attachment=True, filename=filename, content_type='application/octet-stream')
        response['Cache-Control'] = 'private, no-store'
        response['X-Content-Type-Options'] = 'nosniff'
        return response
