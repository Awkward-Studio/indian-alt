import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from contacts.services.directory_store import ACTIVE, Store, MissingSnapshot
from .directory_web import rank, candidate
from .directory_evidence import source_span, scoped_card
from bs4 import BeautifulSoup


def response(data, status=200):
    r = Mock(status_code=status, headers={})
    r.json.return_value = data
    return r


class StoreTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = Store("hosted", self.root, limit=1)
        self.store.endpoint = lambda side: "https://example.org"
        self.config = response({"engines": [{"name":name, "enabled":True}
                                for name in ["brave", "duckduckgo"]]})

    @patch("contacts.services.directory_store.requests.get")
    def test_keyless_then_offline(self, get):
        get.side_effect = [self.config, response({"results":[{"url":"https://sample.org","content":"sample"}]})]
        rows = self.store.search("A  B")
        self.assertEqual(rows[0]["description"],"sample")
        self.assertEqual(get.call_args.kwargs["params"]["engines"],"duckduckgo")
        self.assertNotIn("headers", get.call_args.kwargs)
        other = Store("offline",self.root,limit=0)
        self.assertEqual(other.search("A B"),rows)
        self.assertEqual(other.calls,0)
        with self.assertRaises(MissingSnapshot):
            other.search("else")
        self.assertEqual(get.call_count,2)

    @patch("contacts.services.directory_store.requests.get")
    def test_no_default_engines(self,get):
        get.return_value=response({"engines":[{"name":"brave","enabled":True}]})
        with self.assertRaises(RuntimeError):
            self.store.search("example")
        with self.assertRaises(ValueError):
            self.store.search("!brave example")
        get.assert_called_once()

    @patch("contacts.services.directory_store.requests.get")
    def test_captcha(self,get):
        get.side_effect=[self.config,response({"results":[], "unresponsive_engines":[["duckduckgo","CAPTCHA"]]})]
        with self.assertRaises(RuntimeError):
            self.store.search("test")
        self.assertGreater(self.store.delay("blocked"),800)
        with self.assertRaises(RuntimeError):
            self.store.search("different")
        self.assertEqual(get.call_count,2)

    @patch("contacts.services.directory_store.requests.get")
    def test_429(self,get):
        r=response({},429)
        r.headers["Retry-After"]="1800"
        get.side_effect=[self.config,r]
        with self.assertRaises(RuntimeError):
            self.store.search("test")
        self.assertGreater(self.store.delay("blocked"),1700)

    def test_page_replay(self):
        reader=Mock(return_value=("ok",b"<html>ok</html>"))
        url="https://example.org/team"
        self.store.page(url,reader)
        other=Store("offline",self.root)
        self.assertEqual(other.page(url,reader),reader.return_value)
        self.assertEqual(other.page(url+"1",reader)[0],"not_cached")
        reader.assert_called_once()

    def test_rank_and_card(self):
        self.assertLess(rank("https://example.org/about/","Jane Doe"),
                        rank("https://example.org/thought-leadership/news","Jane Doe"))
        self.assertIsNotNone(candidate("https://exampleglobal.in/team","Example"))
        html="<div><h4>Jane Doe</h4><h5>Managing Partner</h5><p>Jane holds an MBA.</p></div>"
        role,edu,_=scoped_card(BeautifulSoup(html,"html.parser"),"Jane Doe")
        self.assertEqual(role,"Managing Partner")
        self.assertIn("MBA",edu)
        self.assertEqual(source_span("MBA and her B.Com","MBA, B.Com","education"),"MBA and her B.Com")
        self.assertIsNone(source_span("MBA but not her B.Com","MBA, B.Com","education"))

    def test_adaptive_stop(self):
        from .directory_sync import Budget,enrich
        from .directory_extraction import Output
        store=Store("offline",self.root)
        row=dict(name="Jane Doe",firm="Example",type="BANKER",profile=None)
        import json
        for query in ['site:linkedin.com/in/ "Jane Doe" "example"', '"Jane Doe" "previously" "Example" appointment investment banking']:
            store.put("search",query,"local",json.dumps(dict(requested_engines=["bing"],
                      results=[dict(url="https://example.com/team",content="Jane Doe")])).encode())
        store.put("page","https://example.com/team","ok",b"<div><h2>Jane Doe</h2><p>Partner</p><p>MBA</p></div>")
        token=ACTIVE.set(store)
        self.addCleanup(ACTIVE.reset,token)
        with patch("ai_orchestrator.banker_research.time.sleep"), patch("ai_orchestrator.directory_sync.gemma",
              return_value=Output(title="Partner",title_source=1,education="MBA",education_source=1)):
            agents=Mock(),Mock()
            agents[1].run_sync.return_value.output.claims=[]
            data=enrich(row,agents,Budget(0,store),5,select=True)
        self.assertEqual(data["queries"], ['site:linkedin.com/in/ "Jane Doe" "example"'])
        self.assertEqual(data["query_decisions"][-1]["reason"],"current role supported")
        self.assertEqual(len(data["selected"]["grounded"]),2)
        self.assertEqual(store.calls,0)
