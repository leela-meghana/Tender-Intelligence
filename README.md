# Tender Intelligence & Bid Decision Support System
VNR VJIET major project — implementation-review prototype

This is a fresh local implementation based on the project PPTs. The RFP reference's Sales Agent inspired the public-document discovery workflow, but its hard-coded HTML selector is unsuitable for arbitrary government portals. This version fetches public HTML, discovers actual direct PDF anchors, resolves relative links, validates government HTTPS hosts, respects robots.txt, downloads a selected file, hashes it and records its official source URL and extracted pages. It does not bypass authentication, CAPTCHAs, sessions, robots restrictions or licensing terms.

## 1. Run on Windows (recommended)

1. Extract the ZIP completely. Open the `TenderIntelligence` folder.
2. Install Python 3.11 or 3.12 if unavailable, with “Add Python to PATH” enabled.
3. Open Command Prompt in the project folder (type `cmd` into the File Explorer address bar).
4. Run:
   ```bat
   py -3 -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   .venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
   ```
   Alternatively, double-click `run.bat`. The first installation needs internet access.
5. Open http://127.0.0.1:8000 in your browser. Keep the terminal open. Ctrl+C stops the local server.

If `py` is unavailable, use `python` in its place and verify `python --version`.
For macOS/Linux use `python3 -m venv .venv`, then `.venv/bin/python -m pip install -r requirements.txt` and `.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000`.

## 2. Demonstration accounts

All share the synthetic password `Demo@1234`. They are independent tenants, not a dropdown that can bypass isolation.

| Username | Profile | Initial verdict | Supported-check pass rate |
|---|---|---|---|
| demoa | Apex Civil Works | GO | 100% |
| demob | Bridgeway Contractors | NO-GO | 20% |
| democ | Cedar Infrastructure | NEEDS REVIEW | 80% |

Each tenant receives its own synthetic tender and company-profile PDF on first startup. The dates and company values are invented and explicitly marked as synthetic. These fixtures are not a scraped dataset and these percentages are not accuracy.

## 3. Demonstrate tomorrow

- Sign in as `demoa`.
- Overview → open the sample tender. Show all five checks, their required values, actual company values and exact page evidence.
- Documents → inspect page text, SHA-256 and download the original PDF.
- Evidence Q&A → ask “What is the minimum turnover?” (original answer: INR 4 crore, page 1).
- Human review → record ACCEPT and a review note.
- Corrigenda → Load synthetic corrigendum. Turnover becomes INR 7 crore. Company A's INR 6.5 crore is insufficient, so recommendation changes to NO-GO. View the before/after and new citation. The earlier human review is marked stale.
- Risk & gaps → demonstrate high-severity failed turnover.
- Download report → open the generated PDF with recommendations, checks, evidence and review notes.
- Sign out and sign in as `demob` then `democ` to show NO-GO and NEEDS REVIEW. Tenant access is enforced on the server; automated tests check that another tenant cannot obtain the tender, private company PDF, report or Q&A.
- Audit & review log → show recorded activity and review.
- Tender discovery → attempt a public source in Section 4. If blocked, use manual PDF upload.

To repeat the original seed demo, stop the server and move the existing `data` folder to a backup location. Restart to create a new local database. Do not delete a database that contains real work.

## 4. Collect real tender documents (dataset)

The app does not contain a downloaded real corpus yet. Public network access in the build environment was blocked, so the live scraping path was tested with a controlled HTML/PDF fixture instead of misrepresenting a synthetic dataset as scraped.

In Tender discovery, paste an official public listing page OR a direct PDF URL and click Discover PDF links. Select Import PDF. The backend stores the PDF, original URL, SHA-256, page text, import timestamp and origin. It accepts direct links on public HTTPS Indian government .gov.in and .nic.in hosts only. Same-host or cross-host redirects are deliberately refused; paste the final official URL. Do not exceed portal terms, restrictions, access permissions or usage policies. A source link is not proof that a tender is authentic, current or open.

Example links from public indexed search results (not verified live; may be archived, changed or restricted):

- CPPP: https://eprocure.gov.in/eprocure/app
- ICMR tender PDF: https://www.icmr.gov.in/icmrobject/uploads/Tender/1776399310_tendernotice_1-2.pdf
- JNARDDC civil works PDF: https://jnarddc.gov.in/Files/Tender/Tender_PEBSHED.pdf
- MCGM tender PDF: https://www.mcgm.gov.in/irj/go/km/docs/documents/Tenders/ETH/ETH_8000058316_201223.pdf

