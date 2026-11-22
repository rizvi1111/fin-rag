"""Naive chunker: parsed pages -> ~fixed-size character chunks with overlap.

Usage (PowerShell):
    uv run python scripts/chunk_pages.py --ticker AAPL
    uv run python scripts/chunk_pages.py --ticker AAPL --chunk-size 1000 --overlap 150 --force

Reads  data/parsed/<TICKER>/*.jsonl  (one record per page, from parse_10k.py)
Writes data/chunks/<TICKER>/*.jsonl  (one record per chunk)

Design choice (Option B): chunks never cross a page boundary, so every chunk has exactly
one printed_page for citations.

v1: cut at an exact character count -> cuts landed mid-word ("a different mi" / "x of services")
v2: cut at the nearest line break (or space) before the limit; start chunks at a line start

Known shortcuts (TODO):
- content continuing across a page break is split
- small leftover chunks at the end of pages
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PARSED_DIR = Path("data/parsed")
CHUNKS_DIR = Path("data/chunks")


def chunk_text(text: str, chunk_size: int, overlap: int) -> list[str]:
    """Cut text into ~chunk_size pieces at natural break points, repeating ~overlap chars."""
    if overlap >= chunk_size // 2:
        raise ValueError("overlap must be less than half of chunk_size")

    chunks = []
    start = 0
    n = len(text)
    while True:
        end = min(start + chunk_size, n)

        # v2: if we're not at the end of the page, move the cut back to a natural break
        if end < n:
            search_from = start + chunk_size // 2  # only search the second half, so chunks don't get tiny
            cut = text.rfind("\n", search_from, end)  # rfind = search backwards for the last line break
            if cut == -1:
                cut = text.rfind(" ", search_from, end)  # no line break? use the last space
            if cut != -1:
                end = cut

        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break  # reached the end of the page

        # v2: step back by `overlap`, then move forward to the start of a line (or word)
        next_start = end - overlap
        line_start = text.find("\n", next_start, end)  # find = search forwards
        if line_start != -1:
            next_start = line_start + 1
        else:
            word_start = text.find(" ", next_start, end)
            if word_start != -1:
                next_start = word_start + 1
        start = next_start
    return chunks


def main() -> int:
    parser = argparse.ArgumentParser(description="Chunk parsed 10-K pages into ~fixed-size pieces.")
    parser.add_argument("--ticker", required=True, help="Ticker symbol, e.g. AAPL")
    parser.add_argument("--chunk-size", type=int, default=1000, help="Max characters per chunk")
    parser.add_argument("--overlap", type=int, default=150, help="Approx. characters repeated between chunks")
    parser.add_argument("--force", action="store_true", help="Re-chunk even if output exists")
    args = parser.parse_args()
    ticker = args.ticker.upper()

    page_files = sorted((PARSED_DIR / ticker).glob("*.jsonl"))
    if not page_files:
        print(f"ERROR: no parsed files in {PARSED_DIR / ticker}. Run parse_10k.py first.", file=sys.stderr)
        return 1

    out_dir = CHUNKS_DIR / ticker
    out_dir.mkdir(parents=True, exist_ok=True)

    for page_file in page_files:
        out_path = out_dir / page_file.name
        if out_path.exists() and not args.force:
            print(f"Already chunked, skipping: {out_path}  (use --force to re-chunk)")
            continue

        # Read the pages (one JSON record per line)
        with page_file.open(encoding="utf-8") as f:
            pages = [json.loads(line) for line in f]

        chunks = []
        for page in pages:
            pieces = chunk_text(page["text"], args.chunk_size, args.overlap)
            for i, piece in enumerate(pieces):
                chunks.append(
                    {
                        # Stable, readable ID, e.g. AAPL_10-K_2026-09-26_p055_c00
                        "chunk_id": f"{page['doc_id']}_p{page['page']:03d}_c{i:02d}",
                        "doc_id": page["doc_id"],
                        "ticker": page["ticker"],
                        "company_name": page["company_name"],
                        "report_date": page["report_date"],
                        "source_url": page["source_url"],
                        "page": page["page"],
                        "printed_page": page["printed_page"],
                        "chunk_index": i,
                        "n_chars": len(piece),
                        "text": piece,
                    }
                )

        with out_path.open("w", encoding="utf-8") as f:
            for chunk in chunks:
                f.write(json.dumps(chunk, ensure_ascii=False) + "\n")

        sizes = [c["n_chars"] for c in chunks]
        print(f"Chunked: {page_file.name}")
        print(f"  pages in              : {len(pages)}")
        print(f"  chunks out            : {len(chunks)}")
        print(f"  chunk size min/avg/max: {min(sizes)} / {sum(sizes) // len(sizes)} / {max(sizes)}")
        print(f"  chunks under 300 chars: {sum(1 for s in sizes if s < 300)}")
        print(f"  saved                 : {out_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())