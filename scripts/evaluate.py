"""Step 9: evaluate the RAG pipeline against the golden set.

Modes
  retrieval (default): no LLM, seconds. Scores chunk-level retrieval.
  full: retrieval + generation with the local LLM (~1 min/question on CPU). Adds answer checks.
  --rescore RUN.json: re-grade a saved run with the CURRENT golden set, no LLM calls.
                      (Valid only while chunks are unchanged: chunk text is looked up by ID.)

Retrieval metrics (questions with evidence; traps excluded)
  hit, cov_k (MAIN), all_k, cov_10, cov_depth, mrr
Answer metrics (full mode)
  correct        manual grade if present, else numbers_ok; refused real question = 0; trap = refused
  correct_cited  correct AND every citation supported (real questions only)
  numbers_ok     all expected_numbers appear in the answer (None if the question has none)
  cite_ok        share of cited sources that contain at least one evidence item
  trap_refused   trap answered with ONLY the refusal phrase
  wrong_refusal  real question answered with ONLY the refusal phrase
  hedged         refusal phrase plus other content (an answer AND a refusal)
  seconds        end-to-end time per question

Usage:
    uv run python scripts/evaluate.py [--mode retrieval|full] [--k 5] [--depth 20]
                                      [--ids g001 g005] [--llm llama3.2:3b] [--note "..."]
    uv run python scripts/evaluate.py --rescore data/runs/eval_full_YYYYMMDD_HHMM.json
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import httpx

from ask import DEFAULT_LLM, EMBED_MODEL, build_user_message, generate, load_retriever, retrieve_with
from derive_expected import load_chunks, number_pattern, phrase_pattern

RUNS_DIR = Path("data/runs")
RUNS_CSV = Path("evals/runs.csv")
GRADES_PATH = Path("evals/manual_grades.json")
REFUSAL = "I could not find this in the provided filing"
RETRIEVAL_METRICS = ["hit", "cov_k", "all_k", "cov_10", "cov_depth", "mrr"]
ANSWER_METRICS = ["correct", "correct_cited", "numbers_ok", "cite_ok",
                  "trap_refused", "wrong_refusal", "hedged", "seconds"]
METRICS = RETRIEVAL_METRICS + ANSWER_METRICS


# ---------- retrieval scoring ----------

def score_retrieval(q: dict, retrieved_ids: list[str], k: int, depth: int) -> dict:
    """Score one question from the ranked list of retrieved chunk IDs (None for traps)."""
    if not q.get("evidence_chunks"):
        return {**{m: None for m in RETRIEVAL_METRICS}, "first_rank": None, "item_ranks": {}}

    rank_of = {cid: rank for rank, cid in enumerate(retrieved_ids, start=1)}

    # Best (lowest) rank for each evidence item, across all chunks that contain it
    item_ranks: dict[str, int | None] = {}
    for item, chunk_ids in q["evidence_chunks"].items():
        ranks = [rank_of[c] for c in chunk_ids if c in rank_of]
        item_ranks[item] = min(ranks) if ranks else None

    expected_ranks = [rank_of[c] for c in q["expected_chunks"] if c in rank_of]
    first_rank = min(expected_ranks) if expected_ranks else None

    def coverage(cut: int) -> float:
        found = sum(1 for r in item_ranks.values() if r is not None and r <= cut)
        return found / len(item_ranks)

    return {
        "first_rank": first_rank,
        "item_ranks": item_ranks,
        "hit": int(first_rank is not None and first_rank <= k),
        "cov_k": coverage(k),
        "all_k": int(all(r is not None and r <= k for r in item_ranks.values())),
        "cov_10": coverage(10),
        "cov_depth": coverage(depth),
        "mrr": 1 / first_rank if first_rank else 0.0,
    }


# ---------- answer scoring ----------

def classify(answer: str) -> str:
    """refused = only the refusal phrase; hedged = phrase + other content; answered = no phrase."""
    low = answer.lower()
    if REFUSAL.lower() not in low:
        return "answered"
    rest = low.replace(REFUSAL.lower(), "").strip(" .\n\t\"'")
    return "refused" if not rest else "hedged"


def cited_sources(answer: str) -> list[int]:
    """Source numbers cited in the answer: handles [1], [2][3] and [1, 2]."""
    nums: list[int] = []
    for group in re.findall(r"\[(\d+(?:\s*,\s*\d+)*)\]", answer):
        nums += [int(n) for n in group.split(",")]
    return sorted(set(nums))


def score_answer(q: dict, answer: str, top_texts: list[str]) -> dict:
    is_trap = q["type"] == "trap"
    status = classify(answer)
    result = {
        "answer": answer, "status": status, "cited": [], "uncited": False,
        "numbers_ok": None, "cite_ok": None,
        "trap_refused": int(status == "refused") if is_trap else None,
        "wrong_refusal": int(status == "refused") if not is_trap else None,
        "hedged": int(status == "hedged"),
    }
    if is_trap or status == "refused":
        return result

    if q.get("expected_numbers"):
        result["numbers_ok"] = int(all(number_pattern(n).search(answer) for n in q["expected_numbers"]))

    cited = cited_sources(answer)
    result["cited"] = cited
    patterns = [number_pattern(n) for n in q.get("evidence_numbers", [])]
    patterns += [phrase_pattern(p) for p in q.get("evidence_phrases", [])]

    if not cited:
        result["uncited"] = True
        result["cite_ok"] = 0.0 if patterns else None
    elif patterns:
        # A citation to a source that doesn't exist (e.g. [7] with k=5) counts as unsupported
        supported = sum(
            1 for c in cited
            if 1 <= c <= len(top_texts) and any(p.search(top_texts[c - 1]) for p in patterns)
        )
        result["cite_ok"] = supported / len(cited)
    return result


def add_correctness(row: dict, q: dict, manual: dict) -> None:
    """Combine manual grades and automatic checks into one 'correct' score."""
    if q["type"] == "trap":
        row.update(correct=int(row["status"] == "refused"), correct_cited=None, graded_by="auto")
        return
    if q["id"] in manual:
        correct, by = int(manual[q["id"]]), "manual"
    elif row["status"] == "refused":
        correct, by = 0, "auto"
    elif row["numbers_ok"] is not None:
        correct, by = row["numbers_ok"], "auto"
    else:
        correct, by = None, "needs_manual"
    row.update(correct=correct, graded_by=by,
               correct_cited=None if correct is None else int(correct == 1 and row["cite_ok"] == 1))


def load_manual(run_stem: str) -> dict:
    if not GRADES_PATH.exists():
        return {}
    return json.loads(GRADES_PATH.read_text(encoding="utf-8")).get(run_stem, {})


# ---------- reporting ----------

def mean(values: list) -> float | None:
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def summarise(rows: list[dict]) -> dict[str, dict]:
    """Average every metric overall, by question type and by weak spot (None = not applicable)."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups["overall"].append(r)
        groups[f"type:{r['type']}"].append(r)
        for w in r["weak_spot"]:
            groups[f"weak:{w}"].append(r)
    return {name: {"n": len(rs), **{m: mean([x.get(m) for x in rs]) for m in METRICS}}
            for name, rs in groups.items()}