If the portal exposes PDFs only after selecting a row, submitting a form, accepting terms, authenticating, or completing CAPTCHA, use the official site manually and download documents you are permitted to access. Upload each PDF in the app, with the official source URL if available. Do not try to evade a portal's protections.

Dataset target in the PPT: collect 5–10 construction tenders and 2–3 matching corrigenda, and manually annotate 30–50 eligibility clauses. Only actual collection and annotations can fulfill this. Tender Library → Export corpus JSON exports the current tenant's public/synthetic tender PDF extractions and sources (not private company documents). Origin values distinguish scraped, upload and synthetic. JSON is not labelled training data. Verify each annotation against the original PDF and page.

`samples/` contains three clearly synthetic PDFs for practicing the manual upload route: tender, company evidence and corresponding corrigendum. Register a new workspace to test manual ingestion. Uploaded real/ordinary PDFs receive NEEDS REVIEW even if all supported checks pass, because extraction coverage is not certified.

## 5. Technical implementation

- HTML, CSS, JavaScript frontend; FastAPI REST backend and SQLite tenant-scoped database.
- Multi-agent Python controller (not LangGraph): document extraction, eligibility, amendment comparison, risk analysis, local TF-IDF page/chunk retrieval and bid recommendation.
- PyMuPDF text extraction, page references and optional Tesseract OCR on text-poor pages. If OCR fails/unavailable the page is marked for review. OCR on scans requires Tesseract + English tessdata configured on your machine. Full table-aware extraction is not implemented.
- Rule extraction supports explicit INR/lakh/crore monetary fields, experience years, count of similar works, and ISO-style submission dates. Ambiguous, conflicting and complex requirements require manual review. EMD capacity is not proof that a deposit was made.
- Version comparison: associate a corrigendum with its correct tender and upload in actual issue order. Supported explicit field values supersede prior values; unresolved clauses appear in risks. It does not automatically detect changes across portals or guarantee a complete legal merge.
- Q&A: local TF-IDF retrieval, prioritized current supported clauses and page citations. No external AI key is required. This is extractive retrieval by default; not a full generative RAG or BGE/Chroma vector DB.
- Optional generation using a separately installed/running local Ollama model (not included or live tested). After installation and pulling a model on your own device, set the actual installed model name before running:
  ```bat
  set TENDER_OLLAMA_MODEL=llama3.2
  .venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
  ```
  Draft generation is sent only to 127.0.0.1:11434 with source passages. If the model is unavailable or the output has invalid citation indexes, the app falls back to extractive retrieval. Citations are not proof of claim correctness; human verification remains necessary. LLM semantic eligibility is not implemented.
- ReportLab creates downloadable PDF reports. Supported-check pass rate is not calibrated confidence or accuracy.
- Passwords are salted PBKDF2 hashes; session tokens hashed at rest; server-scoped tenant IDs and reviewer authorization; same-origin request check; SHA-256 file hashes; audit entries and version-bound review notes.
- Local prototype only. Not production security: no database encryption at rest, HTTPS deployment, brute-force controls, hardened OCR sandbox, role-management UI, independent security audit, or real-data benchmark. Disable demo accounts on a fresh data directory with `TENDER_ENABLE_DEMO=0` before using real data. Never deploy publicly with the demo credentials or confidential documents without hardening.

## 6. File structure

```
TenderIntelligence/
  app.py                  FastAPI routes, sessions, persistence, reports
  agents/
    discovery.py          Reference-inspired public PDF scraping
    documents.py          PDF/OCR, extraction, page evidence
    workflow.py           Eligibility, amendment, risks, retrieval, decisions
    generation.py         Optional local answer draft
  static/                 Browser UI
  tests/test_system.py    Automated integration checks
  samples/                Synthetic practice documents only
  requirements.txt
  run.bat
  README.md
  TEST_RESULTS.txt
  data/                   Created on first run; private SQLite storage
```

## 7. Tests

From the project root:
```bat
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

All 10 tests passed in the build environment. They use a temporary database, synthetic documents, and a mocked network response for the scraper. They do not prove real-world accuracy or accessibility of any portal. The JavaScript syntax check passed; a full browser interaction check was not possible because no usable Chromium binary was installed in this environment. Verify the UI locally before the review.
