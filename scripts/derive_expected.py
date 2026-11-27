"""Fill in evidence_chunks / expected_chunks / expected_pages in a golden set.

Reads the evidence fields (evidence_numbers, evidence_phrases) of each question,
searches the chunk JSONL for them, and writes the matching chunk IDs back into
the same golden file. Re-run whenever chunking changes (chunk IDs change).

Usage:
    uv run python scripts/derive_expected.py [--golden evals/golden_v1.json]
"""

import argparse
import json
import re
import sys
from pathlib import Path

CHUNKS_DIR = Path("data/chunks")


def number_pattern(num: str) -> re.Pattern:
    # Before: no digit, comma or dot  -> "82,378" won't match inside "182,378" or "1,082,378"
    # After:  no digit, and no comma/dot followed by a digit -> won't match the start of "82,378,5" or "82,378.5"
    #         (a plain trailing comma or full stop, like "82,378, which", is still allowed)
    return re.compile(rf"(?<![\d,.]){re.escape(num)}(?![.,]?\d)")


def phrase_pattern(phrase: str) -> re.Pattern:
    # Case-insensitive; any whitespace run (spaces, line breaks) counts as one space.
    words = [re.escape(w) for w in phrase.split()]
    return re.compile(r"\s+".join(words), re.IGNORECASE)


def load_chunks(doc_id: str) -> list[dict]:
    ticker = doc_id.split("_")[0]
    path = CHUNKS_DIR / ticker / f"{doc_id}.jsonl"
    if not path.exists():
        sys.exit(f"ERROR: chunk file not found: {path}  (run chunk_pages.py first)")
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--golden", default="evals/golden_v1.json")
    args = parser.parse_args()

    golden_path = Path(args.golden)
    golden = json.loads(golden_path.read_text(encoding="utf-8"))
    chunks = load_chunks(golden["doc_id"])
    print(f"Loaded {len(chunks)} chunks for {golden['doc_id']}\n")

    problems = 0
    for q in golden["questions"]:
        evidence_chunks: dict[str, list[str]] = {}
        matched: dict[str, dict] = {}  # chunk_id -> chunk (union over all evidence items)
        warnings: list[str] = []

        items = [(n, number_pattern(n)) for n in q.get("evidence_numbers", [])]
        items += [(p, phrase_pattern(p)) for p in q.get("evidence_phrases", [])]

        for label, pattern in items:
            hits = [c for c in chunks if pattern.search(c["text"])]
            evidence_chunks[label] = [c["chunk_id"] for c in hits]
            for c in hits:
                matched[c["chunk_id"]] = c
            if not hits:
                warnings.append(f"'{label}' matches NO chunk (typo, or not in the document?)")

        if q["type"] != "trap" and not items:
            warnings.append("no evidence items (retrieval can't be scored for this question)")

        q["evidence_chunks"] = evidence_chunks
        q["expected_chunks"] = sorted(matched)
        q["expected_pages"] = sorted(
            {c["printed_page"] for c in matched.values() if c["printed_page"] is not None}
        )

        print(f"{q['id']} [{q['type']}] {len(q['expected_chunks'])} chunks, pages {q['expected_pages']}")
        for label, ids in evidence_chunks.items():
            print(f"    {label!r}: {len(ids)} chunk(s)")
        for w in warnings:
            print(f"    WARNING: {w}")
            problems += 1

    with golden_path.open("w", encoding="utf-8", newline="\n") as f:
        json.dump(golden, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print(f"\nWrote {golden_path}  ({problems} warning(s))")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())