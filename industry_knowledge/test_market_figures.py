from django.test import TestCase

from .models import Industry
from .serializers import IndustryDetailSerializer, IndustryListSerializer


class MarketFigureTests(TestCase):
    def test_gold_jewellery_spending(self):
        industry = Industry.objects.create(name="Gold jewellery")
        rows = [
            dict(geography=place, value=amount, currency="USD", scale="billion",
                 status="Actual", period="2025", published="2026-01-29",
                 source="World Gold Council",
                 url="https://www.gold.org/goldhub/research/gold-demand-trends/gold-demand-trends-full-year-2025/jewellery")
            for place, amount in [("India", "49"), ("Global", "172")]
        ]
        def patch(values):
            return IndustryDetailSerializer(industry, data={"market_figures": values}, partial=True)
        update = patch(rows)
        self.assertTrue(update.is_valid(), update.errors)
        update.save()
        industry.refresh_from_db()
        self.assertEqual(IndustryListSerializer(industry).data["market_figures"], rows)
        self.assertEqual(IndustryDetailSerializer(industry).data["market_figures"], rows)
        self.assertFalse(patch([{"value": "1"}]).is_valid())
        self.assertFalse(patch([{**rows[0], "url": "ftp://example.com"}]).is_valid())
        del rows[0]["period"]
        update = patch(rows)
        self.assertTrue(update.is_valid(), update.errors)
        self.assertEqual(update.validated_data["market_figures"][0]["period"], "")
