import re, hashlib, shutil, os
from datetime import datetime
import fitz

MAX_BYTES=25*1024*1024
MONEY=r"(?:INR\s*|Rs\.?\s*|₹\s*)?([0-9][0-9,]*(?:\.\d+)?)\s*(crores?|cr\.?|lakhs?|lacs?|lakh|million|thousand)?"
FIELD_PATTERNS={
 "turnover":r"(?:minimum (?:average (?:annual )?|annual )?(?:financial )?turnover|average annual (?:financial )?turnover\s*(?:shall be|must be|of|of not less than|not less than|at least|minimum|:)*|annual turnover)",
 "emd":r"(?:earnest money deposit(?:\s*\(EMD\))?|EMD(?: amount)?)",
 "experience":r"(?:minimum (?:construction |relevant )?experience|experience(?: required)?)",
 "similar_works":r"(?:minimum (?:completed )?similar works|number of similar works)",
 "deadline":r"(?:bid submission deadline|submission deadline|last date for submission|bid closing date)"
}
LABELS={"turnover":"Average annual turnover","emd":"Earnest money deposit","experience":"Experience","similar_works":"Completed similar works","deadline":"Submission deadline"}
def pages_from_pdf(data):
    if len(data)>MAX_BYTES or not data.startswith(b"%PDF-"): raise ValueError("Upload a valid PDF of 25 MB or less.")
    out=[]
    with fitz.open(stream=data,filetype="pdf") as doc:
        if doc.needs_pass: raise ValueError("Password-protected PDF is not supported.")
        if len(doc)>600: raise ValueError("Maximum 600 pages per document.")
        for i,page in enumerate(doc,1):
            text=page.get_text(sort=True).strip(); method="PDF text"
            if len(text)<35:
                if shutil.which("tesseract") or os.getenv("TESSDATA_PREFIX"):
                    try:
                        text=page.get_text(textpage=page.get_textpage_ocr(dpi=150,full=True,language="eng")).strip(); method="OCR"
                    except Exception: method="Needs OCR review"
                else: method="Needs OCR review"
            out.append({"page":i,"text":text,"method":method})
    if not out: raise ValueError("Empty PDF.")
    return out

def money(raw,unit):
    value=float(raw.replace(",","")); u=(unit or "").lower().rstrip(".")
    if u.startswith(("cr","crore")): value*=10000000
    elif u.startswith(("lac","lak")): value*=100000
    elif u=="million": value*=1000000
    elif u=="thousand": value*=1000
    return int(round(value))

def clauses(pages,docname):
    results=[]; unresolved=[]; seen=set()
    for p in pages:
        # preserve individual source lines; join adjacent lines when a field wraps
        lines=[s.strip() for s in p["text"].splitlines() if s.strip()]
        for i,line in enumerate(lines):
            for key,field in FIELD_PATTERNS.items():
                m=re.search(field,line,re.I)
                if not m: continue
                tail=line[m.end():].strip()
                # require explicit label and amount/value; avoid percentages and alternative criteria.
                val=None
                if key in ("turnover","emd"):
                    if re.search(r"%|percent|exempt|waiv|or equivalent|whichever|not exceed",tail,re.I):
                        unresolved.append({"field":key,"label":LABELS[key],"value":None,"document":docname,"page":p["page"],"quote":line[:500],"method":p["method"]})
                        continue
                    pattern=r"^\s*(?:[:=\-]|shall be|must be|of|not less than|at least|minimum|is|payable|required|amount\s*[:=]?)*\s*"+MONEY+r"(?=\s|[.;,)]|$)"
                    v=re.match(pattern,tail,re.I)
                    if v:
                        # Avoid interpreting bare unrelated numbers as rupees.
                        if v[2] or re.search(r"INR|Rs\.?|₹",v[0],re.I): val=money(v[1],v[2])
                elif key=="experience":
                    v=re.match(r"^\s*(?:[:=\-]|of|shall be|must be|at least|minimum|not less than)*\s*(\d+)\s*years?\b",tail,re.I)
                    if v and not re.search(r"or|and",tail,re.I): val=int(v[1])
                elif key=="similar_works":
                    v=re.match(r"^\s*[:=\-]?\s*(\d+)\b",tail); val=int(v[1]) if v else None
                else:
                    v=re.search(r"\b(20\d{2}-\d{2}-\d{2})\b",tail)
                    if v:
                        try: val=datetime.strptime(v[1],"%Y-%m-%d").date().isoformat()
                        except ValueError: pass
                item={"field":key,"label":LABELS[key],"value":val,"document":docname,"page":p["page"],"quote":line[:500],"method":p["method"]}
                ident=(key,val,p["page"],line)
                if ident in seen: continue
                seen.add(ident)
                (results if val is not None else unresolved).append(item)
    # Additional qualitative legal/technical clauses are surfaced for human review, never silently certified.
    for p in pages:
        for line in p["text"].splitlines():
            if re.search(r"\b(blacklist(?:ed|ing)?|debar(?:red|ment)?|liquidated damages|joint venture|technical specification|similar works shall mean|mandatory certificate|solvency|net worth)\b",line,re.I):
                unresolved.append({"field":"qualitative","label":"Qualitative condition","value":None,"page":p["page"],"document":docname,"quote":line.strip()[:500],"method":p["method"]})
    return results,unresolved[:80]

def profile_from_pages(pages):
    values={}; conflicts=set()
    def add(key,item):
        if key in values and values[key]["value"]!=item["value"]: conflicts.add(key)
        values[key]=item
    for p in pages:
        for line in p["text"].splitlines():
            match=re.match(r"\s*(?:average annual turnover|turnover|EMD capacity|available EMD funds)\s*:\s*"+MONEY,line,re.I)
            if match and (match[2] or re.search(r"INR|Rs\.?|₹",line,re.I)):
                key="emd" if "emd" in line.lower() else "turnover"
                add(key,{"value":money(match[1],match[2]),"page":p["page"],"quote":line})
            for key,pattern in [("experience",r"experience\s*:\s*(\d+)\s*years"),("similar_works",r"completed similar works\s*:\s*(\d+)")]:
                m=re.match(pattern,line,re.I)
                if m: add(key,{"value":int(m[1]),"page":p["page"],"quote":line})
    return {k:v for k,v in values.items() if k not in conflicts}

def sha(data): return hashlib.sha256(data).hexdigest()
