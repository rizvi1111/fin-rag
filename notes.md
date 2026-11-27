# fin-rag — Study Notes

---

# Chapter 1 — Project setup: uv, Git, GitHub

## Key ideas
- **Reproducibility first.** Anyone (or CI) who clones the repo should get the exact same
  environment with one command: `uv sync`.
- **uv** manages Python versions, virtual environments and dependencies in one fast tool.
  Alternatives: pip+venv (no lockfile), Poetry (slower, no Python management), conda (heavy).
- **src layout** (src/fin_rag/): tests run against the *installed* package, which catches import bugs early.
- **Files uv creates:**
  - `pyproject.toml`: the project's single config file: name, dependencies, scripts, tool settings.
    You edit it (deps via `uv add` / `uv remove`).
  - `uv.lock`: exact resolved versions + hashes of every package. Written by uv, never hand-edited, committed.
  - `.python-version`: pins the Python used for development here (3.12).
  - `.venv/`: the actual installed environment. Machine-specific, disposable, never committed.
- **pyproject.toml vs uv.lock** = intent vs exact state (like a table's DDL vs a snapshot of
  installed state; like package.json vs package-lock.json).
- **One name, three forms:** `fin-rag` (project name, hyphen) → `fin_rag` (Python package, underscore,
  since identifiers can't contain hyphens) → `fin-rag` (command run with `uv run fin-rag`).
- **.gitignore before the first commit.** Secrets, data, models and vector DBs must never enter
  history, because removing them later is painful.
- **.gitattributes** (`* text=auto eol=lf`) puts line-ending rules in the repo itself, so Windows
  dev and Linux CI/Docker behave the same.
- **Commit email is public.** Use GitHub's noreply address (Settings → Emails → Keep private).

## What went wrong along the way (iteration story)
1. `uv run fin-rag` → "program not found". The folder was empty: `uv init` had never run there.
   (`uv run python --version` still worked, because uv finds Python even without a project.)
   Fix: `uv init --package --name fin-rag --python 3.12` in the current folder.
2. **Hardlink warning.** uv's cache was on C:, the project on D:, and hardlinks can't cross drives,
   so packages were copied instead (slow, double disk use; matters later for PyTorch ~1 GB).
   - Env var `UV_CACHE_DIR` didn't take effect (terminal sessions only read env vars at start).
   - Fix that worked: uv's own config file `%APPDATA%\uv\uv.toml` with `cache-dir = "D:\\uv-cache"`.
     uv reads it on every run, so no restart is needed.
3. **LF → CRLF warnings on `git add`.** Git for Windows rewrites line endings. Fixed with
   `.gitattributes` + `git add --renormalize .`
4. **Switched GitHub account** (rizvi1111). Put the username in the remote URL so Git Credential
   Manager picks the right login: `https://rizvi1111@github.com/rizvi1111/fin-rag.git`
5. **"Repository not found" on push.** The repo didn't exist on GitHub yet. Git never creates it for you.
6. **Old personal email leaked in pyproject.toml.** The edit had never been saved, and the file
   was already pushed publicly. Fix: rewrite history with an orphan branch + force push
   (safe only because it's a solo repo; never force-push shared branches).

## Questions I asked
**Q: What is fin-rag?**
A: Just the project name I chose ("financial RAG"). Not a tool or library. Could be anything.

**Q: What is pyproject.toml?**
A: The project's single config file (PEP 621 standard): what the project is, its dependencies,
its commands, and later tool settings ([tool.ruff], [tool.pytest]). Replaces setup.py,
requirements.txt etc. TOML = `[sections]` with `key = value`.

**Q: I don't see python-version in uv.lock?**
A: It's a separate file (`.python-version`). The lock records `requires-python` (the supported
*range*) because the resolution must be valid for every version in that range, not just my laptop's.
Also: `source = { editable = "." }` = my own package installed in editable mode, so code edits
apply immediately with no reinstall.

**Q: (check) Why commit uv.lock but not .venv?**
A: .venv is machine-specific (Windows binaries, absolute paths), large and disposable. The lock is
the recipe that rebuilds an identical .venv anywhere with `uv sync`. Commit the recipe, not the meal.

**Q: (check) .python-version vs requires-python?**
A: .python-version = what I *develop on* (a pin). requires-python = what the package *supports*
(a constraint used by the resolver and installers). Not a boolean. The pin must sit inside the range.

**Q: (check) Why create the GitHub repo empty?**
A: If GitHub adds a README it makes its own first commit → two unrelated histories → push rejected.

**Q: (check) Why run git status before committing if .gitignore exists?**
A: .gitignore only blocks patterns you anticipated; status is the last look before something
enters history forever. Also .gitignore doesn't affect already-tracked files.

## Gotchas
- PowerShell 5.1: no `&&`; `echo ... > file` writes **UTF-16** (git can't read it) → use an editor.
- `git add --renormalize` needs the dot: `git add --renormalize .`
- Text meant for a file (e.g. `cache-dir = "..."`) isn't a terminal command. Blocks are labelled **Terminal** or **File**.
- OS build 26100 = Windows 11, not 10 (check with `winver`; update the constraints doc).

## Commands I used
uv init --package --name fin-rag --python 3.12
uv run fin-rag
uv sync / uv add <pkg> / uv cache dir
git config --global user.email "<id>+<user>@users.noreply.github.com"
git add . ; git status ; git commit -m "..." ; git push -u origin main
git checkout --orphan clean-main   (history rewrite)

## Interview version
"I set the project up for reproducibility from commit one: uv with a committed lockfile so any
machine or CI runner rebuilds the exact environment, a src layout so tests hit the installed
package, and a .gitignore/.gitattributes baseline that keeps secrets, data and vector indexes out
of history and normalises line endings across Windows and Linux."

---

# Chapter 2 — Downloading the 10-K from SEC EDGAR

## Key ideas
- A **10-K** is a company's annual report filed with the SEC. EDGAR is the SEC's filing system.
- The script **automates the browser clicks**: search company → list filings → pick newest 10-K
  → open main document → save it.
- **CIK** = the SEC's permanent company ID. Names and tickers aren't unique
  ("Apple" also matches Apple Hospitality REIT), but CIKs are. Apple Inc. = 320193.
- **Two versions of the same data:** the EDGAR website (for humans) and
  `data.sec.gov/submissions/CIK##########.json` (for code). A web address designed for code = an **API**.
- **A filing is an envelope:** the main 10-K document + exhibits (EX-21 = subsidiaries list,
  EX-31/32 = CEO/CFO sign-offs). `primaryDocument` always points to the main 10-K.
- **HTML, not PDF:** EDGAR's official format is HTML (inline XBRL); tables stay as real tables.
- **SEC fair access:** every request needs a User-Agent header (name + email); max 10 requests/sec.
- **Licensing:** SEC filings are public US government records, fine to use. Still kept out of git
  (size; data ≠ code).
- This filing (FY ending 2026-09-26, filed 2026-11-03) is **after any local LLM's training
  cutoff**, so correct answers must come from retrieval, not model memory. Good demo point.

## How the script works (the story)
1. **Imports** = taking tools out of the toolbox. All built-in except `httpx` (needs `uv add`).
2. **Settings** = URL templates with blanks: `CIK{cik:010d}` → `CIK0000320193` (pad to 10 digits).
3. **find_latest_10k()**: the filings list is stored **by column** (parallel arrays: form[],
   accessionNumber[], primaryDocument[]...). Position `i` lines them up. Walk `form` with
   `enumerate`, stop at the first "10-K", read row `i` from the other columns.
   Hidden assumption: EDGAR sorts newest-first.
4. **main(), checks:** argparse reads `--ticker` / `--cik` (mandatory, CIK must be a number);
   fail fast if SEC_USER_AGENT is missing.
5. **main(), fetching:** `httpx.Client` (headers, 30s timeout, follow redirects) → GET the filings
   list → `raise_for_status()` (stop on 403/404) → `.json()` → find the 10-K → print company name
   as a sanity check.
6. **main(), saving:** build filename from report date → skip if already downloaded (idempotent)
   → fill in the archive URL (CIK unpadded, accession without dashes) → sleep 0.2s → download →
   save bytes untouched → write the metadata JSON.
7. **Start button:** `if __name__ == "__main__": sys.exit(main())`, which returns 0/1 to PowerShell.

## Three files in the story
| What | Source | Saved? |
|---|---|---|
| Filings list (JSON) | Downloaded from SUBMISSIONS_URL | No: used to find the 10-K, then dropped (4 values copied into metadata) |
| The 10-K (.htm) | Downloaded from ARCHIVE_URL | Yes → data/raw/AAPL/ |
| Metadata (.json) | **Written by our script** | Yes: provenance (source URL, accession, dates, download time) |

## What went wrong along the way
- `ModuleNotFoundError: httpx` → `uv add httpx` had never run (`dependencies = []`).
  `uv run` only installs what pyproject.toml lists.
- Opened a link with spaces around the slashes → `%20` in the URL → "Access Denied".
- Opened the wrong document: CIK 1418121 = Apple Hospitality REIT, and `ex21_1.htm` = an exhibit.

## Questions I asked
**Q: Is the 10-K available as a file on the web?**
A: Yes, it's a web page on sec.gov (EDGAR search → Apple Inc. → filter 10-K → main document).
The script automates exactly those clicks. The metadata's `source_url` opens the same page.

**Q: Is this the 10-K? .../data/1418121/000095017025025638/aple-ex21_1.htm**
A: No. Read it with the template {cik}/{accession}/{document}: 1418121 = Apple Hospitality REIT;
ex21_1 = Exhibit 21.1 (subsidiaries list); "25" in the accession = filed 2025.

**Q: So the JSON is the metadata downloaded and doc is the other one?**
A: Nearly. Two JSONs: the filings list (downloaded, not saved) and the metadata file (written by
our script, not downloaded). The doc is the 10-K itself.

**Q: SUBMISSIONS_URL is the thing thrown away?**
A: The URL is the address; the *data* fetched from it is used then discarded.

**Q: Apple's list of filings is available as a JSON file?**
A: Yes, at a fixed address for every company (an API). Same info as the EDGAR website, in a
format code can read.

**Q: Why do I need $env:SEC_USER_AGENT?**
A: The SEC requires every automated request to identify who's asking (name + email); without it you
get 403. It's an env var, not hard-coded, because (1) my email stays out of the public repo and
(2) config ≠ code: each person/environment sets its own value. `$env:` lasts only for the current
terminal session → moves to a .env file in Phase 3.

**Q: (check) If EDGAR listed filings oldest-first, which 10-K would we get?**
A: The oldest. The function returns the first match. Spotting hidden assumptions is part of code review.

**Q: (check) What goes wrong without metadata, or re-downloading every run?**
A: Without provenance, citations can't point back to the exact filing. Re-downloading wastes
time, risks SEC rate limits, and breaks reproducibility (if "latest" changes, evals silently run
on different data).

## Gotchas
- Always check the CIK, not the name.
- Click the document whose Type is `10-K`, not EX-21/EX-31.
- No spaces in URLs.
- Set `$env:SEC_USER_AGENT` in every new terminal (until .env in Phase 3).

## Commands I used
uv add httpx
$env:SEC_USER_AGENT = "Taha Rizvi <email>"
uv run python scripts/download_10k.py --ticker AAPL --cik 320193
Get-Content data\raw\AAPL\AAPL_10-K_2026-09-26.json

## Interview version
"Ingestion is a script, not a manual download: it hits the official EDGAR submissions API,
respects SEC fair-access rules, is idempotent, and writes a provenance sidecar (source URL,
accession number, dates) for every document. That metadata is what later makes citations
traceable back to an exact filing."

# Chapter 3 — Parsing: HTML → clean text with page numbers

## Key ideas
- Parsing = separating the words from the HTML formatting (tags). Everything downstream
  (chunking, embedding, retrieval) only ever sees what the parser outputs: garbage in, garbage out.
- A 10-K HTML file is ~85% markup: 1.65M chars of HTML → ~234K chars of text.
- HTML tags come in two kinds:
  - block tags (<p>, <div>, <tr>) = real line breaks
  - inline tags (<span>) = styling inside a line; must NOT break the line
- Tables in 10-Ks are often invisible (no borders); still real <table>/<tr>/<td> in the HTML.
  Even the cover page uses tables just for layout.
- HTML has no pages, but 10-Ks contain print markers: <hr style="page-break-after:always"/>.
  Apple FY2026: 64 markers → 65 pages.
- Parse once, save, reuse (JSONL = one JSON record per line). Re-parse only with --force.

## How the parser evolved (iteration story)
**v1 — Strip all tags** (get_text with separator="\n")
- Saw: only ~15% of the file is text.
- Saw: output started with junk: fasb.org/us-gaap/2026#LongTermDebtCurrent, aapl:...Member
- Why: inline XBRL has a hidden (display:none) block of machine-readable tags. Browsers hide it;
  BeautifulSoup extracts all text, visible or not.
- Risk: junk chunks would match "long-term debt" queries but contain no answer.

**v2 — Remove hidden elements first** (find display:none → decompose())
- Saw: 77 hidden blocks removed, ~14K junk chars gone; text starts at the real cover page.
- New problem: lines broken apart: "FORM / 10-K", "(408 / ) / 996-1010"
- Why: separator="\n" adds a newline between EVERY tag, including inline <span>s.

**v3 — Newlines only after block tags; " | " between table cells**
- Saw: clean lines; table rows on one line:
  Total net sales | $ | 478,834 | ... | 416,161 | ... | 391,035
- Weakness: years sit in the header row, not the data row. If chunking separates them, the LLM
  gets numbers without years → may answer wrong even when retrieval is right.
- Also: the same figure appears on several pages (MD&A, segments, income statement), so near-duplicate chunks are likely.

**v4 — Split into pages + read printed page numbers from the footer**
- Checked first: counted page-break markers (64), all the same tag.
- Saw: our page 29 = printed page 27 → offset of 2 (cover + table of contents unnumbered).
  Citations would have been wrong.
- Fix: read the number from the footer ("Apple Inc. | 2026 Form 10-K | 27"), store both
  page (position) and printed_page (for citations), and remove the footer line (boilerplate noise).
- Result: pages w/o footer = [1, 2] exactly; ~2K chars of repeated footer removed.

## Questions I asked
**Q: When I open the file in the browser I don't see any tables?**
A: They're invisible (no borders), so they look like aligned text. Ctrl+F "Total net sales", then
right-click → Inspect: the number sits in a <td> inside a <tr> inside a <table>.
(I had also opened the wrong file: Apple Hospitality REIT's Exhibit 21.1, a subsidiaries list.)

**Q: `hidden` stores the elements, so are they actually deleted from `text`?**
A: `hidden` holds pointers to elements INSIDE the soup, not copies. decompose() deletes them
from the soup itself. text is a snapshot taken when get_text() runs, so ORDER matters:
delete first, then extract. Proof: "fasb.org/us-gaap" in text → False.

## Gotchas
- XMLParsedAsHTMLWarning: harmless; inline XBRL starts with an XML declaration. Silence it with warnings.filterwarnings.
- Searching "Total net sales" also matches sentences, not just table rows (8 pages vs 5 rows).
- Page sizes vary 10× (719 → 7,118 chars), so pages are a bad retrieval unit → chunking next.
- FOOTER_RE is tuned to Apple's format; check it on other companies (Phase 3).
- - Page 55 (719 chars) = net sales by country table: short page, high value. Size ≠ value.
- Footnote markers like "China (1)" can split a table row: label on one line, numbers on the next.
- A number's meaning = row label + column header (year) + unit ("in millions"), and these live in
  different places. Chunking must keep them together → core challenge of financial RAG.

## Commands I used
uv add beautifulsoup4 lxml
uv run python scripts/parse_10k.py --ticker AAPL [--force]
(Select-String -Path <file> -Pattern "page-break-(before|after)\s*:\s*always" -AllMatches).Matches.Count
Get-Content data\parsed\AAPL\*.jsonl | ConvertFrom-Json | Where-Object page -eq 29 | Select-Object page, printed_page

## Interview version
"I didn't trust the parser blindly; I inspected output at every step. The first pass leaked
hidden XBRL metadata, so I stripped display:none elements. Inline spans were fragmenting lines,
so I switched to block-aware line breaks and kept table rows intact. When splitting into pages
I checked citations against the printed document, found a 2-page offset, and fixed it by
reading page numbers from the footer instead of hard-coding an offset. I logged the remaining
weakness, table headers separated from data rows, to measure once I had evals."
---

# Chapter 4 — Chunking: pages → retrievable pieces

## Key ideas
- Pages are a bad retrieval unit: sizes varied 10× (686 → 7,118 chars). Big pages = blurry
  embeddings that match nothing well and flood the LLM's context; small pages may be too thin.
- Chunking = cutting text into similar-sized pieces so each is about roughly one thing.
- Overlap = each chunk repeats the end of the previous one, so a boundary doesn't fully orphan a fact.
- Tokens: models read tokens (word pieces), not characters. Rule of thumb ≈ 4 chars/token for
  English prose; numbers/tables split into MORE tokens. bge-small (embedding model) max = 512 tokens;
  anything beyond is SILENTLY cut off → never embedded → never retrievable.
  1,000 chars ≈ 250 (prose) to 400 (tables) tokens → safely under 512 (verified in Chapter 5).
- Stable chunk IDs (AAPL_10-K_2026-09-26_p055_c00): re-indexing updates instead of duplicating,
  and golden-set answers can point at a chunk.
- Each step reads the previous folder and never modifies it: raw → parsed → chunks
  (like raw → staging → curated in a warehouse).

## How data is stored at each step
```
data\
├── raw\AAPL\       AAPL_10-K_2026-09-26.htm (+ .json metadata)   ← step 2
├── parsed\AAPL\    AAPL_10-K_2026-09-26.jsonl  (65 rows, one per PAGE)   ← step 3
├── chunks\AAPL\    AAPL_10-K_2026-09-26.jsonl  (318 rows, one per CHUNK) ← step 4
└── qdrant\         vector index (318 points)   ← step 5
```

## Design decision: Option A vs B
- A: chunk the whole document → chunks can span pages → citation ambiguity + mixed topics.
- B (chosen): chunk each page separately → every chunk has exactly one printed_page; page 55's
  country table stays one chunk. Cost: content continuing across a page break gets split.

## How the chunker evolved (iteration story)
**v1 — Exact 1,000-char cuts, 150 overlap**
- Result: 296 chunks, min/avg/max 159 / 907 / 1000. Page 55 = 1 chunk ✅
- Saw: page 29 chunk 0 ended "...a different mi" (cut mid-word "mix").
  Overlap saved the fact (chunk 1 had the full sentence), but blind cuts could split a number
  like 416,161 → "416," | "161".

**v2 — Cut at the nearest line break (else space) before the limit; start at a line start**
- Result: 318 chunks, min/avg/max 47 / 832 / 999. Trade-off: slightly uneven sizes for intact
  words, rows and sentences.
- Saw: chunk 0 now runs "Gross Margin..." → "...higher costs." ✅
- Chunk 1 still starts mid-sentence ("increased during 2026...") because the overlap zone sits
  inside one long paragraph with no line break → falls back to a space. Acceptable: words intact.

**Investigated small chunks (< 200 chars)** instead of assuming they were junk:
- "Item 4. Mine Safety Disclosures / Not applicable." (47 chars) = a complete section. Keep.
- A small table WITH its header row = an excellent chunk.
- One orphaned table tail (income tax rows, no years/label: p046_c03) = the same table-header problem → Phase 3.
- Decision: keep all; size ≠ value.

## Questions I asked
**Q: Will a chunk go to the next page?**
A: Depends on the design → Option A (yes) vs Option B (no). Chose B for exact citations.

**Q: How is the parsed doc stored right now?**
A: One JSONL file per filing, one line per page (65 rows). Columns: doc_id, ticker, company_name,
form, report_date, source_url, page, printed_page, n_chars, text.

**Q: How is a chunk stored? Show one full record.**
A: Same format: data/chunks/AAPL/...jsonl, one line per chunk (318 rows). A record has:
- content: `text` → what gets embedded and what the LLM reads
- metadata: chunk_id, doc_id, ticker, company_name, report_date, source_url, page,
  printed_page, chunk_index, n_chars → citations, filtering, debugging
Metadata is copied down from earlier steps (source_url from step 2, printed_page from step 3,
chunk_id/chunk_index from step 4). Provenance flows all the way to the chunk.

**Q: 1,000 chars = 250 tokens and the bge-small limit — I don't get it.**
A: Tokenizers split text into tokens; models have token limits. bge-small takes ≤512 tokens and
silently drops the rest. 1,000 chars ≈ 250–400 tokens, so it always fits.

**Q: The embedding model can handle chunks of size 512?**
A: 512 TOKENS (~2,000 chars of prose, fewer for tables), not 512 characters.

**Q: Chunk 0 starts with "ed"?**
A: No. `.Substring(Length - 120)` shows the LAST 120 chars, and that window started mid-word.
`.Substring(0, 120)` shows the real start: "Gross Margin...".

## Gotchas
- Assigning a PowerShell variable ($c = ...) prints nothing. Run $c.Count etc. to see inside.
- `.Substring(Length - N)` = last N chars (window can start mid-word); `.Substring(0, N)` = first N.
- PowerShell 5.1 shows UTF-8 text wrong (Company's → Companyâ€™s). The data is fine;
  use `Get-Content -Encoding UTF8`.
- Always ask: is the problem in the data, or in how I'm viewing it? ("ed" window, %20 URL, â€™)

## Commands I used
uv run python scripts/chunk_pages.py --ticker AAPL [--chunk-size 1000] [--overlap 150] [--force]
Get-Content data\chunks\AAPL\*.jsonl -Encoding UTF8 | ConvertFrom-Json | Where-Object n_chars -lt 200 | Format-List
Get-Content data\chunks\AAPL\*.jsonl -Encoding UTF8 | ConvertFrom-Json | Where-Object chunk_id -eq "AAPL_10-K_2026-09-26_p055_c00" | Format-List

## Interview version
"I chunked per page so every chunk maps to exactly one printed page, which keeps citations exact.
The first version cut at fixed character counts and I caught it splitting words mid-sentence,
which in financial tables could split a number, so I moved cuts to line and word boundaries and
accepted slightly uneven sizes. I sized chunks against the embedding model's 512-token limit,
since overflow is silently truncated, and I investigated the small leftover chunks instead of
filtering them blindly. Most were complete sections or self-contained tables."

---


# Chapter 5 — Embeddings, vector index, first search

## Key ideas
- Embedding = text → list of numbers (384 for bge-small) = coordinates for MEANING.
  Similar meaning → close vectors, even with different words ("net sales" ≈ "revenue").
- Cosine similarity compares two vectors: closer to 1 = more similar.
  Scores are RELATIVE: bge squeezes scores into ~0.3–1.0 (even "pasta" scored 0.35).
  Use the RANKING, not a fixed threshold.
- Model: BAAI/bge-small-en-v1.5 (384 dims, 512-token limit, ~130 MB, MIT licence, uncased).
- Tokens: "478,834" → 47 | ##8 | , | 83 | ##4 (## = continues previous piece). Numbers and "|"
  are expensive. Prose ~4.7 chars/token; dense tables ~2.3 chars/token.
- Vector DB (Qdrant local mode = a folder: data/qdrant, gitignored):
  collection = table; point = row (id + vector + payload); payload = metadata + text;
  upsert = insert-or-update (like SQL MERGE).
- Only the TEXT is embedded. Metadata + text go in the payload: the vector is how we FIND a chunk,
  the payload is what we GET BACK (text for the LLM, printed_page/source_url for citations,
  ticker/date for filtering).
- Query side: embed the question with the SAME model (different models = different "maps").
  bge uses a query-only prefix: "Represent this sentence for searching relevant passages: "
  → asymmetric retrieval (queries ≠ passages).

## How step 5 evolved (iteration story)
**5a — Demo on 4 sentences** (embedding_demo.py): 384 numbers each; same meaning/different words
  = 0.830, same domain = 0.537, unrelated = 0.351 → scores are relative.
**5b — Measured real tokens** (check_tokens.py) instead of trusting "4 chars/token":
  avg 176, max 411 tokens (dense table, 2.3 chars/token), 0 chunks over 512 → ~20% headroom.
  Also found: "Greater / China" header split inside a table cell (another table parsing flaw).
**5c — Built the index** (build_index.py): 318 points in ~40s (~8 chunks/s on i5 CPU).
  Re-run → still 318 (idempotent: uuid5(chunk_id) gives the same ID every run).
  Saw: re-run re-embeds everything (40s) even with no changes → TODO: skip unchanged chunks (text hash).
  Fixed FutureWarning: get_sentence_embedding_dimension → get_embedding_dimension.
**5d — First searches** (search.py):
  - "revenue 2026" → income statement in top 2 ✅ ("revenue" matched "net sales");
    #3 = product launch list = semantic drift.
  - "sell in China" → segment table (Greater China $82,378M) #2 ✅, but p.55 country table NOT
    in top 5 (no "Apple" in chunk, split "China (1)" row); scores bunched 0.685–0.661.
  - "mine safety" → #1 = table of contents (keyword magnet), #2 = exact answer ✅.
    Display showed "p.None" (TOC has no printed page) → citation fallback needed in step 6.

## Questions I asked
**Q: When chunks are embedded, what happens to the metadata?**
A: Not embedded. Stored unchanged as the payload in the same Qdrant point as the vector.

**Q: Is this common for all vector databases?**
A: Vector DBs (Qdrant, Chroma, Weaviate, Pinecone, pgvector) store vector + data together.
Vector LIBRARIES (FAISS, hnswlib, Annoy) store only vectors + numeric IDs; you look up the text
yourself. At very large scale, teams often keep only IDs/small metadata in the vector DB and the
full text in a separate store (S3/Postgres).

**Q: How did 946 chars become 411 tokens if the rule is 4 chars/token?**
A: The rule is an average for prose. Tables are numbers + separators: each "|", "$", "," is a token
and numbers split into pieces → ~2.3 chars/token. Size chunks for the WORST case, not the average.

**Q: Explain "the upsert is idempotent".**
A: Upsert = update if the ID exists, insert if not. Idempotent = running once or many times gives
the same result. uuid5 always maps a chunk_id to the same UUID → run 2 updates the same 318 points
(no 636). A random uuid4 would have duplicated every chunk.

## Gotchas
- HF_TOKEN warning: harmless (model is cached; token only raises download limits).
- Qdrant local mode allows ONE process at a time ("already accessed by another instance").
- Table of contents = keyword magnet; printed_page is None for cover/TOC.

## Commands I used
uv add sentence-transformers qdrant-client
uv run python scripts/embedding_demo.py
uv run python scripts/check_tokens.py
uv run python scripts/build_index.py --ticker AAPL [--recreate]
uv run python scripts/search.py "your question" [--k 5]

## Interview version — "How did you choose your chunk size?"
"Constraint first: bge-small takes at most 512 tokens and silently truncates the rest. Then I
measured with the real tokenizer instead of the 4-chars-per-token rule: prose was ~4.7, but
financial tables only ~2.3, so I sized for the worst case. At 1,000 characters the densest table
chunk was 411 tokens, ~20% headroom. It also balances relevance: big chunks blur topics, tiny
chunks lose context like table headers. And it's a starting point I tuned with evals."
(Follow-up "why not chunk by tokens?" → valid and more precise; I chose characters for simplicity
and verified token counts. With a smaller-limit model I'd switch.)

## Interview version — retrieval
"My first searches already showed three distinct failure modes: semantic drift, where a product
launch list matched a revenue question; a keyword magnet, where the table of contents ranked first
for section questions; and missing context, where a country sales table never mentioned the
company name. Rather than patching them ad hoc, I built a golden set to measure recall first,
so each fix like reranking or contextual headers had to beat a baseline."


---

# Chapter 6 — Retrieve + generate: the first cited answer

## Key ideas
- RAG = Retrieve (top-k chunks) → Augment (put them in the prompt as numbered sources) →
  Generate (LLM answers ONLY from them, citing [1], [2]...).
- Ollama runs open-source LLMs locally as a background server at http://localhost:11434.
  ask.py "connects" to it with a plain HTTP POST (httpx), the same pattern as the SEC API.
  `ollama run` is just a chat window on top of the same server.
- Model: llama3.2:3b (~2 GB, 4-bit quantized; Llama 3.2 Community License).
  Alternatives: Phi-4-mini (MIT), Qwen2.5-3B (the 3B size is research/non-commercial licence).
- Chat messages have roles: system (rules) + user (sources + question).
- temperature 0 = most likely word every time → repeatable answers (needed for facts + evals).
- num_ctx = context window (prompt + answer tokens). Older Ollama default 2,048; our prompts were
  ~1,100–1,800 tokens. Overflow is SILENTLY dropped from the start → set num_ctx 4096 explicitly.
- On CPU, reading the prompt dominates latency (1,783 tokens → 85s; the answer took ~5s).
  More chunks (k) = more chance of the answer but slower answers → a trade-off to measure.

## Why RAG: the model alone
- Asked about FY2026: "I don't have information... knowledge cutoff December 2023."
- Asked about FY2023 (inside training): over-refused ("I can't help with that"), then deflected
  ("check Apple's website"). Small models are inconsistent; wording matters.
- Same model + retrieved pages → correct cited answers. The model reads and writes;
  RAG brings it the facts.

## First results (iteration story)
| Question | Answer | Correct | Citation faithful |
|---|---|---|---|
| Revenue 2026 | $478,834M [1] p.26 | ✅ | ✅ verified: chunk has "Total net sales \| $ \| 478,834" |
| Greater China 2026 | $82,378M [1] p.25 | ✅ | ❌ [1] = narrative chunk WITHOUT the number |
| Mine safety | Not applicable [2] p.21 | ✅ | ✅ (LLM ignored the TOC keyword magnet at #1) |
| Microsoft (trap) | "I could not find this..." | ✅ | n/a |
- Verified citations by searching which chunks contain "82,378": p027_c03, p054_c02, p055_c00,
  NOT p027_c04. Small models cite the most topic-relevant source, not the one holding the fact.
- [1] and [3] were on the same printed page, so the page was right BY LUCK.
- Rephrasing in the document's words ("net sales in Greater China in 2026") pulled p.55 into the
  top 5 → query wording affects retrieval.
- Microsoft trap: retrieval ALWAYS returns k results (Apple chunks at 0.685, same as real hits),
  so a score threshold can't detect "no answer". The LLM's refusal rule is the safety net.

## Questions I asked
**Q: Have we connected Ollama to our solution?**
A: Not until ask.py. Before, we chatted with the model directly and searched separately.
ask.py's generate() sends an HTTP POST to localhost:11434/api/chat; Ollama's background server
(tray icon) loads the model and returns JSON. No plugin or configuration needed.

**Q: Did we use reciprocal reranking?**
A: No, pure dense vector search, top-5 by cosine. Two different Phase 3 techniques:
- Reciprocal Rank Fusion (RRF): merges BM25 (keyword) + dense rankings using only ranks:
  score = Σ 1/(60 + rank). Chunks ranking well in both rise. Would likely help p.55 ("China").
- Reranking: a cross-encoder reads question + chunk TOGETHER and re-scores the top ~20.
  Slower but more accurate; would help with keyword magnets and semantic drift.
- Typical pipeline: BM25 + dense → RRF → top 20 → cross-encoder → top 5 → LLM.
Baseline first (Phase 2), then add one at a time and measure.

**Q: (check) Why can't we just ignore chunks scoring below 0.7?**
A: Scores are relative and model-specific; the Microsoft trap's irrelevant chunks scored 0.685,
the same range as real hits. A fixed threshold would drop good chunks or keep bad ones.

**Q: (check) Why is a correct answer with a wrong citation still a problem?**
A: The user checks the cited source, doesn't find the number, and stops trusting the system.
In finance, an unverifiable number is nearly as bad as a wrong one.

## Gotchas
- Ollama must be running (tray icon, or `ollama serve`). Check: `Invoke-RestMethod http://localhost:11434`
  → "Ollama is running". ask.py/smoke_test.py print a friendly error if not.
- The first call is slower (model load).
- Answer correctness ≠ citation faithfulness. Measure both.

## Commands I used
ollama pull llama3.2:3b ; ollama list ; ollama run llama3.2:3b ; ollama ps
uv run python scripts/ask.py "your question" [--k 5] [--llm llama3.2:3b]

## Interview version
"The end-to-end pipeline runs fully locally: bge-small retrieval from Qdrant, then a 3B Llama
model via Ollama, answering only from numbered sources with citations. I tested it with a trap
question about a company not in the index: retrieval still returned five chunks with normal-
looking scores, so a similarity threshold couldn't catch it, but the prompt's refusal rule did.
I also verified citations rather than trusting them, and found a case where the answer was correct
but cited the wrong chunk. That's why my evals score answer correctness and citation faithfulness
separately."

---

# Chapter 7 — Smoke test: 10 questions, auto-checked

## Key ideas
- Smoke test = a quick, wide "does it basically work?" check. NOT proof of accuracy.
  Its 10 questions are the seed of Phase 2's golden set.
- Two kinds of work:
  1. Building the answer key (ground truth): MANUAL, done ONCE per question, reused forever.
  2. Grading each run: mostly AUTOMATIC (script), manual only for narrative/rounded answers.
- Question mix matters: table, narrative, fact, calculation, rephrased, trap. Each type fails differently.
- evals/smoke_questions.json is committed (test data = project asset); run outputs go to data/runs/ (gitignored).

## How I built the answer key (the manual part)
For each question:
1. Search a TERM in the parsed pages to find candidate pages:
   Get-Content data\parsed\AAPL\*.jsonl -Encoding UTF8 | ConvertFrom-Json | Where-Object { $_.text -match "Net income" } | Select-Object page, printed_page
2. Read the actual row/sentence (columns go newest → oldest: 2026 | 2025 | 2024):
   $p.text -split "`n" | Select-String "Net income"   → Net income | $ | 132,175 | $ | 112,010 | $ | 93,736
3. Search the exact NUMBER to find EVERY page holding the answer → expected_pages:
   ... Where-Object { $_.text -match "132,175" } ...
Fields: question, type, expected (words, for my eyes), expected_numbers (for auto checks; listed
explicitly so years like "2024" don't cause false matches), expected_pages.

Lessons while building it:
- "employees" matched 15 lines on 10 pages; only one had the answer (the same problem retrieval faces).
- Mac growth "13%" in the table is rounded; precisely 12.5% → calculation answers need a human eye.
- Some answers appear on 5 pages (net income), others on 1 (employees) → retrieval difficulty varies.
- p054_c03 has R&D (34,550) = the 2025 figure but NO year in the chunk → year-less table risk.
- Ambiguous questions can't be graded ("how much did it change in 2026" → vs which year?).

## How smoke_test.py works
- Loads questions; loads bge-small + opens Qdrant ONCE; reuses build_user_message/generate/page_label
  from ask.py (one source of truth).
- Per question: retrieve → augment → generate → auto checks → print report.
- Auto checks: retrieval hit@5 (any retrieved printed_page in expected_pages); expected numbers in
  the answer; every cited [n] chunk contains an expected number (faithfulness); refusal phrase
  (traps must refuse, real questions must not).
- Saves the run (settings + all results) to data/runs/smoke_<date>.json = simplest experiment tracking.

## Results (run smoke_20261127_1449)
- Retrieval hit@5 8/8 · traps refused 2/2 · real questions refused 0/8 · numbers in answer 6/6 ·
  citations containing a number 4/6 · avg 63.5s/question. Manual: q06 ✅, q08 ✅ → 10/10 answers correct.
- q02: same citation error as step 6 (repeatable thanks to temperature 0).
- q05: computed $14,395M correctly, but cited [1] (a p.27 chunk) with NONE of the numbers.
- q07: the single-page answer (p.5) retrieved at #1.
- q09: "top line for FY26" (words not in the filing) still worked.
- q10: didn't extrapolate a 2027 forecast from the revenue chunks it saw.

## The key finding: page-level hit is too generous
q05 showed "Hit ✓" because a chunk FROM page 27 was retrieved, but not the chunk containing the
numbers. A page has several chunks. → Phase 2: score retrieval at CHUNK level
("was a chunk containing the expected number retrieved?").

## Questions I asked
**Q: Is this me learning about evals?**
A: Yes, the informal version. Phase 2 = golden set (20–30 Qs), eval script with retrieval metrics
(hit rate, recall@k, MRR) + answer checks (correctness, faithfulness, refusals, latency), experiment
tracking, baseline scores to beat.

**Q: Will we check everything manually?**
A: No. Building the answer key is manual and done once. Grading runs is automatic except narrative and
rounded calculation answers. Later: an LLM judge (stronger model) for narrative answers, and test-set
generation tools to draft questions, always human-checked.

**Q: (check) Why can a page-level check be fooled?**
A: A page is split into several chunks, so retrieving ANY chunk from the right page passes the check,
even if it's not the chunk that contains the answer. (Librarian hands you the right page, folded so
you only see the wrong paragraph.)

**Q: (check) Why isn't 10/10 evidence that the system is accurate?**
A: 10 questions written by someone who knows the document, avoiding the known weak spots, and graded
with a generous page-level check is too small and too easy a sample. It proves the pipeline WORKS,
not how ACCURATE it is. (Driving test on an empty car park.)

## Gotchas
- Validate JSON before running: uv run python -m json.tool evals\smoke_questions.json
- JSON: double quotes, no trailing comma, numbers unquoted.
- "cannot reach Ollama" → start Ollama first.
- ~10–12 min per smoke run on CPU.

## Commands I used
uv run python -m json.tool evals\smoke_questions.json
uv run python scripts/smoke_test.py [--k 5] [--llm llama3.2:3b]

## Interview version
"Before trusting any metric, I built a small answer key by hand and an automated smoke test with
retrieval, number, citation and refusal checks. It scored 10/10 on answers and refused both traps,
but I treated that as 'the pipeline works', not 'it's accurate': ten questions I wrote myself are too
small and too easy. The run also exposed that my page-level retrieval metric was too generous; one
'hit' was the right page but the wrong chunk. So my real eval scores retrieval at chunk level."

---

# Phase 1 wrap-up — Walking skeleton ✅

## What exists now
EDGAR download (provenance) → HTML parser (hidden XBRL removal, block-aware text, printed pages) →
page-bounded chunking (≤1,000 chars, overlap, natural breaks) → bge-small embeddings in Qdrant
(local, idempotent) → semantic search → llama3.2:3b via Ollama with numbered, cited sources →
automated smoke test. Fully local, CPU-only, no paid APIs.

## Scripts
download_10k.py → parse_10k.py → chunk_pages.py → build_index.py → search.py / ask.py → smoke_test.py
(plus embedding_demo.py and check_tokens.py for learning/verification)

## Known weaknesses (the Phase 3 backlog)
- Tables: header rows (years) separate from data rows; footnote markers split rows ("China (1)",
  "Services (1)"); multi-line header cells ("Greater / China"); year-less chunks (p054_c03).
- Chunks lack company/year context (p.55 never says "Apple") → contextual headers.
- Keyword magnet (table of contents) and semantic drift (product list) → reranking / hybrid search.
- Citation faithfulness errors (q02, q05) → stricter prompt, reranking, verification.
- Re-embedding unchanged chunks; footer regex tuned to Apple; scripts not yet in src/fin_rag/.

## Interview version (Phase 1 overall)
"I built a fully local RAG pipeline over Apple's FY2026 10-K: EDGAR ingestion with provenance, an
HTML parser that handles inline XBRL and recovers printed page numbers, page-bounded chunking sized
against the embedding model's token limit, bge-small embeddings in Qdrant, and a 3B Llama model via
Ollama that answers only from numbered sources. A smoke test with automatic checks got all 10 answers
right, refused both trap questions, and exposed two citation-faithfulness errors. It also showed my
page-level retrieval metric was too generous, which is why my Phase 2 evals score retrieval at chunk level."

- Hit@k = for each question, did AT LEAST ONE correct result appear in the top k? (yes=1 / no=0).
  Averaged over questions = hit rate. "@5" = top 5 = the number of chunks we send the LLM.
  Siblings: Recall@k (share of all correct results found), MRR (how high the first correct one ranked:
  #1 = 1.0, #2 = 0.5, #5 = 0.2). Ours is page-level for now → chunk-level in Phase 2.


  ---

# Chapter 8 — Golden set v1: an answer key you can trust

## Key ideas
- Golden set = the fixed answer key every change is measured against. It must be unambiguous,
  verified against the document, and versioned (v1 tied to one exact filing).
- Two separate jobs, two separate fields:
  - Answer check (expected_numbers): did the ANSWER contain the right numbers? (incl. computed ones)
  - Evidence check (evidence_numbers / evidence_phrases): did RETRIEVAL bring back the chunks
    needed to answer? (only text that exists in the document)
- expected_chunks are DERIVED by a script, never picked by hand: chunk IDs change whenever chunking
  changes, and hand-picking misses chunks (the smoke key missed pages 25, 39, 52, 53 for revenue).
- Evidence coverage > chunk recall: chunk overlap copies the same evidence into two chunks
  (g007: p007_c01 + c02), so "share of expected chunks retrieved" punishes finding one of two
  identical chunks. Coverage asks: of the evidence items, how many are in the top k?
- Partial evidence is real: g005 with only 45,765 retrieved = 1 of 2 items = 50%, not a ✓.
- weak_spot tags → Step 9 can report scores per weakness, so each Phase 3 fix is checked
  against the weakness it targets.

## How the golden set evolved (iteration story)
**v1 schema: just add expected_chunks to the smoke format**
- Problem: q05's 14,395 is calculated, not in the document → a number search finds nothing.
  q08's inputs (33,708 / 37,929) weren't listed at all; q06 is text, with no numbers.
- Fix: split expected_numbers (answer) from evidence_numbers / evidence_phrases (retrieval).

**Derive script: plain substring search would be wrong**
- "82,378" would match inside "182,378"; "27,929" (iPad) matches inside "37,929" (Mac).
- Fix: regex with boundaries: (?<![\d,.])NUMBER(?![.,]?\d). Phrases: case-insensitive,
  any whitespace (incl. line breaks) = one space.
- Script also warns when an evidence item matches zero chunks → catches answer-key typos.

**Verifying derived pages instead of trusting them**
- New page p.39 for Mac: the line was "37,929 | 33,708 | 29,984" with no label → printed the line
  before: "Mac" on its own line, same chunk. Valid evidence, but it's a split row with no footnote
  marker → the split-row problem is wider than footnotes.

**Writing new questions found new weak spots**
- yearless_table: p054_c03 (R&D) and p046_c03 (tax) carry numbers but no years.
- split_header: segment table header "Greater" / "China" on two lines.
- ambiguous_label: p034_c00 has three "Services |" rows (net sales 123,301, cost of sales 29,358;
  gross margin 93,943 on p.27). Only the parent line ("Net sales:") tells them apart.
- conflicting_figures: buybacks = $85.8B (MD&A, Note 11), 86,485 (equity), 86,390 (cash flow).
  A vague question has three right answers → made the question precise, other figures in notes.

**The table of contents fools the answer key too**
- "Unresolved Staff Comments" matched the TOC chunk AND the real section → the toc_magnet test
  would have been meaningless. Fix: evidence phrase includes the answer
  ("Unresolved Staff Comments None") → 1 chunk, p.20.
- Same idea for g018: "highly targeted phishing campaigns" matched p.10 and p.12 → longer phrase
  pins the passage the question is about.

**Cross-page discovery**
- Searched for pages starting with a lowercase letter → only ONE (p.10). Built g018 from it
  (sentence breaks p.9 → p.10, needs both halves). Dropped g019 rather than invent a weak question.

**Traps verified, not assumed**
- "2021" appears only in legal text, debt notes, tax years and the stock-performance graph → no
  2021 revenue (g025). "units" matches only Restricted Stock Units → no unit sales (g026).

## Questions I asked
**Q: What do you want from me?**
A: Concrete actions only: save the file, validate it, answer the checks, reply "done". (Lesson for
me: each step should end with a clear to-do list.)

**Q: Is building a golden set step by step how it's done in production?**
A: Partly. Production sets (hundreds of questions) come from real user queries/failures in logs,
LLM-drafted Q&A reviewed by humans (e.g. RAGAS test-set generator), and expert annotation in
high-stakes domains, kept in labelling/eval tools (Label Studio, Argilla, LangSmith, Braintrust)
and versioned. The human VERIFICATION is what stays. LLM generators make every mistake found
here (TOC evidence, conflicting figures, ambiguous labels, vague questions) and copy chunk wording,
which makes retrieval look better than it is. Hand-building v1 = learning what to review for.

**Q: (check) Why derive expected_chunks instead of picking them by hand?**
A: Chunk IDs change when chunking changes (Phase 3); re-run one script and the key is correct again.
Hand-picking also misses chunks.

**Q: (check) g005 retrieves 45,765 but not 31,370: hit or miss?**
A: Both, depending on the question asked. Any-relevant-chunk = hit; can-the-model-answer = miss.
So store evidence per item and score coverage (50%).

**Q: (check) How does the model know "Services | 123,301" is net sales?**
A: Only from the "Net sales:" parent line. If a chunk boundary separates them → three bare
"Services" rows → the model guesses. Fix (Phase 3): table-aware chunking that repeats the parent
label and year header.

## Gotchas
- Evidence must exist in the document; computed answers go only in expected_numbers.
- Curly apostrophes (’) in the filing: keep them out of evidence phrases (a straight ' won't match).
- Pasting two commands at once in PowerShell can merge them (">>" prompt) → outputs run together.
- -cmatch = case-sensitive match (-match ignores case).
- "> $null" hides output; safe because nothing is written to a file (no UTF-16 issue).
- Hand-edited fields (weak_spot, notes) survive re-runs; the script only rewrites derived fields.

## Commands I used
function Find-Chunk($pattern) { Get-Content data\chunks\AAPL\*.jsonl -Encoding UTF8 | ConvertFrom-Json | Where-Object { $_.text -match $pattern } | ForEach-Object { "--- $($_.chunk_id)  p.$($_.printed_page)"; $_.text -split "`n" | Select-String $pattern -Context 1,0 } }
Find-Chunk "Research and development"
uv run python -m json.tool evals\golden_v1.json > $null
uv run python scripts/derive_expected.py [--golden evals/golden_v1.json]
Get-Content data\parsed\AAPL\*.jsonl -Encoding UTF8 | ConvertFrom-Json | Where-Object { $_.text -cmatch "^\s*[a-z]" } | ...

## Interview version
"I built a 25-question golden set aimed at the weaknesses I'd already seen: year-less table chunks,
split rows, table-of-contents noise, cross-page sentences, conflicting figures, and near-miss traps.
I separated the answer check from the evidence check, because calculated answers don't exist in the
document, and I derive the expected chunks with a script using boundary-aware number matching, so
the key stays valid when chunking changes. Building it by hand surfaced problems an LLM generator
would have hidden, like the table of contents counting as evidence, or buybacks having three correct
figures depending on the statement. Next I'd scale it with LLM-drafted questions plus human review."

---

# Chapter 9 — Eval script + baseline: measuring before improving

## Key ideas
- An eval script turns the golden set into numbers you can compare across runs. Every Phase 3 change
  must beat the baseline on the same questions, settings recorded alongside.
- Two layers, scored separately:
  - Retrieval (did the right chunks reach the LLM?): hit, evidence coverage@k (MAIN), all@k, MRR
  - Answer (did the LLM use them correctly?): correct, correct+cited, citation support, refusals, hedging
- Evidence coverage@k = share of evidence items in the top k, using each item's BEST rank across chunks
  (so duplicated overlap chunks don't penalise; g005 with one of two numbers = 0.5).
- MRR = 1 / rank of the first relevant chunk (#1 = 1.0, #2 = 0.5, #10 = 0.1).
- Diagnostic depth: retrieve 20, report @5. Evidence at rank 6–20 = a RANKING problem (reranker);
  not in top 20 = a RECALL problem (chunking, contextual headers, hybrid search).
- Store raw outputs once, grade many times: --rescore re-grades saved answers with the current key.
  Generation is expensive (36 min); grading is cheap (seconds). Production eval tools work this way.
- Correct ≠ verifiable: 16/21 correct, but only 11/21 correct AND citing a source that contains the number.

## How the evaluator evolved (iteration story)
**v1: retrieval-only mode**
- Found first: ask.retrieve() reloaded the model and reopened Qdrant on every call, and smoke_test had
  its own copy of retrieval → split into load_retriever() + retrieve_with(), one code path for everything.
- Baseline: cov@5 0.88, MRR 0.72, cov@10 1.00 → nothing missing; the misses are ranking problems.
- Looked at WHAT outranked the right chunk instead of guessing:
  - g016: #1 human-capital chunk ("staff" ≈ employees), #2 table of contents, #3–8 SEC boilerplate;
    the real chunk (#10) is "Item 1B ... None." buried in a cybersecurity chunk → mixed-topic chunk
  - g020: income statement (dollars, not %) #1, launch list #2; exact phrase "Total gross margin
    percentage | 48.8" at #10 → number-heavy table chunks embed poorly → hybrid BM25 would match it
- Surprise: split_row / yearless_table / ambiguous_label = 1.00 retrieval. They don't stop FINDING the
  chunk; they may stop the model READING it correctly → only visible in full mode.

**v2: full mode (LLM + answer checks), tested on 4 questions first**
- Automatically caught the g005 citation error I'd found by hand in the smoke test → the check agrees with
  my manual finding = evidence it works.
- g016: model copied the TOC line ("Item 1B. Unresolved Staff Comments, page 20") — neither an answer
  nor a refusal. Exposed a gap: no automatic correctness for questions without expected_numbers.

**Full baseline run exposed bugs in the EVALUATOR, not just the pipeline**
- g021 nums=0 but correct: expected_numbers included 133,050, which the question never asks for → key error.
- g022 counted as "refused": it answered (wrongly), hedged, then ended with the refusal phrase.
- g020 cite=0 but sensible: it CALCULATED 48.8% from cited inputs; the check only accepts "48.8".
- Latency drifted 50s → 199s over the run (a short refusal took 199s) → CPU heat or competing processes;
  latency on this machine is noisy.

**v3: rescore + refusal classes + manual grades**
- --rescore re-grades the saved run (no LLM); manual_grades.json holds my ✅/❌ per run.
- correct = manual grade, else numbers_ok, refused real question = 0; correct_cited = correct AND all
  citations supported.
- Computed the expected scores BY HAND first (0.80 / 0.52 / only g024 wrong refusal); the script matched
  exactly → both are right. If they'd disagreed, one had a bug.
- Crash appending runs.csv: an old header with fewer columns → extra values under key None → made
  append_csv drop misaligned values, rebuilt the log clean.

## Baseline results (what failed and why)
| Cause | Questions | Fix to test in Phase 3 |
|---|---|---|
| Ranking | g016 (#10), g020 (#10), g018 half (#7) | reranking; hybrid BM25+RRF; section-aware chunks |
| Generation: wording | g023 (operating vs net income), g024 (refused "inventing" = R&D) | stronger model / prompt / query rewriting |
| Citation | g002, g005, g013 wrong chunk; g012 none; g020 derived | citation prompt, rerank, post-hoc verification |
| Units | g022 "296,699 shares" (thousands) | table-aware context (units in chunk) |
| TOC copying | g016 | section-aware chunking, drop/penalise TOC |

## Questions I asked
**Q: (check) g002's evidence at rank 8: Hit@5 = 0, MRR?**
A: 1/8 = 0.125 (MRR over depth 20), cov@10 = 1.0 → found but ranked low → reranking.

**Q: (check) cov@10 = 1.00, so why not set k=10?**
A: On CPU, prompt reading dominates (~60s at k=5 → ~2× at k=10); small models use the middle of long
contexts poorly ("Lost in the Middle"); 5 extra mostly-irrelevant chunks = more wrong-citation chances.
Bigger k improves the retrieval number while risking answers; better ranking improves both. Measurable later with --k 10.

**Q: (check) Why is correct-but-wrongly-cited still a failure?**
A: The user checks the source, doesn't find the number, stops trusting the system. In finance an
unverifiable number is nearly as bad as a wrong one → correct_cited is the number that matters.

## Gotchas
- Qdrant local mode = one process; close ask.py/search.py before running evals.
- Truncated console output hides failures: g022 looked like a refusal until I printed the full answer.
- Evaluators have bugs too: read failing cases before trusting a score.
- runs.csv columns change as metrics are added → append_csv merges headers; old misaligned rows dropped.
- --rescore is only valid while chunks are unchanged (chunk text looked up by ID).
- Create small files from Python, not `echo > file` (UTF-16 in PowerShell 5.1).

## Commands I used
uv run python scripts/evaluate.py [--k 5] [--depth 20] [--note "..."]                (retrieval, seconds)
uv run python scripts/evaluate.py --mode full [--ids g001 g005] [--note "..."]       (~86s/question)
uv run python scripts/evaluate.py --rescore data\runs\eval_full_<stamp>.json [--note "..."]
$r = Get-Content data\runs\<run>.json -Raw -Encoding UTF8 | ConvertFrom-Json
$r.results | Where-Object { $_.id -in "g016","g020" } | ForEach-Object { $_.retrieved | Select-Object -First 10 | Format-Table rank, chunk_id, printed_page, score }

## Interview version
"Before improving anything I built an eval harness that scores retrieval and generation separately.
Retrieval uses evidence coverage at chunk level, and I retrieve to depth 20 so I can tell ranking
problems from recall problems. The baseline: 88% of evidence reached the model and everything was in
the top 10, so the misses were ranking issues, each with a diagnosed cause: a table-of-contents
magnet, a mixed-topic chunk, a table that embeds poorly. On answers, 76% were correct but only 52% were
correct AND cited a source that actually contains the number, and that gap is what Phase 3 targets.
I also found bugs in my own evaluator, like an over-strict answer key and a hedged answer counted as a
refusal, so I store raw outputs and re-score them, and I validated the scorer against a hand calculation."