def f(v, width: int = 7, places: int = 2) -> str:
    return f"{v:>{width}.{places}f}" if v is not None else f"{'-':>{width}}"


def fmt_ranks(item_ranks: dict[str, int | None]) -> str:
    parts = []
    for item, rank in item_ranks.items():
        label = item if len(item) <= 22 else item[:21] + "…"
        parts.append(f"'{label}'@{rank if rank is not None else '-'}")
    return "  ".join(parts)


def print_row(row: dict, full: bool, k: int) -> None:
    line = f"{row['id']} [{row['type']:<11}] hit={f(row['hit'], 1, 0)} cov@{k}={f(row['cov_k'], 4)}"
    if full:
        line += (f" | {row['status']:<8} correct={f(row['correct'], 1, 0)} nums={f(row['numbers_ok'], 1, 0)}"
                 f" cite={f(row['cite_ok'], 4)} cited={row['cited']} {row['seconds']:.0f}s")
    else:
        line += f" mrr={f(row['mrr'], 4)}  {fmt_ranks(row['item_ranks'])}"
    print(line)
    if full:
        print("    " + row["answer"].replace("\n", " ")[:200])


def print_summary(rows: list[dict], full: bool, k: int, depth: int) -> dict:
    summary = summarise(rows)
    order = ["overall"] + sorted(g for g in summary if g.startswith("type:")) \
                        + sorted(g for g in summary if g.startswith("weak:"))
    if full:
        cols = ["hit", "cov_k", "mrr", "correct", "correct_cited", "numbers_ok", "cite_ok",
                "trap_refused", "wrong_refusal", "hedged"]
        heads = ["hit", f"cov@{k}", "mrr", "correct", "corr+cite", "nums", "cite",
                 "trap_ref", "wrong_ref", "hedged"]
    else:
        cols = ["hit", "cov_k", "all_k", "cov_10", "cov_depth", "mrr"]
        heads = ["hit", f"cov@{k}", f"all@{k}", "cov@10", f"cov@{depth}", "mrr"]
    print("\n" + f"{'group':<26}{'n':>3}" + "".join(f"{h:>10}" for h in heads))
    for g in order:
        m = summary[g]
        print(f"{g:<26}{m['n']:>3}" + "".join(f(m[c], 10) for c in cols))
    print(f"\nAverage seconds/question: {summary['overall']['seconds']:.1f}")
    if full:
        pending = [r["id"] for r in rows if r.get("graded_by") == "needs_manual"]
        print(f"Needs manual grade ({len(pending)}): {pending}  -> add to {GRADES_PATH}, then --rescore")
    return summary


