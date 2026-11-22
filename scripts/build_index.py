"""Step 5c: embed every chunk with bge-small and store it in Qdrant (local mode).

Usage (PowerShell):
    uv run python scripts/build_index.py --ticker AAPL
    uv run python scripts/build_index.py --ticker AAPL --recreate   # drop and rebuild the collection

Reads  data/chunks/<TICKER>/*.jsonl
Writes data/qdrant/   (Qdrant local-mode storage; gitignored via data/)

Known shortcuts (TODO):
- re-embeds every chunk on every run; skip unchanged chunks (text hash) in Phase 3
- chunks deleted upstream stay in the index unless --recreate is used
- settings are constants; move to config in Phase 3
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams
from sentence_transformers import SentenceTransformer

CHUNKS_DIR = Path("data/chunks")
QDRANT_PATH = "data/qdrant"
COLLECTION = "fin_rag_chunks"
MODEL_NAME = "BAAI/bge-small-en-v1.5"
BATCH_SIZE = 32


def point_id(chunk_id: str) -> str:
    """Qdrant ids must be numbers or UUIDs. uuid5 turns our chunk_id into a UUID that is
    always the same for the same chunk_id, so re-running updates points instead of duplicating."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


def main() -> int:
    parser = argparse.ArgumentParser(description="Embed chunks and index them in Qdrant.")
    parser.add_argument("--ticker", required=True, help="Ticker symbol, e.g. AAPL")
    parser.add_argument("--recreate", action="store_true", help="Delete and rebuild the collection")
    args = parser.parse_args()
    ticker = args.ticker.upper()

    # 1. Load chunks
    chunk_files = sorted((CHUNKS_DIR / ticker).glob("*.jsonl"))
    if not chunk_files:
        print(f"ERROR: no chunk files in {CHUNKS_DIR / ticker}. Run chunk_pages.py first.", file=sys.stderr)
        return 1
    chunks = []
    for path in chunk_files:
        with path.open(encoding="utf-8") as f:
            chunks.extend(json.loads(line) for line in f)
    print(f"Loaded {len(chunks)} chunks")

    # 2. Load the embedding model
    model = SentenceTransformer(MODEL_NAME)
    dim = model.get_embedding_dimension()  # 384 for bge-small (renamed in newer sentence-transformers)

    # 3. Open Qdrant (local mode = just a folder on disk) and make sure the collection exists
    client = QdrantClient(path=QDRANT_PATH)
    if args.recreate and client.collection_exists(COLLECTION):
        client.delete_collection(COLLECTION)
        print(f"Deleted collection '{COLLECTION}'")
    if not client.collection_exists(COLLECTION):
        client.create_collection(
            collection_name=COLLECTION,
            vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
        )
        print(f"Created collection '{COLLECTION}' (size={dim}, distance=cosine)")

    # 4. Embed all chunk texts (in batches of 32; progress bar shows how it's going)
    start = time.perf_counter()
    vectors = model.encode(
        [c["text"] for c in chunks],
        batch_size=BATCH_SIZE,
        normalize_embeddings=True,
        show_progress_bar=True,
    )
    embed_seconds = time.perf_counter() - start

    # 5. Build points (id + vector + payload) and upsert them
    points = [
        PointStruct(id=point_id(chunk["chunk_id"]), vector=vector.tolist(), payload=chunk)
        for chunk, vector in zip(chunks, vectors)
    ]
    client.upsert(collection_name=COLLECTION, points=points)

    total = client.count(collection_name=COLLECTION, exact=True).count
    print(f"Embedded {len(chunks)} chunks in {embed_seconds:.1f}s ({len(chunks) / embed_seconds:.1f} chunks/s)")
    print(f"Points in collection '{COLLECTION}': {total}")
    client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())