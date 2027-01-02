from unittest import TestCase
from unittest.mock import patch

from .directory_identity import resolve, relationship
from .directory_evidence import collect, grounded
from .directory_export import proposals


PERSON = "Amy Roy"
FIRM = "Example Advisors"
PROFILE = "https://www.linkedin.com/in/amy-roy/"
TEAM = "https://exampleadvisors.in/team"
BIO = "https://summit.org/amy-roy"
CLAIM = "Amy Roy is a Partner at Example Advisors."


def hit(url, title=CLAIM):
    return {"url": url, "title": title}


def match(hits, linked=False, recorded=None):
    b = dict(fields={"title": {TEAM:"Partner"} if linked else {}, "education": {}},
             conflict=False, links=[PROFILE] if linked else [])
    return resolve(PERSON, FIRM, recorded, b, hits)


class IdentityTests(TestCase):
    def test_canonical_profile(self):
        b = match([hit("https://in.linkedin.com/in/amy-roy?trk=test","Amy Roy - Partner")],True)
        self.assertTrue(b["identity"]["verified"])
        self.assertEqual(b["identity"]["status"],"profile linked")

    def test_exact_record_without_employer_is_not_enough(self):
        b = match([hit(PROFILE,"Amy Roy - Partner")],recorded=PROFILE)
        self.assertFalse(b["identity"]["verified"])

    def test_conflicting_record(self):
        b = match([],True,"https://www.linkedin.com/in/another/")
        self.assertTrue(b["conflict"])
        self.assertFalse(b["fields"]["title"])

    def test_wrong_name_on_linked_profile(self):
        b = match([hit(PROFILE,"Amit Roy - Partner at Example Advisors")],True)
        self.assertTrue(b["conflict"])
        self.assertFalse(b["identity"]["verified"])

    def test_same_name_different_profiles(self):
        b = match([hit(PROFILE,"Amy Roy - Partner at Example Advisors"),
                   hit(PROFILE.rstrip("/")+"2/","Amy Roy - Director at Example Advisors")])
        self.assertTrue(b["conflict"])
        self.assertEqual(b["identity"]["status"],"ambiguous identity")

    def test_copied_content(self):
        b = match([hit(BIO),hit(BIO),hit("https://copy.org/person")])
        self.assertEqual(len(b["identity"]["publishers"]),1)
        self.assertFalse(b["identity"]["verified"])

    def test_shared_publisher(self):
        b=match([hit("https://one.press.co.in/amy"),hit("https://two.press.co.in/roy",CLAIM+" More")])
        self.assertEqual(b["identity"]["publishers"],["press.co.in"])

    def test_weak_leads_stay_out_of_proposals(self):
        b=match([hit(BIO),hit("https://news.org/roy",CLAIM+" Biography")])
        self.assertEqual(b["identity"]["status"],"multi-source lead")
        self.assertFalse(b["identity"]["verified"])
        self.assertEqual(list(proposals([self.record(b)])),[])

    def test_wrong_employer_and_history(self):
        for text in ("Amy Roy was a Partner at Example Advisors", "Amy Roy previously worked at Example Advisors",
                     "Amy Roy met Kim Doe, Partner at Example Advisors", "Amy Roy is a Partner at Example AdvisorsX",
                     "Amy Roy is a Partner at Other. Example Advisors was an investor."):
            self.assertNotEqual(relationship(text,PERSON,FIRM),"affiliation")
        self.assertEqual(relationship(CLAIM,PERSON,FIRM),"affiliation")

    def test_hiring_and_portfolio(self):
        b=match([hit("https://example.org/portfolio/amy"),hit("https://linkedin.com/posts/amy")])
        self.assertFalse(b["identity"]["sources"])

    def record(self,b):
        return dict(contact=dict(id=1,name=PERSON,firm=FIRM),selected=b,status="review",checked_at="today")

    def test_conflicting_title_blocks_export_even_with_old_prediction(self):
        b=match([hit(BIO,"Amy Roy is a Director at Example Advisors")],True)
        self.assertTrue(b["title_conflict"])
        self.assertFalse(b["fields"]["title"])
        b['grounded']={"title":dict(value="Partner",url=TEAM,excerpt="Partner")}
        self.assertFalse(list(proposals([self.record(b)])))

    def test_two_source_education_requires_link_and_employer(self):
        page = f'<article><h2>Amy Roy</h2><p>Partner</p><a href="{PROFILE}">Profile</a></article>'
        for profile,employer,allowed in [(PROFILE,FIRM,True),(PROFILE,"Other",False),(PROFILE+"2",FIRM,False)]:
            bio = (f'<article><h2>Amy Roy</h2><a href="{profile}">Profile</a>'
                   f'<p>Amy Roy is a Partner at {employer}.</p><p>Amy Roy holds an MBA.</p></article>')
            with patch("ai_orchestrator.directory_evidence._read",
                       side_effect=lambda url: ("ok",(page if url==TEAM else bio).encode())):
                b=collect(PERSON,FIRM,[TEAM,BIO])
            self.assertEqual(bool(b["fields"]["education"]),allowed)
            if allowed:
                f=grounded(b,dict(title="Partner",title_source=1,education="MBA",education_source=2))
                self.assertEqual(f["education"]["url"],BIO)
                self.assertEqual(f["title"]["url"],TEAM)

    def test_same_name_two_people_on_one_team(self):
        page = "".join(f'<div><h2>Amy Roy</h2><p>Director</p><a href="{PROFILE.rstrip("/")}{i}/">Link</a></div>'
                       for i in range(2))
        with patch("ai_orchestrator.directory_evidence._read",return_value=("ok",page.encode())):
            b = collect(PERSON,FIRM,[TEAM])
        self.assertTrue(b["conflict"])
        self.assertFalse(b["fields"]["title"])

    def test_recorded_url_and_employer_link(self):
        self.assertTrue(match([],True,PROFILE)["identity"]["verified"])
