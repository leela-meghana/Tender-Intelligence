"""Run from project root with python -m unittest discover -s tests -v."""
import os,tempfile,unittest
from unittest.mock import patch
temp=tempfile.TemporaryDirectory()
os.environ["TENDER_DATA_DIR"]=temp.name
os.environ["TENDER_ENABLE_DEMO"]="1"
os.environ.pop("TENDER_OLLAMA_MODEL",None)
from fastapi.testclient import TestClient
from app import app,make_pdf
from agents import discovery,documents

def signin(name):
    c=TestClient(app); assert c.post("/api/login",json={"username":name,"password":"Demo@1234"}).status_code==200
    return c
def tender(c): return c.get("/api/tenders").json()[0]["id"]

class SystemTests(unittest.TestCase):
    def test_01_three_verdicts(self):
        for name,verdict,score in [("demoa","GO",100),("demob","NO-GO",20),("democ","NEEDS REVIEW",80)]:
            c=signin(name); t=c.get("/api/tenders/"+tender(c)).json()
            self.assertEqual(t["analysis"]["verdict"],verdict); self.assertEqual(t["analysis"]["score"],score)
    def test_02_isolation(self):
        a,b=signin("demoa"),signin("demob"); t=tender(a); doc=a.get("/api/company").json()["documents"][0]["id"]
        for endpoint in [f"/tenders/{t}",f"/tenders/{t}/report",f"/documents/{t}/pdf",f"/documents/{doc}/pdf"]:
            self.assertEqual(b.get("/api"+endpoint).status_code,404)
        for route,body in [(f"/tenders/{t}/ask",{"question":"turnover"}),(f"/tenders/{t}/review",{"decision":"ACCEPT","note":"No access"})]:
            self.assertEqual(b.post("/api"+route,json=body).status_code,404)
        self.assertEqual(TestClient(app).get("/api/tenders").status_code,401)
        self.assertNotIn(t,b.get("/api/dataset").text)
    def test_03_pdf_report_and_qa(self):
        c=signin("demoa"); t=tender(c)
        q=c.post("/api/tenders/"+t+"/ask",json={"question":"What is the minimum turnover?"}).json()
        self.assertEqual(q["evidence"][0]["page"],1)
        self.assertIn("4 crore",q["evidence"][0]["quote"])
        pdf=c.get("/api/tenders/"+t+"/report")
        self.assertEqual(pdf.status_code,200); self.assertTrue(pdf.content.startswith(b"%PDF"))
        self.assertIn("GO", "".join(p["text"] for p in documents.pages_from_pdf(pdf.content)))
    def test_04_corrigendum_review_version(self):
        c=signin("demoa"); t=tender(c); route="/api/tenders/"+t
        self.assertEqual(c.post(route+"/review",json={"decision":"ACCEPT","note":"Checked sample source"}).status_code,200)
        self.assertTrue(c.get(route).json()["reviews"][0]["current"])
        self.assertEqual(c.post(route+"/demo-corrigendum").status_code,200)
        r=c.get(route).json()
        self.assertEqual(r["analysis"]["verdict"],"NO-GO")
        self.assertFalse(r["reviews"][0]["current"])
        self.assertEqual(r["analysis"]["changes"][0]["old"][0]["value"],40000000)
        self.assertEqual(r["analysis"]["changes"][0]["new"][0]["value"],70000000)
        self.assertIn("7 crore",c.post(route+"/ask",json={"question":"turnover"}).json()["evidence"][0]["quote"])
    def test_05_scraper_link_discovery(self):
        fixture='<a href="/tenders/civil.pdf">Civil construction tender</a><a href="corrigendum.pdf">Corrigendum</a><a href="https://evil.test/x.pdf">Ignore</a><a href="javascript:alert(1)">Ignore</a>'
        rows=discovery.discover_html(fixture,"https://test.gov.in/tenders/")
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[1]["type"],"Corrigendum")
        self.assertEqual(rows[0]["url"],"https://test.gov.in/tenders/civil.pdf")
        for bad in ["http://test.gov.in/a","https://localhost/a","https://test.gov.in.evil.test/pdf"]:
            with self.assertRaises(ValueError): discovery.allowed_url(bad)
    def test_06_scrape_import_and_provenance(self):
        c=signin("demob")
        fixture=make_pdf(["Minimum average annual turnover: INR 3 crore","Minimum experience: 4 years"])
        with patch("agents.discovery.fetch",return_value=(fixture,"application/pdf")):
            found=c.post("/api/discover",json={"url":"https://test.gov.in/civil.pdf"}).json()
            self.assertEqual(len(found),1)
            r=c.post("/api/import",json={"title":"Fixture public tender","url":found[0]["url"]})
        self.assertEqual(r.status_code,200)
        record=c.get("/api/tenders/"+r.json()["id"]).json()
        self.assertEqual(record["tender"]["origin"],"scraped")
        self.assertEqual(record["tender"]["source"],"https://test.gov.in/civil.pdf")
        self.assertEqual(record["tender"]["hash"],documents.sha(fixture))
        self.assertEqual(record["analysis"]["verdict"],"NO-GO")
    def test_07_uploaded_real_tender_not_certified(self):
        c=signin("democ"); data=make_pdf(["Minimum average annual turnover: INR 1 crore"])
        r=c.post("/api/upload",files={"file":("tender.pdf",data,"application/pdf")},data={"title":"Manual test"})
        self.assertEqual(r.status_code,200)
        rec=c.get("/api/tenders/"+r.json()["id"]).json()
        self.assertEqual(rec["analysis"]["verdict"],"NEEDS REVIEW")
        self.assertEqual(rec["tender"]["origin"],"upload")
    def test_08_private_company_registration(self):
        c=TestClient(app); credentials={"username":"tester","password":"safe-test-password","company":"Test Company"}
        self.assertEqual(c.post("/api/register",json=credentials).status_code,200)
        self.assertEqual(c.post("/api/login",json=credentials).status_code,200)
        self.assertEqual(c.get("/api/tenders").json(),[])
        data=make_pdf(["Average annual turnover: INR 12 lakh","Experience: 7 years"])
        r=c.post("/api/company/upload",files={"file":("company.pdf",data,"application/pdf")})
        self.assertEqual(r.status_code,200)
        self.assertEqual(c.get("/api/company").json()["profile"]["turnover"],1200000)
        self.assertEqual(c.get("/api/company").json()["profile"]["evidence"]["experience"]["page"],2)
        self.assertEqual(c.put("/api/company",json={"name":"Test Company","turnover":10000,"experience":7}).status_code,200)
        self.assertNotIn("turnover",c.get("/api/company").json()["profile"]["evidence"])
    def test_09_ambiguous_amounts(self):
        rows,unresolved=documents.clauses([{"page":1,"text":"Average annual turnover: 30% of estimated cost\nMinimum annual turnover: INR 4 crore\nMinimum annual turnover: INR 5 crore","method":"PDF text"}],"Ambiguous")
        self.assertEqual(len(rows),2)
        self.assertTrue(all(r["value"] in (40000000,50000000) for r in rows))
    def test_10_invalid_pdf(self):
        c=signin("democ")
        r=c.post("/api/upload",files={"file":("bad.pdf",b"invalid","application/pdf")},data={"title":"Bad"})
        self.assertEqual(r.status_code,400)

if __name__=="__main__": unittest.main()
