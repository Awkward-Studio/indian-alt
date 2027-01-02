"""Refresh selected Screener profiles after a read-only comparison."""
from django.core.management.base import BaseCommand, CommandError

from deals.models import VentureIntelligenceCompanyProfile
from deals.services.screener import ScreenerCompanyService, _check_identity


class Command(BaseCommand):
    help = "Compare linked Screener profiles with the source. Writes require --apply and explicit profile IDs."

    def add_arguments(self, parser):
        parser.add_argument("--profile", action="append", default=[])
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        ids = options["profile"]
        if options["apply"] and not ids:
            raise CommandError("Select reviewed records with --profile before applying.")
        profiles = VentureIntelligenceCompanyProfile.objects.filter(
            data_source="screener", deal_relations__relation_type="competitor",
        ).distinct()
        if ids:
            profiles = profiles.filter(pk__in=ids)
            if profiles.count() != len(set(ids)):
                raise CommandError("Selection includes missing or non-Screener competitor profiles.")
        service = ScreenerCompanyService()
        failed = 0
        for profile in profiles:
            try:
                if "(merged)" in profile.name.casefold():
                    self.stdout.write(f"ARCHIVED {profile.pk} {profile.name}")
                    continue
                raw = service.fetch_screener_direct_snapshot(
                    ticker=profile.ticker or "", screener_url=profile.screener_url or "")
                if not raw.get("is_listed") or not raw.get("exchange_ids"):
                    raise ValueError("No active exchange identity.")
                _check_identity(raw, profile.name, profile.ticker or "")
                snapshot = service.normalize_snapshot(raw, fallback_name=profile.name)
                groups = ("profit_loss", "balance_sheet", "cash_flow", "quarterly_financials")
                if not all(snapshot[group] for group in groups):
                    raise ValueError("Incomplete financial tables.")
                if not snapshot["snapshot"]["peers"] and (profile.public_market_snapshot or {}).get("peers"):
                    raise ValueError("Empty peer table requires review.")
                relation = profile.deal_relations.filter(relation_type="competitor").first()
                existing = profile.financial_statements.filter(data_source="screener")
                rows = sum(len(snapshot[group]) for group in groups)
                self.stdout.write(
                    f"{profile.pk} {profile.name} {profile.ticker} -> {snapshot['ticker']} "
                    f"{raw['statement_basis']} {existing.count()} saved / {rows} source rows")
                if options["apply"]:
                    service.persist_snapshot(relation.deal, {}, snapshot, expected_profile=profile)
                    self.stdout.write(f"UPDATED {profile.pk}")
            except Exception as exc:
                failed += 1
                self.stderr.write(f"REVIEW {profile.pk} {profile.name}: {exc}")
        if failed:
            raise CommandError(f"{failed} profile(s) require review.")
