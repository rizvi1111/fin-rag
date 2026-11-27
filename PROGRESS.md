# fin-rag — Progress Log

## Phase 1 · Step 1 — Minimal environment ✅ (2026-11-19)
**Done**
- uv 0.11.25, Python 3.12.13, project `fin-rag` at D:\Projects\RAGsolution (src layout, `uv init --package`)
- .gitignore (venv, .env, data/, models, vector DB files, caches), .gitattributes (LF normalisation)
- Git identity: GitHub noreply email (account rizvi1111); first commit pushed to github.com/rizvi1111/fin-rag (main)

**Decisions**
- uv over pip/poetry/conda: lockfile + Python version management in one fast tool
- src layout: tests run against the installed package, catches import bugs early
- `* text=auto eol=lf`: consistent line endings for Windows dev + Linux CI/Docker
- uv cache on D: (same drive as projects) so uv can hardlink packages into .venv

**Environment notes**
- PowerShell 5.1 (no `&&`; avoid `>` for writing files, since it writes UTF-16)
- uv cache on D: via %APPDATA%\uv\uv.toml (`cache-dir`), since the env var approach didn't stick
- OS build 26100 → likely Windows 11, confirm with `winver` and update constraints doc

## Phase 1 · Step 2 — Data (small) ✅ (2026-11-19)
**Done**
- scripts/download_10k.py: EDGAR submissions API → latest 10-K (inline XBRL HTML) + JSON provenance sidecar
- First doc: Apple 10-K, FY ending 2026-09-26, filed 2026-11-03 (1.7 MB) → data/raw/AAPL/ (gitignored)
- First dependency: httpx

**Decisions**
- HTML over PDF: official EDGAR format, tables preserved as <table> for better parsing later
- Script over manual download: reproducible, idempotent
- SEC_USER_AGENT via env var: keeps email out of repo; config not code (→ .env in Phase 3)
- Filing is post-LLM-cutoff → answers must come from retrieval, not model memory

## Phase 1 · Step 3 — Naive parsing ✅ (2026-11-21)
**Done**
- scripts/parse_10k.py: HTML → clean text, one JSONL record per printed page
  → data/parsed/AAPL/AAPL_10-K_2026-09-26.jsonl (65 pages, ~234K chars)
- Removes hidden XBRL block, block-aware line breaks, table cells joined with " | "
- printed_page read from footer (offset of 2 vs page index); footer line stripped

**Decisions**
- BeautifulSoup + lxml (forgiving, standard); Docling/Unstructured comparison deferred to Phase 3
- Store both page (position) and printed_page (citations)
- JSONL output, cached; --force to re-parse

**Open questions / TODO Phase 3**
- Table header rows (years) can separate from data rows
- No section detection (Item 1A / 7 / 8)
- Footer regex tuned to Apple

## Phase 1 · Step 4 — Naive chunking ✅ (2026-11-21)
**Done**
- scripts/chunk_pages.py: per-page chunks, ≤1,000 chars, ~150 overlap, cuts at line/word boundaries
- Output: data/chunks/AAPL/AAPL_10-K_2026-09-26.jsonl (318 chunks, avg 832 chars)
- Stable chunk IDs: <doc_id>_p<page>_c<index>

**Decisions**
- Option B (chunks never cross pages): exact citations; cost = cross-page content split
- Natural break points over exact cuts: intact words/rows over uniform size (v1 cut "mix" → "mi")
- Keep small chunks (investigated: mostly complete sections/tables)

**Open questions / TODO**
- Table header rows can be orphaned at chunk boundaries (p046_c03) → Phase 3



## Phase 1 · Step 5 — Embed + index ✅ (2026-11-22)
**Done**
- bge-small-en-v1.5 via sentence-transformers; Qdrant local mode (data/qdrant), collection fin_rag_chunks
- scripts/build_index.py: 318 points, ~40s on CPU (~8 chunks/s), idempotent (uuid5 IDs)
- scripts/check_tokens.py: max 411 tokens, 0 over 512
- scripts/search.py: semantic search with bge query instruction

**Decisions**
- Embed text only; metadata + text as payload (contextual headers → test in Phase 3)
- Qdrant local mode (no Docker); cosine distance; normalized embeddings

