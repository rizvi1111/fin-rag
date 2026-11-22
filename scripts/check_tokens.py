"""Step 5b: count REAL tokens per chunk with bge-small's tokenizer, and check the 512 limit."""

import json
from pathlib import Path

from sentence_transformers import SentenceTransformer

model = SentenceTransformer("BAAI/bge-small-en-v1.5")
tokenizer = model.tokenizer
limit = model.max_seq_length
print("Model token limit:", limit)

# 1. See how a tokenizer splits text
example = "Total net sales | $ | 478,834"
print(f"\nExample: {example!r}")
print("Tokens  :", tokenizer.tokenize(example))

# 2. Load all chunks
chunk_file = Path("data/chunks/AAPL/AAPL_10-K_2026-09-26.jsonl")
with chunk_file.open(encoding="utf-8") as f:
    chunks = [json.loads(line) for line in f]

# 3. Count tokens per chunk (input_ids includes 2 special tokens the model adds: [CLS] and [SEP])
results = []
for chunk in chunks:
    n_tokens = len(tokenizer(chunk["text"])["input_ids"])
    results.append((n_tokens, chunk))

token_counts = [n for n, _ in results]
total_chars = sum(c["n_chars"] for c in chunks)

print(f"\nChunks checked      : {len(chunks)}")
print(f"Tokens min/avg/max  : {min(token_counts)} / {sum(token_counts) // len(token_counts)} / {max(token_counts)}")
print(f"Avg chars per token : {total_chars / sum(token_counts):.2f}")
print(f"Chunks over {limit}     : {sum(1 for n in token_counts if n > limit)}")

# 4. The most 'token-dense' chunks (fewest characters per token)
print("\nMost token-dense chunks:")
results.sort(key=lambda r: r[1]["n_chars"] / r[0])
for n_tokens, chunk in results[:3]:
    print(f"  {chunk['chunk_id']}: {chunk['n_chars']} chars -> {n_tokens} tokens")
    print(f"    starts: {chunk['text'][:80]!r}")