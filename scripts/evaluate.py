"""Step 9: evaluate the RAG pipeline against the golden set.

Modes
  retrieval (default): no LLM, seconds. Scores chunk-level retrieval.
  full: retrieval + generation with the local LLM (~1 min/question on CPU). Adds answer checks.

Retrieval metrics (questions with evidence; traps excluded)
  hit        any expected chunk in top k
  cov_k      share of evidence items found in top k   (MAIN METRIC)
  all_k      every evidence item found in top k (could the model answer at all?)
  cov_10 / cov_depth   same at deeper cut-offs (rank 6-20 -> reranking could fix)
  mrr        1 / rank of first expected chunk within depth (0 if not found)
Answer metrics (full mode)
  numbers_ok     all expected_numbers appear in the answer (None if the question has none -> grade by hand)
  cite_ok        share of cited sources that contain at least one evidence item
  trap_refused   trap questions answered with the refusal phrase
  wrong_refusal  real questions refused
  seconds        end-to-end time per question

Usage:
    uv run python scripts/evaluate.py [--mode retrieval|full] [--k 5] [--depth 20]
                                      [--ids g001 g005] [--llm llama3.2:3b] [--note "..."]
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
from derive_expected import number_pattern, phrase_pattern

RUNS_DIR = Path("data/runs")
RUNS_CSV = Path("evals/runs.csv")
REFUSAL = "I could not find this in the provided filing"
RETRIEVAL_METRICS = ["hit", "cov_k", "all_k", "cov_10", "cov_depth", "mrr"]
ANSWER_METRICS = ["numbers_ok", "cite_ok", "trap_refused", "wrong_refusal", "seconds"]
METRICS = RETRIEVAL_METRICS + ANSWER_METRICS


# ---------- retrieval scoring ----------

def score_retrieval(q: dict, retrieved_ids: list[str], k: int, depth: int) -> dict:
    """Score one question from the ranked list of retrieved chunk IDs."""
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

def cited_sources(answer: str) -> list[int]:
    """Source numbers cited in the answer: handles [1], [2][3] and [1, 2]."""
    nums: list[int] = []
    for group in re.findall(r"\[(\d+(?:\s*,\s*\d+)*)\]", answer):
        nums += [int(n) for n in group.split(",")]
    return sorted(set(nums))


def score_answer(q: dict, answer: str, top_points: list) -> dict:
    is_trap = q["type"] == "trap"
    refused = REFUSAL.lower() in answer.lower()
    result = {
        "answer": answer, "refused": refused, "cited": [], "uncited": False,
        "numbers_ok": None, "cite_ok": None,
        "trap_refused": int(refused) if is_trap else None,
        "wrong_refusal": int(refused) if not is_trap else None,
    }
    if is_trap or refused:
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
            if 1 <= c <= len(top_points) and any(p.search(top_points[c - 1].payload["text"]) for p in patterns)
        )
        result["cite_ok"] = supported / len(cited)
    return result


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


def append_csv(path: Path, row: dict) -> None:
    is_new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(row))
        if is_new:
            writer.writeheader()
        writer.writerow(row)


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
    args = parser.parse_args()
    full = args.mode == "full"

    golden = json.loads(Path(args.golden).read_text(encoding="utf-8"))
    questions = golden["questions"]
    if args.ids:
        questions = [q for q in questions if q["id"] in args.ids]
    if not full:  # traps have no evidence -> nothing to score without the LLM
        questions = [q for q in questions if q.get("evidence_chunks")]
    print(f"Golden {golden['version']} | mode={args.mode} | k={args.k} | {len(questions)} questions\n")

    model, client = load_retriever()
    rows = []
    try:
        for q in questions:
            t0 = time.perf_counter()
            points = retrieve_with(model, client, q["question"], args.depth)
            retrieved_ids = [p.payload["chunk_id"] for p in points]

            row = {"id": q["id"], "type": q["type"], "weak_spot": q.get("weak_spot", []),
                   "question": q["question"]}
            if q.get("evidence_chunks"):
                row.update(score_retrieval(q, retrieved_ids, args.k, args.depth))
            else:
                row.update({m: None for m in RETRIEVAL_METRICS}, first_rank=None, item_ranks={})

            if full:
                top = points[: args.k]
                try:
                    reply = generate(build_user_message(q["question"], top), args.llm)
                except httpx.ConnectError:
                    print("ERROR: cannot reach Ollama at localhost:11434. Is Ollama running?", file=sys.stderr)
                    return 1
                row.update(score_answer(q, reply["message"]["content"], top))
                row["prompt_tokens"] = reply.get("prompt_eval_count", 0)

            row["seconds"] = round(time.perf_counter() - t0, 2)
            row["retrieved"] = [
                {"rank": i, "chunk_id": p.payload["chunk_id"],
                 "printed_page": p.payload["printed_page"], "score": round(p.score, 4)}
                for i, p in enumerate(points, start=1)
            ]
            rows.append(row)

            line = f"{q['id']} [{q['type']:<11}] hit={f(row['hit'], 1, 0)} cov@{args.k}={f(row['cov_k'], 4)}"
            if full:
                line += (f" | refused={'Y' if row['refused'] else 'n'} nums={f(row['numbers_ok'], 1, 0)}"
                         f" cite={f(row['cite_ok'], 4)} cited={row['cited']} {row['seconds']:.0f}s")
            else:
                line += f" mrr={f(row['mrr'], 4)}  {fmt_ranks(row['item_ranks'])}"
            print(line)
            if full:
                print("    " + row["answer"].replace("\n", " ")[:200])
    finally:
        client.close()

    summary = summarise(rows)
    order = ["overall"] + sorted(g for g in summary if g.startswith("type:")) \
                        + sorted(g for g in summary if g.startswith("weak:"))
    cols = ["hit", "cov_k", "all_k", "cov_10", "cov_depth", "mrr"]
    heads = ["hit", f"cov@{args.k}", f"all@{args.k}", "cov@10", f"cov@{args.depth}", "mrr"]
    if full:
        cols += ["numbers_ok", "cite_ok", "trap_refused", "wrong_refusal"]
        heads += ["nums", "cite", "trap_ref", "wrong_ref"]
    print("\n" + f"{'group':<26}{'n':>3}" + "".join(f"{h:>10}" for h in heads))
    for g in order:
        m = summary[g]
        print(f"{g:<26}{m['n']:>3}" + "".join(f(m[c], 10) for c in cols))
    print(f"\nAverage seconds/question: {summary['overall']['seconds']:.1f}")

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    settings = {"mode": args.mode, "golden": golden["version"], "k": args.k, "depth": args.depth,
                "embed_model": EMBED_MODEL, "llm": args.llm if full else "",
                "ids": " ".join(args.ids) if args.ids else "all", "note": args.note}
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    run_path = RUNS_DIR / f"eval_{args.mode}_{stamp}.json"
    run_path.write_text(json.dumps({"settings": settings, "summary": summary, "results": rows},
                                   indent=2, ensure_ascii=False), encoding="utf-8")

    o = summary["overall"]
    append_csv(RUNS_CSV, {"timestamp": stamp, **settings, "n": o["n"],
                          **{m: (round(o[m], 3) if o[m] is not None else "") for m in METRICS}})
    print(f"Saved {run_path} and appended {RUNS_CSV}")
    return 0


if __name__ == "__main__":
    sys.exit(main())