**Observations / TODO Phase 3**
- Failure modes seen: semantic drift (Q1 #3), keyword magnet TOC (Q3 #1), missing context (p.55 not in top 5)
- Skip re-embedding unchanged chunks (text hash)
- printed_page None for cover/TOC → citation fallback in step 6


## Phase 1 · Step 6 — Retrieve + generate ✅ (2026-11-22)
**Done**
- Ollama + llama3.2:3b (local, CPU); scripts/ask.py: retrieve top-5 → numbered sources → cited answer
- temperature 0, num_ctx 4096; page_label() fallback for unnumbered pages
- First run: 4/4 answers correct, 3/4 citations faithful; trap question correctly refused
- Speed: ~5–6 tokens/s generation; 48–85s per question (prompt reading dominates)

**Decisions**
- Call Ollama's HTTP API with httpx (no extra dependency)
- Strict system prompt: sources only, cite every fact, exact refusal phrase

**Open questions / TODO**
- Citation faithfulness errors (Q2) → automatic "cited chunk contains the number" check in Phase 2
- k vs latency trade-off → measure
- TOC keyword magnet still ranks #1 for section questions

## Phase 1 · Step 7 — Smoke test ✅ (2026-11-27)
**Done**
- evals/smoke_questions.json: 10 questions (table, narrative, fact, calculation, rephrased, 2 traps)
  with expected answers, expected_numbers, expected_pages
- scripts/smoke_test.py: runs all questions, auto-checks retrieval hit, numbers, citations, refusals;
  saves runs to data/runs/
- Run smoke_20261127_1449: hit@5 8/8, traps 2/2, wrong refusals 0/8, numbers 6/6,
  faithful citations 4/6, avg 63.5s; manual q06/q08 ✅ → 10/10 answers correct

**Key findings**
- Page-level hit is too generous (q05: right page, wrong chunk) → score retrieval at chunk level in Phase 2
- 10/10 = "pipeline works", not "accurate" (small, easy sample; known weak spots untested)
- Citation errors repeat (q02, q05): model cites the topic-relevant chunk, not the one with the number

# ✅ PHASE 1 COMPLETE — ask a question, get a cited answer

**Next: Phase 2 (baseline measurement)**
- Step 8: golden set v1 (20–30 Qs, deliberately include known weak spots; FinanceBench sample is CC BY-NC 4.0)
- Step 9: eval script v1 (chunk-level hit/recall@k/MRR, numbers, faithfulness, refusals, latency, run log)
- Step 10: record baseline scores

## Phase 2 · Step 8 — Golden set v1 ✅ (2026-11-27)
**Done**
- evals/golden_v1.json: 25 questions (9 table, 3 calculation, 3 narrative, 3 fact, 3 rephrased, 4 traps)
- Weak-spot tags: split_row 5, multi_number 3, yearless_table 2, toc_magnet 2, split_header 1,
  ambiguous_label 1, cross_page 1, conflicting_figures 1
- scripts/derive_expected.py: evidence fields → evidence_chunks / expected_chunks / expected_pages (0 warnings)

**Decisions**
- Separate answer check (expected_numbers) from evidence check (evidence_numbers / evidence_phrases):
  computed answers (14,395) aren't in the document
- expected_chunks are derived, never hand-picked: chunk IDs change when chunking changes (Phase 3)
- Number matching with digit-boundary regex (27,929 must not match inside 37,929)
- Evidence phrases include the answer where needed, so the table of contents doesn't count as evidence
- Main retrieval metric for Step 9 = evidence coverage (chunk overlap duplicates evidence → chunk recall is distorted)
- Dropped g019: the filing has only one sentence that breaks across pages

**Open questions / TODO**
- Split rows are wider than footnotes ("Mac" with no marker on p.39) → Phase 3 parser
- Grow to 100+ with LLM-drafted questions + human review (backlog)

## Phase 2 · Step 9 — Eval script ✅ (2026-11-27)
**Done**
- scripts/evaluate.py: retrieval mode (seconds), full mode (~86s/question), --rescore (re-grade a saved run, no LLM)
- Retrieval metrics: hit, evidence coverage@k (main), all@k, cov@10/@20, MRR. Answer metrics: correct,
  correct_cited, numbers_ok, cite_ok, trap_refused, wrong_refusal, hedged, seconds
- Results by type and by weak spot; full runs → data/runs/*.json; one line per run → evals/runs.csv
- evals/manual_grades.json for answers with no automatic check (narrative, no-number)
- ask.py refactor: load_retriever() + retrieve_with() → one retrieval code path for ask/eval

**Decisions**
- Evidence coverage as main retrieval metric (handles chunk overlap + partial evidence)
- Retrieve to depth 20, report @5: rank 6–20 → reranking; beyond 20 → chunking/hybrid
- Store raw outputs once, grade many times (--rescore): evaluator fixes don't need a 36-min re-run
- Answer status: refused (phrase only) / hedged (phrase + content) / answered
- expected_numbers = only numbers the question asks for (fixed g005, g021)

## Phase 2 · Step 10 — Baseline ✅ (2026-11-27)
Config: bge-small-en-v1.5, 1,000/150 page-bounded chunks, dense only, no rerank, llama3.2:3b, k=5
| Metric | Baseline |
|---|---|
| Retrieval cov@5 / all@5 / MRR | 0.88 / 0.86 / 0.72 |
| Retrieval cov@10 | 1.00 (all misses are ranking, not recall) |
| Answers correct (real questions) | 16/21 = 0.76 |
| Traps refused | 4/4 |
| Correct AND properly cited | 11/21 = 0.52 |
| Avg latency | 86s/question (CPU; drifts 50 → 199s, noisy) |

**Failures by cause**
- Ranking: g016 (TOC magnet + mixed-topic chunk, rank 10), g020 (table chunk, exact phrase, rank 10), g018 (2nd half rank 7)
- Generation: g023 answered operating income for "after all expenses"; g024 refused R&D for "inventing"
- Citation: g002, g005, g013 cite the narrative chunk; g012 uncited; g020 derived answer, no matching source
- Units: g022 "296,699 shares" (table in thousands) + hedged

# ✅ PHASE 2 COMPLETE — measured baseline to beat

**Next: Phase 3 (improve one layer at a time, re-run evals after each)**
- Biggest gap = citations (0.76 correct → 0.52 correct+cited)
- Candidate order: reranking (g016/g018/g020 + maybe citations) → hybrid BM25+RRF (g020) →
  section-aware chunking (g016) → table-aware chunking (year/label context) → citation prompt/verification