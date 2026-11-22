"""Step 5d: semantic search over the Qdrant index.

Usage (PowerShell):
    uv run python scripts/search.py "How much revenue did Apple make in 2026?"
    uv run python scripts/search.py "What are the risks related to China?" --k 3
"""

from __future__ import annotations

import argparse
import sys

from qdrant_client import QdrantClient
from sentence_transformers import SentenceTransformer

QDRANT_PATH = "data/qdrant"
COLLECTION = "fin_rag_chunks"
MODEL_NAME = "BAAI/bge-small-en-v1.5"  # MUST be the same model used to build the index
QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "  # bge: queries only


def main() -> int:
    parser = argparse.ArgumentParser(description="Search the 10-K index by meaning.")
    parser.add_argument("query", help="Your question, in quotes")
    parser.add_argument("--k", type=int, default=5, help="How many results to return")
    args = parser.parse_args()

    # 1. Embed the question with the same model (plus bge's query instruction)
    model = SentenceTransformer(MODEL_NAME)
    query_vector = model.encode(QUERY_INSTRUCTION + args.query, normalize_embeddings=True)

    # 2. Ask Qdrant for the k most similar chunks
    client = QdrantClient(path=QDRANT_PATH)
    results = client.query_points(
        collection_name=COLLECTION,
        query=query_vector.tolist(),
        limit=args.k,
        with_payload=True,
    ).points
    client.close()

    # 3. Show the results
    print(f"\nQuestion: {args.query}\n")
    for rank, point in enumerate(results, start=1):
        p = point.payload
        preview = p["text"][:200].replace("\n", " / ")
        print(f"#{rank}  score={point.score:.3f}  printed p.{p['printed_page']}  ({p['chunk_id']})")
        print(f"    {preview}...\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())