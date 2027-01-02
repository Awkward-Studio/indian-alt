import json
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import pymupdf

from contacts.services.directory_store import Store
from .directory_sources import linkedin_profiles, source_queries, attach_profiles
from .directory_documents import investigate, documents, pdf_text, resource_url
from .directory_export import proposals
from .directory_web import read_resource
from .banker_research import research, review, Findings
from .directory_sync import choose_query


NAME = "Hema Roy"
FIRM = "Willow Capital"
PROFILE = "https://www.linkedin.com/in/hema-roy/"


def profile(title="Hema Roy - Director at Willow Capital", content="", url=PROFILE):
    return dict(title=title, content=content, url=url)


class Profiles(TestCase):
    def test_alias_and_repeat_snippets(self):
        group = linkedin_profiles(NAME,FIRM,[
            profile(content="Experience: Willow Capital · Location: Pune"),
            profile(content="Education: State University · Skills: M&A",
                    url="https://in.linkedin.com/in/hema-roy?trk=test"),
            profile(content="Education: State University · Skills: M&A"),
            profile(title="Alice Roy - Director",content="Hema Roy - Willow Capital",url=PROFILE.rstrip("/")+"-other/"),
        ])
        self.assertEqual(group["candidate"],PROFILE)
        self.assertEqual(group["excluded"],1)
        self.assertEqual(len(group["profiles"]),1)
        person = group["profiles"][0]
        self.assertEqual(person["hits"],3)
        self.assertEqual(len(person["snippets"]),2)
        self.assertEqual(person["fields"]["education"],["State University"])
        self.assertEqual(person["fields"]["role and employer"],["Director at Willow Capital"])
        self.assertEqual(person["fields"]["location"],["Pune"])

    def test_ambiguity_and_anchor(self):
        other = "https://www.linkedin.com/in/roy-hema/"
        hits = [profile(),profile(url=other,content="Education: Other School")]
        unresolved = linkedin_profiles(NAME,FIRM,hits)
        self.assertTrue(unresolved["ambiguous"])
        self.assertIsNone(unresolved["candidate"])
        chosen = linkedin_profiles(NAME,FIRM,hits,recorded=PROFILE)
        self.assertEqual(chosen["candidate"],PROFILE)
        self.assertNotIn("education",chosen["profiles"][0]["fields"])

    def test_wrong_owner_and_unsupported_urls(self):
        hits = [profile(url="https://linkedin.com.evil.org/in/hema-roy"),
                profile(url="https://www.linkedin.com/posts/hema-roy"),
                profile(title="Hema Roy Jain - Associate at Willow Capital",content="Hema Roy"),
                profile(title="Meet Hema Roy - Director at Willow Capital")]
        self.assertFalse(linkedin_profiles(NAME,FIRM,hits)["profiles"])
        with patch("ai_orchestrator.directory_web.socket.getaddrinfo") as dns:
            self.assertEqual(read_resource(PROFILE,pdf=False)[0],"profile_search_only")
            dns.assert_not_called()

    def test_truncated_and_contact_details(self):
        hit = profile(content="Education: Institute of... · Skills: M&A · test@sample.org +91 98765 43210")
        group = linkedin_profiles(NAME,FIRM,[hit])
        self.assertNotIn("education",group["profiles"][0]["fields"])
        self.assertNotIn("test@sample",json.dumps(group))
        self.assertNotIn("98765",json.dumps(group))

    def test_change_hint_never_imports_headline(self):
        b = dict(fields=dict(title={"https://willowcapital.in/team":"Director"},education={}))
        attach_profiles(b,NAME,FIRM,PROFILE,[profile("Hema Roy - Partner at Other Company",
                                                     "Experience: Willow Capital · Location: Pune")])
        self.assertTrue(b["title_conflict"])
        self.assertFalse(b["fields"]["title"])
        self.assertFalse(list(proposals([dict(contact=dict(id=1,name=NAME,firm=FIRM),checked_at="test",
                                                status="review",selected=b)])))

    def test_planning(self):
        queries = source_queries(NAME,FIRM)
        bundle=dict(fields={"title":{},"education":{}},conflict=False,linkedin={})
        row=dict(name=NAME,type="BANKER")
        sent=[]
        for _ in range(9):
            q,reason = choose_query(row,FIRM,bundle,sent)
            if not q:
                break
            sent.append(q)
        self.assertEqual(sent[0],queries["linkedin"])
        self.assertTrue(set(queries.values()).issubset(sent))
        self.assertEqual(len(sent),len(set(sent)))

    @patch("ai_orchestrator.banker_research.time.sleep")
    def test_full_batches(self,sleep):
        planner,extractor=Mock(),Mock()
        hits=[profile(url=f"https://event.org/speaker/{i}",content=f"Director {i}") for i in range(8)]
        extractor.run_sync.side_effect=[
            Mock(output=Findings(claims=[dict(field="designation",value="Director 0",source=0)])),
            Mock(output=Findings(claims=[dict(field="designation",value="Director 7",source=1)]))]
        data=review(research(NAME,FIRM,planner,extractor,lookup=lambda q:hits,
                             query_builder=lambda *args:["query"]))
        self.assertEqual(len(data["evidence"]),8)
        self.assertEqual(data["evidence"][-1]["candidate_fields"]["designation"],["Director 7"])
        self.assertEqual(extractor.run_sync.call_count,2)


class Documents(TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store=Store("offline",Path(root.name),limit=0)

    def test_pdf_page_and_date(self):
        url="https://example.org/annual%20report.pdf"
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((60,70),"First page unrelated.")
            pdf.new_page().insert_text((60,70),"July 20, 2020: Hema Roy, Director at Willow Capital, advised the sale.")
            self.store.put("pdf",url,"ok",pdf.tobytes())
        with patch("ai_orchestrator.directory_documents.read_resource") as net:
            report=investigate(self.store,NAME,FIRM,[profile(url=url+"#page=2")])
            net.assert_not_called()
        item=report["evidence"][0]
        self.assertEqual(item["page"],2)
        self.assertEqual(item["date_mention"],"July 20, 2020")
        self.assertEqual(item["role_mention"],"Director")
        self.assertEqual(item["basis"],"affiliation")

    def test_no_text_and_invalid(self):
        with pymupdf.open() as pdf:
            pdf.new_page()
            self.assertEqual(pdf_text(pdf.tobytes())["status"],"no_text")
        self.assertEqual(pdf_text(b"<html>not PDF</html>")["status"],"invalid_pdf")
        self.assertIsNone(resource_url("https://server.org/%2fsecret"))
        self.assertIsNone(resource_url("https://www.linkedin.com/in/hema-roy/"))

    def test_deal_and_speaker(self):
        hits = []
        for path in ["summit/speakers","transactions"]:
            u = "https://event.org/"+path
            hits.append(profile(url=u))
            self.store.put("page",u,"ok",b"<p>Hema Roy, Director at Willow Capital</p>")
        d = investigate(self.store,NAME,FIRM,hits)
        self.assertEqual({x["kind"] for x in d["evidence"]},{"conference","transaction"})
        self.assertFalse(any("grounded" in x for x in d["evidence"]))

    def test_unrelated_pdf_and_duplicates(self):
        unrelated = profile(title="Other firm",url="https://bank.org/2020.pdf")
        relevant = profile(url="https://willowcapital.in/event.pdf")
        candidates=documents(NAME,FIRM,[unrelated,relevant,relevant])
        self.assertEqual([c["url"] for c in candidates],[relevant["url"]])
