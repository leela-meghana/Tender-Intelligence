"""Independent deterministic agents; all inputs come from an authorized tenant scope."""
from datetime import date
from collections import defaultdict
import re
from .documents import clauses, LABELS

def merge_versions(tender, amendments):
    base, unresolved=clauses(tender["pages"],tender["title"])
    grouped=defaultdict(list)
    for c in base: grouped[c["field"]].append(c)
    history=[]
    for amendment in amendments:
        rows,missing=clauses(amendment["pages"],amendment["title"])
        next_groups=defaultdict(list)
        for row in rows: next_groups[row["field"]].append(row)
        for key,new in next_groups.items():
            old=grouped.get(key,[])
            # Only explicit amended fields replace prior values. Multiple conflicting values stay unverified.
            history.append({"field":key,"label":LABELS[key],"old":old,"new":new,"version":amendment["title"]})
            grouped[key]=new
            unresolved=[u for u in unresolved if u["field"]!=key]
        unresolved.extend(missing)
    return grouped,unresolved,history

def verify_eligibility(grouped,profile,today=None):
    today=today or date.today()
    checks=[]
    for field,rows in grouped.items():
        values=list({r["value"] for r in rows})
        req=values[0] if len(values)==1 else None
        actual=today.isoformat() if field=="deadline" else profile.get(field)
        status="UNVERIFIED"; reason="Company evidence missing or conflicting tender clauses."
        if req is not None and actual is not None:
            # On the closing date the hour/timezone may matter; don't certify.
            if field=="deadline":
                if actual>req: status,reason="FAIL","Submission date has passed."
                elif actual==req: status,reason="UNVERIFIED","Closing date is today; verify the exact closing time."
                else: status,reason="PASS","Submission date is in the future; verify closing time and portal status."
            elif actual>=req: status,reason="PASS","Company value meets the extracted minimum."
            else: status,reason="FAIL","Company value is below the extracted minimum."
        checks.append({"field":field,"label":LABELS[field],"required":req,"actual":actual,"status":status,"reason":reason,"evidence":rows,"company_evidence":profile.get("evidence",{}).get(field)})
    return checks

def risk_agent(checks,unresolved,tender,amendments,profile):
    risks=[]
    for c in checks:
        if c["status"]!="PASS": risks.append({"severity":"HIGH" if c["status"]=="FAIL" else "MEDIUM","title":c["label"],"detail":c["reason"],"evidence":c["evidence"]})
    for u in unresolved:
        risks.append({"severity":"MEDIUM","title":u["label"],"detail":"Clause requires manual interpretation; no automatic pass claimed.","evidence":[u]})
    for d in [tender]+amendments:
        for p in d["pages"]:
            if "review" in p["method"].lower() or not p["text"].strip():
                risks.append({"severity":"HIGH","title":"Unreadable page","detail":f'{d["title"]}, page {p["page"]} requires review.',"evidence":[]})
    if not checks: risks.append({"severity":"HIGH","title":"No supported requirements extracted","detail":"Use original PDF and manual review.","evidence":[]})
    if tender["kind"]!="synthetic":
        risks.append({"severity":"MEDIUM","title":"Coverage is not certified","detail":"Real-world complex, percentage-based, table and legal conditions need independent reviewer validation.","evidence":[]})
    if any(c["field"]!="deadline" and not c["company_evidence"] for c in checks):
        risks.append({"severity":"MEDIUM","title":"Company evidence unverified","detail":"One or more profile values are self-reported rather than linked to a company document.","evidence":[]})
    return risks

def run(tender, amendments, profile, today=None):
    grouped,unresolved,changes=merge_versions(tender, amendments)
    checks=verify_eligibility(grouped,profile,today)
    risks=risk_agent(checks,unresolved,tender,amendments,profile)
    passed=sum(c["status"]=="PASS" for c in checks)
    failed=sum(c["status"]=="FAIL" for c in checks)
    verdict="NO-GO" if failed else "NEEDS REVIEW" if risks or not checks else "GO"
    return {"verdict":verdict,"checks":checks,"risks":risks,"changes":changes,"score":round(100*passed/len(checks)) if checks else None,"passed":passed,"failed":failed,"unverified":len(checks)-passed-failed,"note":"Score is supported-check pass rate, not calibrated confidence. Human decision required.","agents":["Document intelligence","Eligibility verification","Corrigendum comparison","Risk & gap analysis","Bid readiness"]}

def retrieve(question,documents):
    # Page-grounded local TF-IDF retrieval with a lexical fallback, no external transmission.
    chunks=[]
    for d in documents:
        for p in d["pages"]:
            text=p["text"].strip()
            for i in range(0,len(text),850):
                start=max(0,i-130)
                chunks.append({"document":d["title"],"page":p["page"],"quote":text[start:i+850],"kind":d["kind"]})
    if not chunks: return []
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity
        mat=TfidfVectorizer(stop_words="english",ngram_range=(1,2)).fit_transform([question]+[c["quote"] for c in chunks])
        scores=cosine_similarity(mat[:1],mat[1:]).ravel()
    except (ImportError,ValueError):
        words=set(re.findall(r"\w+",question.lower()))-{"what","is","the","a","of","and","for","how","much"}
        scores=[len(words & set(re.findall(r"\w+",c["quote"].lower())))/max(1,len(words)) for c in chunks]
    ranked=sorted(zip(scores,chunks),key=lambda p:float(p[0]),reverse=True)
    return [dict(c,relevance=round(float(s),3)) for s,c in ranked[:4] if s>0.035]