def append_csv(path: Path, row: dict) -> None:
    """Append one run; if new columns appear, rewrite the file with the combined header."""
    rows: list[dict] = []
    fields: list[str] = []
    if path.exists():
        with path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            fields = list(reader.fieldnames or [])
            # Values beyond the header land under key None (misaligned old rows): drop them
            rows = [{k: v for k, v in r.items() if k is not None} for r in reader]
    for key in row:
        if key not in fields:
            fields.append(key)
    rows.append(row)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def save_run(rows: list[dict], summary: dict, settings: dict, name: str) -> None:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    run_path = RUNS_DIR / f"{name}.json"
    run_path.write_text(json.dumps({"settings": settings, "summary": summary, "results": rows},
                                   indent=2, ensure_ascii=False), encoding="utf-8")
    o = summary["overall"]
    append_csv(RUNS_CSV, {"timestamp": datetime.now().strftime("%Y%m%d_%H%M"), **settings, "n": o["n"],
                          **{m: (round(o[m], 3) if o[m] is not None else "") for m in METRICS}})
    print(f"Saved {run_path} and appended {RUNS_CSV}")


def base_row(q: dict) -> dict:
    return {"id": q["id"], "type": q["type"], "weak_spot": q.get("weak_spot", []), "question": q["question"]}


# ---------- main ----------

