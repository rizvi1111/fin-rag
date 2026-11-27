"""Step 6b: retrieve relevant chunks, then ask a local LLM (Ollama) to answer with citations.

Usage (PowerShell):
    uv run python scripts/ask.py "How much revenue did Apple make in 2026?"
    uv run python scripts/ask.py "What were net sales in Greater China in 2026?" --k 5

Requires: Ollama running (tray icon) and the model pulled: ollama pull llama3.2:3b

Known shortcuts (TODO):
- no reranking; top-k straight from vector search
- citations are checked by eye, not verified automatically (Phase 2/3)
"""

from __future__ import annotations

import argparse
import sys

import httpx
from qdrant_client import QdrantClient
from sentence_transformers import SentenceTransformer

QDRANT_PATH = "data/qdrant"
COLLECTION = "fin_rag_chunks"
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "
OLLAMA_URL = "http://localhost:11434/api/chat"
DEFAULT_LLM = "llama3.2:3b"

SYSTEM_PROMPT = """You are a financial analyst assistant answering questions about SEC filings.
Rules:
- Answer ONLY using the numbered sources provided. Do not use outside knowledge.
- Cite every fact with its source number in square brackets, e.g. [1] or [2][3].
- Keep numbers exactly as written in the sources and include units (e.g. "$478,834 million").
- If the sources do not contain the answer, reply exactly: "I could not find this in the provided filing."
- Be concise: 1-4 sentences."""


def page_label(printed_page: int | None) -> str:
    """Citation-friendly page label; cover/TOC pages have no printed number."""
    return f"page {printed_page}" if printed_page is not None else "unnumbered page (cover/contents)"


def load_retriever() -> tuple[SentenceTransformer, QdrantClient]:
    """Load the embedding model and open Qdrant ONCE; reuse for many questions."""
    return SentenceTransformer(EMBED_MODEL), QdrantClient(path=QDRANT_PATH)


def retrieve_with(model: SentenceTransformer, client: QdrantClient, question: str, k: int) -> list:
    """Step 1 - RETRIEVE: embed the question and get the top-k chunks from Qdrant."""
    query_vector = model.encode(QUERY_INSTRUCTION + question, normalize_embeddings=True)
    return client.query_points(
        collection_name=COLLECTION, query=query_vector.tolist(), limit=k, with_payload=True
    ).points


def retrieve(question: str, k: int) -> list:
    """One-off retrieval (ask.py): load, retrieve, close."""
    model, client = load_retriever()
    try:
        return retrieve_with(model, client, question, k)
    finally:
        client.close()


def build_user_message(question: str, points: list) -> str:
    """Step 2 - AUGMENT: put the retrieved chunks into the prompt as numbered sources."""
    blocks = []
    for i, point in enumerate(points, start=1):
        p = point.payload
        header = f"[{i}] {p['company_name']} 10-K, fiscal year ended {p['report_date']}, {page_label(p['printed_page'])}"
        blocks.append(f"{header}\n{p['text']}")
    sources = "\n\n".join(blocks)
    return f"Sources:\n\n{sources}\n\nQuestion: {question}"


def generate(user_message: str, llm: str) -> dict:
    """Step 3 - GENERATE: send system + user messages to Ollama and return its JSON reply."""
    payload = {
        "model": llm,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
        "stream": False,  # wait for the full answer instead of word-by-word
        "options": {"temperature": 0, "num_ctx": 4096},
    }
    response = httpx.post(OLLAMA_URL, json=payload, timeout=300.0)  # CPU generation can be slow
    response.raise_for_status()
    return response.json()


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask a question about the 10-K; get a cited answer.")
    parser.add_argument("question", help="Your question, in quotes")
    parser.add_argument("--k", type=int, default=5, help="How many chunks to retrieve")
    parser.add_argument("--llm", default=DEFAULT_LLM, help="Ollama model name")
    args = parser.parse_args()

    points = retrieve(args.question, args.k)
    user_message = build_user_message(args.question, points)

    try:
        reply = generate(user_message, args.llm)
    except httpx.ConnectError:
        print("ERROR: cannot reach Ollama at localhost:11434. Is Ollama running (tray icon)?", file=sys.stderr)
        return 1

    answer = reply["message"]["content"]
    # Ollama reports token counts and timings (durations are in nanoseconds)
    prompt_tokens = reply.get("prompt_eval_count", 0)
    answer_tokens = reply.get("eval_count", 0)
    gen_seconds = reply.get("eval_duration", 0) / 1e9
    total_seconds = reply.get("total_duration", 0) / 1e9

    print(f"\nQuestion: {args.question}\n")
    print(f"Answer:\n{answer}\n")
    print("Sources:")
    for i, point in enumerate(points, start=1):
        p = point.payload
        print(f"  [{i}] {page_label(p['printed_page'])}  score={point.score:.3f}  ({p['chunk_id']})")
    print(f"\nLink: {points[0].payload['source_url']}")
    speed = answer_tokens / gen_seconds if gen_seconds else 0
    print(
        f"Stats: prompt {prompt_tokens} tokens, answer {answer_tokens} tokens, "
        f"{speed:.1f} tokens/s, total {total_seconds:.1f}s"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())