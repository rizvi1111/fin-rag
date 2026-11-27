"""Step 9: evaluate the RAG pipeline against the golden set.

Mode 'retrieval' (this version): no LLM; scores chunk-level retrieval in seconds.
  hit      = any expected chunk in top k
  cov_k    = share of evidence items found in top k   (MAIN METRIC)
  all_k    = every evidence item found in top k (could the model answer at all?)
  cov_10 / cov_depth = same as cov_k at deeper cut-offs (rank 6-20 -> reranking could fix)
  mrr      = 1 / rank of first expected chunk within depth (0 if not found)

Usage:
    uv run python scripts/evaluate.py [--k 5] [--depth 20] [--golden evals/golden_v1.json] [--note "baseline"]
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from ask import EMBED_MODEL, load_retriever, retrieve_with

RUNS_DIR = Path("data/runs")
RUNS_CSV = Path("evals/runs.csv")
METRICS = ["hit", "cov_k", "all_k", "cov_10", "cov_depth", "mrr"]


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


def summarise(rows: list[dict]) -> dict[str, dict]:
    """Average every metric overall, by question type and by weak spot."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups["overall"].append(r)
        groups[f"type:{r['type']}"].append(r)
        for w in r["weak_spot"]:
            groups[f"weak:{w}"].append(r)
    summary = {}
    for name, rs in groups.items():
        summary[name] = {"n": len(rs), **{m: sum(x[m] for x in rs) / len(rs) for m in METRICS}}
    return summary


def fmt_ranks(item_ranks: dict[str, int | None]) -> str:
    parts = []
    for item, rank in item_ranks.items():
        label = item if len(item) <= 22 else item[:21] + "…"
        parts.append(f"'{label}'@{rank if rank is not None else '-'}")
    return "  ".join(parts)


def append_csv(path: Path, row: dict) -> None:
    is_new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row))
        if is_new:
            writer.writeheader()
        writer.writerow(row)


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate retrieval against the golden set.")
    parser.add_argument("--golden", default="evals/golden_v1.json")
    parser.add_argument("--k", type=int, default=5, help="Chunks the LLM would see")
    parser.add_argument("--depth", type=int, default=20, help="How deep to retrieve for diagnostics")
    parser.add_argument("--note", default="", help="Free text saved with the run, e.g. 'baseline'")
    args = parser.parse_args()

    golden = json.loads(Path(args.golden).read_text(encoding="utf-8"))
    questions = [q for q in golden["questions"] if q.get("evidence_chunks")]
    skipped = [q["id"] for q in golden["questions"] if not q.get("evidence_chunks")]
    print(f"Golden {golden['version']}: {len(questions)} scored, skipped (no evidence/traps): {skipped}\n")

    model, client = load_retriever()
    rows = []
    try:
        for q in questions:
            t0 = time.perf_counter()
            points = retrieve_with(model, client, q["question"], args.depth)
            seconds = time.perf_counter() - t0

            retrieved_ids = [p.payload["chunk_id"] for p in points]
            s = score_retrieval(q, retrieved_ids, args.k, args.depth)
            rows.append({
                "id": q["id"], "type": q["type"], "weak_spot": q.get("weak_spot", []),
                "question": q["question"], "seconds": round(seconds, 3), **s,
                "retrieved": [
                    {"rank": i, "chunk_id": p.payload["chunk_id"],
                     "printed_page": p.payload["printed_page"], "score": round(p.score, 4)}
                    for i, p in enumerate(points, start=1)
                ],
            })
            print(f"{q['id']} [{q['type']:<11}] hit={s['hit']} cov@{args.k}={s['cov_k']:.2f} "
                  f"mrr={s['mrr']:.2f}  {fmt_ranks(s['item_ranks'])}")
    finally:
        client.close()

    summary = summarise(rows)
    order = ["overall"] + sorted(g for g in summary if g.startswith("type:")) \
                        + sorted(g for g in summary if g.startswith("weak:"))
    print(f"\n{'group':<26}{'n':>3}{'hit':>7}{'cov@'+str(args.k):>8}{'all@'+str(args.k):>8}"
          f"{'cov@10':>8}{'cov@'+str(args.depth):>8}{'mrr':>7}")
    for g in order:
        m = summary[g]
        print(f"{g:<26}{m['n']:>3}{m['hit']:>7.2f}{m['cov_k']:>8.2f}{m['all_k']:>8.2f}"
              f"{m['cov_10']:>8.2f}{m['cov_depth']:>8.2f}{m['mrr']:>7.2f}")

    # Save full run (gitignored) + one summary line in the committed run log
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    settings = {"mode": "retrieval", "golden": golden["version"], "k": args.k, "depth": args.depth,
                "embed_model": EMBED_MODEL, "note": args.note}
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    run_path = RUNS_DIR / f"eval_retrieval_{stamp}.json"
    run_path.write_text(json.dumps({"settings": settings, "summary": summary, "results": rows},
                                   indent=2, ensure_ascii=False), encoding="utf-8")

    o = summary["overall"]
    append_csv(RUNS_CSV, {
        "timestamp": stamp, **settings, "n": o["n"],
        **{m: round(o[m], 3) for m in METRICS},
        "avg_retrieval_s": round(sum(r["seconds"] for r in rows) / len(rows), 3),
    })
    print(f"\nSaved {run_path} and appended {RUNS_CSV}")
    return 0


if __name__ == "__main__":
    sys.exit(main())