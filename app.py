import os, sqlite3, json, secrets, hashlib, hmac, uuid, io, re
from datetime import datetime, timezone, date
from pathlib import Path
from xml.sax.saxutils import escape
from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form, Depends
from fastapi.responses import FileResponse, Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.pagesizes import A4
from agents import discovery, documents, workflow, generation
import fitz

ROOT=Path(__file__).resolve().parent
DATA=Path(os.getenv("TENDER_DATA_DIR",str(ROOT/"data")))
DATA.mkdir(parents=True,exist_ok=True)
DB=DATA/"tenders.sqlite3"
app=FastAPI(title="Tender Intelligence & Bid Decision Support System")
app.mount("/static",StaticFiles(directory=ROOT/"static"),name="static")

def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
def connect():
    db=sqlite3.connect(DB,timeout=10)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db
def uid(): return uuid.uuid4().hex
def encode(v): return json.dumps(v,ensure_ascii=False)
def password_hash(password,salt=None):
    salt=salt or secrets.token_hex(16)
    return salt+":"+hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),200000).hex()
def verify_password(password,hashed): return hmac.compare_digest(password_hash(password,hashed.split(":")[0]),hashed)

def init():
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS companies(id TEXT PRIMARY KEY,name TEXT NOT NULL,profile TEXT NOT NULL,demo INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,tenant TEXT NOT NULL REFERENCES companies(id),username TEXT UNIQUE NOT NULL,password TEXT NOT NULL,role TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY,tenant TEXT NOT NULL REFERENCES companies(id),parent TEXT,kind TEXT NOT NULL,title TEXT NOT NULL,source TEXT,hash TEXT NOT NULL,pages TEXT NOT NULL,pdf BLOB NOT NULL,created TEXT NOT NULL,origin TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS docs_scope ON docs(tenant,parent,kind);
        CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,tender TEXT NOT NULL,decision TEXT NOT NULL,note TEXT NOT NULL,created TEXT NOT NULL,fingerprint TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT,tenant TEXT NOT NULL,actor TEXT NOT NULL,action TEXT NOT NULL,detail TEXT NOT NULL,created TEXT NOT NULL);
        """)
        if os.getenv("TENDER_ENABLE_DEMO","1")=="1":
            for key,name,values in [("a","Apex Civil Works",{"turnover":65000000,"emd":1200000,"experience":9,"similar_works":5}),("b","Bridgeway Contractors",{"turnover":18000000,"emd":350000,"experience":2,"similar_works":1}),("c","Cedar Infrastructure",{"turnover":65000000,"emd":None,"experience":8,"similar_works":4})]:
                tenant="demo-"+key
                if db.execute("SELECT 1 FROM companies WHERE id=?",(tenant,)).fetchone(): continue
                profile={"name":name,**values,"evidence":{}}
                db.execute("INSERT INTO companies VALUES(?,?,?,1)",(tenant,name,encode(profile)))
                db.execute("INSERT INTO users VALUES(?,?,?,?,?)",(uid(),tenant,"demo"+key,password_hash("Demo@1234"),"reviewer"))
                texts=["SYNTHETIC DEMONSTRATION TENDER - NOT AN OFFICIAL NOTICE\nTender ID: DEMO-CIVIL-001\nRoad resurfacing and drainage works\nScope: civil construction of roads and stormwater drainage.\nMinimum average annual turnover: INR 4 crore\nEarnest money deposit (EMD): INR 8 lakh", "SYNTHETIC DEMONSTRATION - Eligibility continued\nMinimum experience: 5 years\nMinimum completed similar works: 3\nBid submission deadline: 2099-12-31"]
                save_doc(db,tenant,"Synthetic road & drainage tender",make_pdf(texts),"synthetic",None,"synthetic",None)
                doc_text="SYNTHETIC COMPANY PROFILE - NOT VERIFIED FINANCIAL DATA\n"
                for k,v in values.items():
                    if v is None: continue
                    name_label={"turnover":"Average annual turnover","emd":"EMD capacity","experience":"Experience","similar_works":"Completed similar works"}[k]
                    doc_text+=f"{name_label}: "+(f"INR {v}" if k in ("turnover","emd") else f"{v} years" if k=="experience" else str(v))+"\n"
                profile_doc=save_doc(db,tenant,"Synthetic company evidence",make_pdf([doc_text]),"company",None,"synthetic",None)
                extracted=documents.profile_from_pages(profile_doc["pages"])
                profile["evidence"]={k:{**v,"document":profile_doc["title"],"document_id":profile_doc["id"]} for k,v in extracted.items()}
                db.execute("UPDATE companies SET profile=? WHERE id=?",(encode(profile),tenant))

def make_pdf(texts):
    doc=fitz.open()
    for txt in texts:
        page=doc.new_page()
        page.insert_textbox(fitz.Rect(45,45,550,790),txt,fontsize=12,fontname="helv",lineheight=1.5)
    b=doc.tobytes(); doc.close(); return b

def audit(db,user,action,detail):
    db.execute("INSERT INTO audit(tenant,actor,action,detail,created) VALUES(?,?,?,?,?)",(user["tenant"],user["username"],action,detail[:500],now()))

def save_doc(db,tenant,title,data,kind,source,origin,parent):
    if not title.strip(): raise ValueError("Enter a document title.")
    digest=documents.sha(data)
    old=db.execute("SELECT id FROM docs WHERE tenant=? AND hash=? AND kind=? AND parent IS ?",(tenant,digest,kind,parent)).fetchone()
    if old:
        existing = get_doc(db, tenant, old["id"])

        if any(
            p["method"] == "Needs OCR review"
            for p in existing["pages"]
        ):
            pages = documents.pages_from_pdf(data)

            db.execute(
                "UPDATE docs SET pages=? WHERE tenant=? AND id=?",
                (encode(pages), tenant, old["id"])
            )

            return get_doc(db, tenant, old["id"])

        return existing
    pages=documents.pages_from_pdf(data); ident=uid()
    db.execute("INSERT INTO docs VALUES(?,?,?,?,?,?,?,?,?,?,?)",(ident,tenant,parent,kind,title.strip()[:220],source,digest,encode(pages),data,now(),origin))
    return get_doc(db,tenant,ident)
def row_doc(row):
    d=dict(row); d.pop("pdf",None)
    if "pages" in d: d["pages"]=json.loads(d["pages"])
    return d
def get_doc(db,tenant,ident):
    row=db.execute("SELECT id,tenant,parent,kind,title,source,hash,pages,created,origin FROM docs WHERE tenant=? AND id=?",(tenant,ident)).fetchone()
    if not row: raise HTTPException(404,"Document not found")
    return row_doc(row)
def get_tender(db,user,ident):
    d=get_doc(db,user["tenant"],ident)
    if d["kind"] not in ("tender","synthetic"): raise HTTPException(404,"Tender not found")
    return d
def analysis_data(db,user,ident):
    tender=get_tender(db,user,ident)
    am=[row_doc(r) for r in db.execute("SELECT id,tenant,parent,kind,title,source,hash,pages,created,origin FROM docs WHERE tenant=? AND parent=? AND kind='corrigendum' ORDER BY rowid",(user["tenant"],ident))]
    profile=json.loads(db.execute("SELECT profile FROM companies WHERE id=?",(user["tenant"],)).fetchone()[0])
    analysis=workflow.run(tender,am,profile)
    fingerprint=hashlib.sha256(encode([tender["hash"],[d["hash"] for d in am],profile,date.today().isoformat()]).encode()).hexdigest()
    reviews=[dict(r) for r in db.execute("SELECT decision,note,created,fingerprint FROM reviews WHERE tenant=? AND tender=? ORDER BY rowid DESC",(user["tenant"],ident))]
    for r in reviews: r["current"]=r.pop("fingerprint")==fingerprint
    return {"tender":tender,"amendments":am,"profile":profile,"analysis":analysis,"reviews":reviews,"fingerprint":fingerprint}
def user_scope(request:Request):
    tok=request.cookies.get("ti_session")
    if not tok: raise HTTPException(401,"Sign in first.")
    with connect() as db:
        row=db.execute("SELECT u.id,u.tenant,u.username,u.role,c.name,c.demo FROM sessions s JOIN users u ON s.user_id=u.id JOIN companies c ON c.id=u.tenant WHERE s.token=? AND s.expires>strftime('%s','now')",(hashlib.sha256(tok.encode()).hexdigest(),)).fetchone()
    if not row: raise HTTPException(401,"Session expired. Sign in again.")
    return dict(row)

@app.middleware("http")
async def protect(request,call_next):
    if request.method not in ("GET","HEAD","OPTIONS"):
        origin=request.headers.get("origin")
        if origin and origin.rstrip("/")!=str(request.base_url).rstrip("/"): return JSONResponse({"detail":"Cross-origin request refused"},403)
    response=await call_next(request)
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["X-Frame-Options"]="DENY"
    response.headers["Referrer-Policy"]="no-referrer"
    response.headers["Cache-Control"]="no-store"
    return response

class Login(BaseModel):
    username:str=Field(min_length=1,max_length=80)
    password:str=Field(min_length=1,max_length=128)
class Register(Login):
    company:str=Field(min_length=2,max_length=120)
class Source(BaseModel):
    url:str=Field(max_length=2000)
class Import(Source):
    title:str=Field(min_length=1,max_length=220)
    parent:str|None=None
class Profile(BaseModel):
    name:str=Field(min_length=1,max_length=120)
    turnover:float|None=Field(None,ge=0,le=1e14)
    emd:float|None=Field(None,ge=0,le=1e14)
    experience:int|None=Field(None,ge=0,le=100)
    similar_works:int|None=Field(None,ge=0,le=100000)
class Question(BaseModel):
    question:str=Field(min_length=2,max_length=600)
class Review(BaseModel):
    decision:str
    note:str=Field(min_length=4,max_length=2000)

@app.get("/")
def home(): return FileResponse(ROOT/"static/index.html")
@app.post("/api/register")
def register(body:Register):
    if len(body.password)<10: raise HTTPException(400,"Choose at least 10 characters.")
    username=body.username.strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]{3,80}",username): raise HTTPException(400,"Use a username of 3+ letters, numbers, dot, dash or underscore.")
    tenant=uid()
    try:
        with connect() as db:
            db.execute("INSERT INTO companies VALUES(?,?,?,0)",(tenant,body.company,encode({"name":body.company,"evidence":{}})))
            db.execute("INSERT INTO users VALUES(?,?,?,?,?)",(uid(),tenant,username,password_hash(body.password),"reviewer"))
    except sqlite3.IntegrityError: raise HTTPException(409,"Username unavailable.")
    return {"message":"Account created. Sign in."}
@app.post("/api/login")
def login(body:Login):
    with connect() as db:
        row=db.execute("SELECT id,tenant,username,password FROM users WHERE username=?",(body.username.strip().lower(),)).fetchone()
        if not row or not verify_password(body.password,row["password"]): raise HTTPException(401,"Invalid credentials.")
        token=secrets.token_urlsafe(32)
        db.execute("INSERT INTO sessions VALUES(?,?,strftime('%s','now')+28800)",(hashlib.sha256(token.encode()).hexdigest(),row["id"]))
        audit(db,row,"LOGIN","Session created")
    res=JSONResponse({"ok":True}); res.set_cookie("ti_session",token,httponly=True,samesite="strict",secure=os.getenv("TENDER_SECURE_COOKIE")=="1",max_age=28800)
    return res
@app.post("/api/logout")
def logout(request:Request):
    with connect() as db:
        db.execute("DELETE FROM sessions WHERE token=?",(hashlib.sha256(request.cookies.get("ti_session","").encode()).hexdigest(),))
    res=JSONResponse({"ok":True}); res.delete_cookie("ti_session"); return res
@app.get("/api/me")
def me(user=Depends(user_scope)): return user
@app.get("/api/tenders")
def tenders(user=Depends(user_scope)):
    with connect() as db:
        rows=db.execute("SELECT id,title,origin,source,created FROM docs WHERE tenant=? AND kind IN ('synthetic','tender') ORDER BY created DESC",(user["tenant"],)).fetchall()
        out=[]
        for row in rows:
            record=dict(row); a=analysis_data(db,user,row["id"])["analysis"]
            record.update({k:a[k] for k in ("verdict","score","passed","failed","unverified")}); out.append(record)
        return out
@app.get("/api/tenders/{ident}")
def tender_detail(ident:str,user=Depends(user_scope)):
    with connect() as db: return analysis_data(db,user,ident)

@app.post("/api/discover")
def discover(body:Source,user=Depends(user_scope)):
    try: rows=discovery.discover(body.url)
    except Exception as e: raise HTTPException(400,f"Discovery failed: {str(e)[:220]}")
    with connect() as db: audit(db,user,"DISCOVER",f"{len(rows)} direct PDF links from {body.url}")
    return rows

def ingest(user,title,data,source=None,parent=None,origin="upload"):
    try:
        with connect() as db:
            if parent: get_tender(db,user,parent)
            doc=save_doc(db,user["tenant"],title,data,"corrigendum" if parent else "tender",source,origin,parent)
            audit(db,user,"AMENDMENT" if parent else "INGEST",doc["title"])
            return {"id":doc["id"],"tender_id":parent or doc["id"],"pages":len(doc["pages"])}
    except (ValueError,RuntimeError) as e: raise HTTPException(400,str(e))
@app.post("/api/import")
def import_doc(body:Import,user=Depends(user_scope)):
    if body.parent:
        with connect() as db: get_tender(db,user,body.parent)
    try: data=discovery.download(body.url)
    except Exception as e: raise HTTPException(400,f"Download failed: {str(e)[:220]}")
    return ingest(user,body.title,data,body.url,body.parent,"scraped")
@app.post("/api/upload")
async def upload(file:UploadFile=File(...),title:str=Form(""),parent:str|None=Form(None),source:str|None=Form(None),user=Depends(user_scope)):
    if source:
        try: source=discovery.allowed_url(source)
        except ValueError as e: raise HTTPException(400,str(e))
    data=await file.read(documents.MAX_BYTES+1)
    return ingest(user,title.strip() or (file.filename or "Tender"),data,source,parent or None)
@app.post("/api/tenders/{ident}/demo-corrigendum")
def demo_corrigendum(ident:str,user=Depends(user_scope)):
    with connect() as db:
        tender=get_tender(db,user,ident)
        if not user["demo"] or tender["kind"]!="synthetic": raise HTTPException(400,"Only synthetic demo tenders accept this fixture.")
        d=save_doc(db,user["tenant"],"Synthetic corrigendum 01",make_pdf(["SYNTHETIC AMENDMENT - DEMO-CIVIL-001\nRevised requirements supersede the original values.\nMinimum average annual turnover: INR 7 crore\nBid submission deadline: 2099-12-31"]),"corrigendum",None,"synthetic",ident)
        audit(db,user,"DEMO_AMENDMENT",d["title"])
        return {"id":d["id"]}

@app.get("/api/company")
def company(user=Depends(user_scope)):
    with connect() as db:
        profile=json.loads(db.execute("SELECT profile FROM companies WHERE id=?",(user["tenant"],)).fetchone()[0])
        docs=[row_doc(r) for r in db.execute("SELECT id,title,hash,created,pages,origin FROM docs WHERE tenant=? AND kind='company' ORDER BY created DESC",(user["tenant"],))]
        return {"profile":profile,"documents":docs}
@app.put("/api/company")
def update_company(body:Profile,user=Depends(user_scope)):
    with connect() as db:
        old=json.loads(db.execute("SELECT profile FROM companies WHERE id=?",(user["tenant"],)).fetchone()[0])
        profile=body.model_dump()
        profile["evidence"]={k:v for k,v in old.get("evidence",{}).items() if profile.get(k)==v["value"]}
        db.execute("UPDATE companies SET profile=?,name=? WHERE id=?",(encode(profile),body.name,user["tenant"]))
        audit(db,user,"PROFILE_EDIT","Updated company profile; changed values require evidence.")
    return {"ok":True}
@app.post("/api/company/upload")
async def upload_company(file:UploadFile=File(...),user=Depends(user_scope)):
    data=await file.read(documents.MAX_BYTES+1)
    try:
        with connect() as db:
            d=save_doc(db,user["tenant"],file.filename or "Company evidence",data,"company",None,"upload",None)
            values=documents.profile_from_pages(d["pages"])
            p=json.loads(db.execute("SELECT profile FROM companies WHERE id=?",(user["tenant"],)).fetchone()[0])
            for k,v in values.items():
                p[k]=v["value"]; p.setdefault("evidence",{})[k]={**v,"document":d["title"],"document_id":d["id"]}
            db.execute("UPDATE companies SET profile=? WHERE id=?",(encode(p),user["tenant"]))
            audit(db,user,"COMPANY_EVIDENCE",d["title"])
            return {"extracted":values,"document":d}
    except (ValueError,RuntimeError) as e: raise HTTPException(400,str(e))
@app.get("/api/documents/{ident}/pdf")
def pdf(ident:str,user=Depends(user_scope)):
    with connect() as db:
        row=db.execute("SELECT pdf FROM docs WHERE tenant=? AND id=?",(user["tenant"],ident)).fetchone()
        if not row: raise HTTPException(404,"Document not found")
        return Response(row[0],media_type="application/pdf",headers={"Content-Disposition":"attachment; filename=document.pdf"})
@app.post("/api/tenders/{ident}/ask")
def ask(ident:str,body:Question,user=Depends(user_scope)):
    with connect() as db:
        record=analysis_data(db,user,ident)
        # Latest structured criteria are returned first for matching field questions.
        company_question=bool(re.search(r"our company|company profile|company evidence|our turnover|our experience|our emd",body.question,re.I))
        company_docs=[row_doc(r) for r in db.execute("SELECT id,title,kind,pages FROM docs WHERE tenant=? AND kind='company'",(user["tenant"],))] if company_question else []
        evidence=workflow.retrieve(body.question,company_docs if company_question else [record["tender"]]+record["amendments"])
        selected=[]
        terms={"turnover":r"turnover|revenue","emd":r"emd|earnest money","experience":r"experience|years","similar_works":r"similar work|completed work","deadline":r"deadline|closing|last date|submission date"}
        for c in record["analysis"]["checks"]:
            if not company_question and re.search(terms[c["field"]],body.question,re.I):
                selected.extend(c["evidence"])
        if selected: evidence=selected
        answer="Relevant current requirement excerpts are shown below. Check the original wording before relying on them." if selected else "Relevant document excerpts are shown below. They may include superseded clauses; consult the amendments and current analysis." if evidence else "No sufficiently relevant passage was retrieved. Please rephrase or consult the source document."
        audit(db,user,"RETRIEVAL",f"Tender {ident[:8]}")
    generated=generation.draft(body.question,evidence)
    if generated: return {"answer":generated,"evidence":evidence,"mode":"Optional local Ollama draft — independently verify every source citation"}
    return {"answer":answer,"evidence":evidence,"mode":"Extractive retrieval (TF-IDF); model unavailable or not configured"}

@app.post("/api/tenders/{ident}/review")
def review(ident:str,body:Review,user=Depends(user_scope)):
    if user["role"]!="reviewer": raise HTTPException(403,"Reviewer role required.")
    if body.decision not in ("ACCEPT","REJECT","NEEDS REVIEW"): raise HTTPException(400,"Invalid review decision.")
    with connect() as db:
        rec=analysis_data(db,user,ident)
        db.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?,?)",(uid(),user["tenant"],ident,body.decision,body.note.strip(),now(),rec["fingerprint"]))
        audit(db,user,"HUMAN_REVIEW",body.decision+" "+ident[:8])
    return {"ok":True}
@app.get("/api/audit")
def logs(user=Depends(user_scope)):
    with connect() as db: return [dict(r) for r in db.execute("SELECT actor,action,detail,created FROM audit WHERE tenant=? ORDER BY id DESC LIMIT 100",(user["tenant"],))]
@app.get("/api/dataset")
def dataset(user=Depends(user_scope)):
    with connect() as db:
        rows=[row_doc(r) for r in db.execute("SELECT id,title,kind,origin,source,hash,created,parent,pages FROM docs WHERE tenant=? AND kind!='company' ORDER BY rowid",(user["tenant"],))]
    return Response(encode({"description":"Tenant-scoped tender corpus; extracted candidates are not manually labelled ground truth.","documents":rows}),media_type="application/json",headers={"Content-Disposition":"attachment; filename=tender_corpus.json"})
@app.get("/api/tenders/{ident}/report")
def report(ident:str,user=Depends(user_scope)):
    with connect() as db:
        r=analysis_data(db,user,ident); audit(db,user,"REPORT",r["tender"]["title"])
    a=r["analysis"]; buf=io.BytesIO(); styles=getSampleStyleSheet(); story=[]
    def para(t,style="BodyText"):
        story.append(Paragraph(escape(str(t)),styles[style])); story.append(Spacer(1,6))
    para("Tender Intelligence | Bid Readiness Report","Title")
    para(r["tender"]["title"],"Heading1"); para("Company: "+r["profile"]["name"])
    para(f"Source: {r['tender']['source'] or r['tender']['origin']} | SHA-256: {r['tender']['hash']}")
    para(f"Recommendation: {a['verdict']} | Supported-check pass rate: {a['score'] if a['score'] is not None else 'N/A'}%")
    para(a["note"]); para("Eligibility checks","Heading2")
    for c in a["checks"]:
        para(f"{c['label']}: {c['status']} | Required: {c['required']} | Company: {c['actual']}")
        para(c["reason"])
        for e in c["evidence"]: para(f"{e['document']} • p. {e['page']}: {e['quote']}")
        ce=c["company_evidence"]
        if ce: para(f"Company evidence: {ce['document']} • p. {ce['page']}: {ce['quote']}")
    para("Risks and gaps","Heading2")
    for risk in a["risks"]: para(f"{risk['severity']} — {risk['title']}: {risk['detail']}")
    para("Corrigendum changes","Heading2")
    for change in a["changes"]:
        para(f"{change['label']}: {[e['value'] for e in change['old']]} → {[e['value'] for e in change['new']]}")
        for e in change["new"]: para(f"{e['document']} • p. {e['page']}: {e['quote']}")
    para("Human review","Heading2")
    for rv in r["reviews"]: para(f"{rv['decision']} ({'current' if rv['current'] else 'stale'}): {rv['note']} — {rv['created']}")
    if not r["reviews"]: para("No human review recorded.")
    SimpleDocTemplate(buf,pagesize=A4).build(story)
    return Response(buf.getvalue(),media_type="application/pdf",headers={"Content-Disposition":"attachment; filename=bid-readiness.pdf"})

init()