def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate the RAG pipeline against the golden set.")
    parser.add_argument("--golden", default="evals/golden_v1.json")
    parser.add_argument("--mode", choices=["retrieval", "full"], default="retrieval")
    parser.add_argument("--k", type=int, default=5, help="Chunks the LLM sees")
    parser.add_argument("--depth", type=int, default=20, help="How deep to retrieve for diagnostics")
    parser.add_argument("--ids", nargs="*", help="Only these question IDs, e.g. --ids g001 g005")
    parser.add_argument("--llm", default=DEFAULT_LLM)
    parser.add_argument("--note", default="", help="Free text saved with the run, e.g. 'baseline'")
    parser.add_argument("--rescore", help="Re-grade a saved run JSON (no LLM calls)")
    args = parser.parse_args()

    golden = json.loads(Path(args.golden).read_text(encoding="utf-8"))
    by_id = {q["id"]: q for q in golden["questions"]}
    rows: list[dict] = []

    # ----- rescore a saved run -----
    if args.rescore:
        src = Path(args.rescore)
        old = json.loads(src.read_text(encoding="utf-8"))
        settings = {**old["settings"], "rescored_from": src.stem,
                    "note": args.note or f"rescore of {src.stem}"}
        if settings["golden"] != golden["version"]:
            print(f"WARNING: run used golden {settings['golden']}, now scoring with {golden['version']}")
        k, depth, full = settings["k"], settings["depth"], settings["mode"] == "full"
        texts = {c["chunk_id"]: c["text"] for c in load_chunks(golden["doc_id"])}
        manual = load_manual(src.stem)
        print(f"Rescoring {src.name} | manual grades: {len(manual)}\n")

        for old_row in old["results"]:
            q = by_id[old_row["id"]]
            retrieved_ids = [r["chunk_id"] for r in old_row["retrieved"]]
            row = {**base_row(q), **score_retrieval(q, retrieved_ids, k, depth)}
            if full:
                row.update(score_answer(q, old_row["answer"], [texts[c] for c in retrieved_ids[:k]]))
                add_correctness(row, q, manual)
            row["seconds"] = old_row["seconds"]
            row["retrieved"] = old_row["retrieved"]
            rows.append(row)
            print_row(row, full, k)

        summary = print_summary(rows, full, k, depth)
        save_run(rows, summary, settings, f"{src.stem}_rescored")
        return 0

    # ----- live run -----
    full = args.mode == "full"
    k, depth = args.k, args.depth
    questions = golden["questions"]
    if args.ids:
        questions = [q for q in questions if q["id"] in args.ids]
    if not full:  # traps have no evidence -> nothing to score without the LLM
        questions = [q for q in questions if q.get("evidence_chunks")]
    print(f"Golden {golden['version']} | mode={args.mode} | k={k} | {len(questions)} questions\n")

    model, client = load_retriever()
    try:
        for q in questions:
            t0 = time.perf_counter()
            points = retrieve_with(model, client, q["question"], depth)
            retrieved_ids = [p.payload["chunk_id"] for p in points]
            row = {**base_row(q), **score_retrieval(q, retrieved_ids, k, depth)}

            if full:
                top = points[:k]
                try:
                    reply = generate(build_user_message(q["question"], top), args.llm)
                except httpx.ConnectError:
                    print("ERROR: cannot reach Ollama at localhost:11434. Is Ollama running?", file=sys.stderr)
                    return 1
                row.update(score_answer(q, reply["message"]["content"], [p.payload["text"] for p in top]))
                add_correctness(row, q, manual={})
                row["prompt_tokens"] = reply.get("prompt_eval_count", 0)

            row["seconds"] = round(time.perf_counter() - t0, 2)
            row["retrieved"] = [
                {"rank": i, "chunk_id": p.payload["chunk_id"],
                 "printed_page": p.payload["printed_page"], "score": round(p.score, 4)}
                for i, p in enumerate(points, start=1)
            ]
            rows.append(row)
            print_row(row, full, k)
    finally:
        client.close()

    summary = print_summary(rows, full, k, depth)
    settings = {"mode": args.mode, "golden": golden["version"], "k": k, "depth": depth,
                "embed_model": EMBED_MODEL, "llm": args.llm if full else "",
                "ids": " ".join(args.ids) if args.ids else "all", "note": args.note}
    save_run(rows, summary, settings, f"eval_{args.mode}_{datetime.now().strftime('%Y%m%d_%H%M')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())