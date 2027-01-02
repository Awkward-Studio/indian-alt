from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from contacts.services.directory_store import ACTIVE, Store
from .directory_employers import canonical, known_domain, routes
from .directory_evidence import collect, grounded
from .directory_sync import choose_query


class EmployerTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store("offline", Path(tmp.name))
        self.addCleanup(ACTIVE.reset, ACTIVE.set(self.store))
        self.url = "https://meridianadvisors.in/team"

    def test_legal_names(self):
        self.assertEqual(canonical("Meridian Advisors Pvt. Ltd."), "meridian advisors")
        self.assertEqual(known_domain("AVENDUS Capital Private Limited"), "avendus.com")
        self.assertIsNone(known_domain("Avendus Venture Partners"))
        self.assertNotEqual(canonical("Om Finance"), canonical("Om Financial"))

    def test_reuse_with_separate_people(self):
        self.store.put("page", self.url, "ok",
            b"<div><h2>Jane Doe</h2><p>Partner</p></div><div><h2>Pat Li</h2><p>Associate</p></div>")
        for name, role in [("Jane Doe","Partner"),("Pat Li","Associate")]:
            b = collect(name,"Meridian Advisors Private Limited",[])
            self.assertTrue(b["checks"][0]["indexed"])
            self.assertEqual(b["fields"]["title"], {self.url:role})
        self.assertFalse(collect("Jane Doe","Other Firm",[])["checks"])
        self.assertEqual(self.store.calls,0)

    def test_superseded_snapshot(self):
        self.store.put("page", self.url, "ok", b"<h1>Meridian Advisors</h1>")
        self.assertEqual(routes(self.store,"Meridian Advisors","Jane Doe",None),[self.url])
        self.store.put("page", self.url, "403", b"")
        self.assertEqual(routes(self.store,"Meridian Advisors","Jane Doe",None),[])

    def test_alias_needs_confirmation(self):
        u = "https://meridianglobal.in/team"
        self.store.put("page", u, "ok", b"<div><h3>Jane Doe</h3><p>Partner</p></div>")
        self.assertFalse(collect("Jane Doe","Meridian",[u])["fields"]["title"])
        self.store.put("page", u, "ok", b"<title>Meridian Global</title><div><h3>Jane Doe</h3><p>Partner</p></div>")
        self.assertEqual(collect("Jane Doe","Meridian",[])["fields"]["title"],{u:"Partner"})

    def test_navigation(self):
        root = "https://meridianadvisors.in/"
        self.store.put("page",root,"ok",b'<a href="/thought-leadership/story">Team</a>'
                       b'<a href="/about">About</a><a href="/en/directory">Meet our team</a>')
        self.store.put("page",root+"en/directory","ok",b'<a href="/bio/123">Jane Doe</a>')
        self.store.put("page",root+"bio/123","ok",b"<div><h3>Jane Doe</h3><p>Partner</p><p>MBA</p></div>")
        b=collect("Jane Doe","Meridian Advisors",[])
        self.assertEqual([c["url"] for c in b["checks"]],[root,root+"en/directory",root+"bio/123"])
        self.assertEqual(b["fields"]["education"],{root+"bio/123":"MBA"})

    def test_plan(self):
        row=dict(name="Jane Doe",type="BANKER")
        bundle=dict(conflict=False,fields=dict(title={self.url:"Partner"},education={}))
        ask=lambda sent:choose_query(row,"Meridian Advisors",bundle,sent)
        first,reason=ask([])
        self.assertEqual(reason,"employment history")
        self.assertEqual(ask([first])[1],"missing education")
        bundle["fields"]["education"][self.url]="MBA"
        self.assertIsNone(ask([first])[0])
        bundle["fields"]["title"].clear()
        self.assertTrue(ask([first])[0].startswith("site:meridianadvisors.in"))
        bundle["conflict"]=True
        self.assertIsNone(ask([])[0])

    def test_non_degree(self):
        b=dict(conflict=False,fields=dict(title={},education={self.url:"An IIT-IIM alumnus"}))
        self.assertFalse(grounded(b,dict(education="An IIT-IIM alumnus",education_source=1,
                                         title="",title_source=0)))
