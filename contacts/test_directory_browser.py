"""Opt-in real browser test against the Django LiveServerTestCase database."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from unittest import skipUnless

from django.contrib.auth.models import User
from django.test import LiveServerTestCase
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from ai_orchestrator.directory_export import export
from banks.models import Bank
from .models import Contact, DirectoryProposal


@skipUnless(os.getenv("DIRECTORY_BROWSER_TEST") == "1", "Requires Chromium, esbuild and playwright-core")
class DirectoryBrowserTests(LiveServerTestCase):
    host = "127.0.0.1"

    def test_export_review_and_history(self):
        admin = User.objects.create_user("review-test-admin", is_staff=True)
        bank = Bank.objects.create(name="Original Firm")
        other = Bank.objects.create(name="Next Firm")
        records = []
        for name, field in [("Asha", "title"), ("Riya", "education"), ("Jane", "title"), ("Alex", "bank")]:
            person = Contact.objects.create(name=name+" Pilot", bank=bank, designation="Associate")
            fact = dict(url="https://example.org/team", excerpt="Director, MBA")
            if field == "bank":
                selected = {"change_leads": [dict(fact, match="first name only")]}
            else:
                selected = {"grounded": {field:dict(fact, value="MBA" if field=="education" else "Director")}}
            records.append(dict(contact=dict(id=str(person.pk), name=person.name, firm=bank.name),
                                selected=selected, status="review", checked_at=timezone.now().isoformat()))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"sample.review.json"
            export(records,path)
            person = Contact.objects.create(name="Morgan Pilot", bank=bank, designation="VP")
            events = [dict(kind="Employer page", role=role, employer=bank.name, start="", end="",
                           captured="", source=f"https://example.org/{i}", excerpt=role)
                      for i, role in enumerate(["Director", "VP"])]
            case = dict(contact_id=str(person.pk), name=person.name, firm=bank.name, field="designation",
                        proposed="", observed_at=timezone.now().isoformat(), source=events[0]["source"],
                        excerpt="Director", resolution=dict(reason="Employer pages disagree.", events=events))
            manual = Path(tmp)/"manual.review.json"
            manual.write_text(json.dumps([case]))
            proc = subprocess.run(["node","tests/directory-review-live.cjs"], timeout=90,
                                  cwd=Path(__file__).resolve().parents[2]/"india-alternatives-dms",
                                  text=True, capture_output=True,
                                  input=json.dumps(dict(origin=self.live_server_url, filename=str(path), manual=str(manual),
                                                        bank=dict(name=other.name,id=str(other.id)),
                                                        token=str(AccessToken.for_user(admin)))))
            self.assertEqual(proc.returncode,0,proc.stderr[-1400:])
        self.assertEqual(Contact.objects.get(name="Morgan Pilot").designation,"Director")
        self.assertEqual(Contact.objects.get(name="Asha Pilot").designation,"Director")
        self.assertEqual(Contact.objects.get(name="Riya Pilot").education,"BSc")
        self.assertEqual(Contact.objects.get(name="Jane Pilot").designation,"Associate")
        self.assertEqual(Contact.objects.get(name="Alex Pilot").bank,other)
        self.assertEqual(DirectoryProposal.objects.filter(reviewer=admin,note="Checked in browser").count(),4)
        self.assertFalse(DirectoryProposal.objects.filter(status="PENDING").exists())
