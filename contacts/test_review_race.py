from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.auth.models import User
from django.db import connections
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from .models import Contact, DirectoryProposal
from .directory_review import stage


class DecisionRaceTests(TransactionTestCase):
    def test_concurrent_decisions_commit_once(self):
        people=[User.objects.create_user(f"reviewer{i}",is_staff=True) for i in range(2)]
        person=Contact.objects.create(name="Jane Doe",designation="VP")
        stage([dict(contact_id=person.id,name=person.name,firm="",field="designation",
                    proposed="Director",source="https://example.org/team",excerpt="Director",
                    observed_at=timezone.now())],people[0])
        url=reverse("directory-review-decide",args=[DirectoryProposal.objects.get().pk])
        barrier=Barrier(2)

        def send(i):
            try:
                client=APIClient()
                client.force_authenticate(people[i])
                barrier.wait(timeout=8)
                return client.post(url,{"decision":("accept","reject")[i]},format="json").status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            codes=list(pool.map(send,range(2)))
        self.assertEqual(sorted(codes),[200,409])
        person.refresh_from_db()
        proposal=DirectoryProposal.objects.get()
        self.assertEqual(proposal.reviewer, people[codes.index(200)])
        self.assertEqual(person.designation, "Director" if codes[0]==200 else "VP")
        self.assertEqual(proposal.saved,person.designation)
