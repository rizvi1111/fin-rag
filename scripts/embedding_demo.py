"""Step 5a: what does an embedding look like, and how do we measure 'similar meaning'?"""

from sentence_transformers import SentenceTransformer, util

# 1. Load the embedding model (first run downloads ~130 MB from Hugging Face, then it's cached)
model = SentenceTransformer("BAAI/bge-small-en-v1.5")

sentences = [
    "Apple's total net sales were $478.8 billion in fiscal 2026.",  # 0
    "Revenue for Apple grew to about 479 billion dollars last year.",  # 1: same meaning, different words
    "The company has subsidiaries in Ireland and Singapore.",  # 2: same domain, different topic
    "I had pasta for dinner.",  # 3: unrelated
]

# 2. Turn each sentence into a list of numbers
embeddings = model.encode(sentences, normalize_embeddings=True)

print("Number of sentences :", len(embeddings))
print("Numbers per sentence:", len(embeddings[0]))
print("First 8 numbers of sentence 0:", embeddings[0][:8].round(3))

# 3. Compare every sentence with every other one (cosine similarity: closer to 1 = more similar)
scores = util.cos_sim(embeddings, embeddings)

print("\nSimilarity of sentence 0 to the others:")
for i, sentence in enumerate(sentences):
    print(f"  {scores[0][i]:.3f}  {sentence}")