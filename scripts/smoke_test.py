"""Step 7: run every smoke-test question through the RAG pipeline, auto-check what we can,
print a report for manual review, and save the run to data/runs/.

Usage (PowerShell):
    uv run python scripts/smoke_test.py
    uv run python scripts/smoke_test.py --k 5 --llm llama3.2:3b

Auto checks:
  - retrieval hit: is any expected page among the retrieved printed pages?
  - numbers: are the expected numbers in the answer?
  - citations: do the cited sources contain an expected number?
  - refusal: traps should refuse; real questions should not
Narrative and calculation answers are reviewed by eye.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx
from qdrant_client import QdrantClient
from sentence_transformers import SentenceTransformer

# Reuse the pipeline pieces from ask.py (same folder), so there is one source of truth
from ask import (
    COLLECTION,
    DEFAULT_LLM,
    EMBED_MODEL,
    QDRANT_PATH,
    QUERY_INSTRUCTION,
    build_user_message,
    generate,
    page_label,
)

QUESTIONS_FILE = Path("evals/smoke_questions.json")
RUNS_DIR = Path("data/runs")
REFUSAL_PHRASE = "could not find this"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the smoke-test questions through the RAG pipeline.")
    parser.add_argument("--k", type=int, default=5, help="Chunks to retrieve per question")
    parser.add_argument("--llm", default=DEFAULT_LLM, help="Ollama model name")
    args = parser.parse_args()

    questions = json.loads(QUESTIONS_FILE.read_text(encoding="utf-8"))
    print(f"Loaded {len(questions)} questions from {QUESTIONS_FILE}")

    # Load once, reuse for every question
    model = SentenceTransformer(EMBED_MODEL)
    client = QdrantClient(path=QDRANT_PATH)

    results = []
    for n, q in enumerate(questions, start=1):
        print(f"\n[{n}/{len(questions)}] {q['id']} ({q['type']}): {q['question']}")
        start = time.perf_counter()

        # RETRIEVE
        query_vector = model.encode(QUERY_INSTRUCTION + q["question"], normalize_embeddings=True)
        points = client.query_points(
            collection_name=COLLECTION, query=query_vector.tolist(), limit=args.k, with_payload=True
        ).points

        # AUGMENT + GENERATE
        try:
            reply = generate(build_user_message(q["question"], points), args.llm)
        except httpx.ConnectError:
            print("ERROR: cannot reach Ollama at localhost:11434. Is Ollama running?", file=sys.stderr)
            return 1
        answer = reply["message"]["content"].strip()
        seconds = time.perf_counter() - start

        # --- Auto checks ---
        is_trap = q["type"] == "trap"
        retrieved_pages = [p.payload["printed_page"] for p in points]
        refused = REFUSAL_PHRASE in answer.lower()

        retrieval_hit = None if is_trap else any(pg in q["expected_pages"] for pg in retrieved_pages)
        numbers_found = [num for num in q["expected_numbers"] if num in answer]

        cited = sorted({int(c) for c in re.findall(r"\[(\d+)\]", answer) if 1 <= int(c) <= len(points)})
        cited_with_number = [
            c for c in cited if any(num in points[c - 1].payload["text"] for num in q["expected_numbers"])
        ]

        result = {
            "id": q["id"],
            "type": q["type"],
            "question": q["question"],
            "expected": q["expected"],
            "answer": answer,
            "retrieved": [
                {"rank": i, "chunk_id": p.payload["chunk_id"], "printed_page": p.payload["printed_page"], "score": round(p.score, 3)}
                for i, p in enumerate(points, start=1)
            ],
            "retrieval_hit": retrieval_hit,
            "refused": refused,
            "numbers_expected": q["expected_numbers"],
            "numbers_found": numbers_found,
            "cited": cited,
            "cited_with_number": cited_with_number,
            "seconds": round(seconds, 1),
        }
        results.append(result)

        # --- Print the report for this question ---
        print(f"  Expected : {q['expected']}")
        print(f"  Answer   : {answer}")
        pages_str = ", ".join(
            f"{page_label(pg)}{' ✓' if pg in q['expected_pages'] else ''}" for pg in retrieved_pages
        )
        print(f"  Retrieved: {pages_str}")
        if is_trap:
            print(f"  Trap     : {'REFUSED ✓' if refused else 'DID NOT REFUSE ✗'}")
        else:
            print(f"  Hit@{args.k}   : {'YES ✓' if retrieval_hit else 'NO ✗'}")
            if refused:
                print("  Refusal  : REFUSED a real question ✗")
            if q["expected_numbers"]:
                print(f"  Numbers  : {len(numbers_found)}/{len(q['expected_numbers'])} found {numbers_found}")
                print(f"  Citations: cited {cited}; containing an expected number: {cited_with_number}")
            else:
                print("  Check    : MANUAL (narrative/calculation)")
        print(f"  Time     : {seconds:.1f}s")

    client.close()

    # --- Summary ---
    real = [r for r in results if r["type"] != "trap"]
    traps = [r for r in results if r["type"] == "trap"]
    numeric = [r for r in real if r["numbers_expected"]]
    hits = sum(1 for r in real if r["retrieval_hit"])
    traps_ok = sum(1 for r in traps if r["refused"])
    wrong_refusals = sum(1 for r in real if r["refused"])
    numbers_ok = sum(1 for r in numeric if len(r["numbers_found"]) == len(r["numbers_expected"]))
    faithful = sum(1 for r in numeric if r["cited"] and set(r["cited"]) == set(r["cited_with_number"]))
    avg_seconds = sum(r["seconds"] for r in results) / len(results)

    print("\n" + "=" * 60)
    print("SUMMARY")
    print(f"  Retrieval hit@{args.k}        : {hits}/{len(real)}")
    print(f"  Traps refused            : {traps_ok}/{len(traps)}")
    print(f"  Real questions refused   : {wrong_refusals}/{len(real)}  (should be 0)")
    print(f"  All expected numbers in answer : {numbers_ok}/{len(numeric)}")
    print(f"  All citations contain a number : {faithful}/{len(numeric)}")
    print(f"  Avg time per question    : {avg_seconds:.1f}s")
    print("=" * 60)

    # --- Save the run ---
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    run_path = RUNS_DIR / f"smoke_{datetime.now():%Y%m%d_%H%M}.json"
    run = {
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "settings": {"k": args.k, "llm": args.llm, "embed_model": EMBED_MODEL, "chunk_size": 1000, "overlap": 150},
        "results": results,
    }
    run_path.write_text(json.dumps(run, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved run: {run_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())