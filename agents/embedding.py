"""Semantic Search & Embedding Layer.

Provides:
  1. Text embedding generation (multilingual, Vietnamese-aware)
  2. Vector similarity search (cosine similarity)
  3. Similar feedback finder (nearest neighbors)
  4. Cross-source entity resolution
  5. Unsupervised topic discovery (clustering)

Architecture:
  - Primary:   sentence-transformers (paraphrase-multilingual-MiniLM-L12-v2)
  - Fallback:  TF-IDF + cosine similarity (no dependencies)
  - Storage:   pgvector (production) / in-memory numpy array (dev)
"""

from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.common import feedback_text

# ---------------------------------------------------------------------------
# Embedding model abstraction
# ---------------------------------------------------------------------------

_EMBEDDING_MODEL = None      # sentence-transformers model (lazy loaded)
_EMBEDDING_DIM = 384         # MiniLM-L12-v2 dimension (384)
_EMBEDDING_MODEL_NAME = "paraphrase-multilingual-MiniLM-L12-v2"
_EMBEDDING_AVAILABLE = False  # Set to True after successful load


def _get_embedding_model() -> Any:
    """Lazy-load the sentence-transformers model."""
    global _EMBEDDING_MODEL, _EMBEDDING_AVAILABLE
    if _EMBEDDING_MODEL is not None:
        return _EMBEDDING_MODEL
    try:
        from sentence_transformers import SentenceTransformer
        _EMBEDDING_MODEL = SentenceTransformer(_EMBEDDING_MODEL_NAME)
        _EMBEDDING_AVAILABLE = True
        return _EMBEDDING_MODEL
    except ImportError:
        _EMBEDDING_AVAILABLE = False
        return None
    except Exception:
        _EMBEDDING_AVAILABLE = False
        return None


def embeddings_available() -> bool:
    """Check if full embedding model is available."""
    _get_embedding_model()
    return _EMBEDDING_AVAILABLE


# ---------------------------------------------------------------------------
# Normalize function (l2 norm)
# ---------------------------------------------------------------------------

def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    """L2-normalize a vector."""
    norm = np.linalg.norm(vec)
    if norm < 1e-12:
        return vec
    return vec / norm


# ---------------------------------------------------------------------------
# Text embedding
# ---------------------------------------------------------------------------

def embed_text(text: str) -> np.ndarray | None:
    """Generate embedding vector for a text string.

    Returns a numpy array of shape (384,) when the model is available,
    or None if not.
    """
    model = _get_embedding_model()
    if model is None:
        return None
    return model.encode(text, normalize_embeddings=True)


def embed_texts(texts: list[str], batch_size: int = 32) -> list[np.ndarray | None]:
    """Generate embeddings for multiple texts."""
    model = _get_embedding_model()
    if model is None:
        return [None] * len(texts)
    embeddings = model.encode(texts, normalize_embeddings=True, batch_size=batch_size)
    return [embeddings[i] for i in range(len(embeddings))]


def embed_feedbacks(feedbacks: list[dict[str, Any]]) -> list[np.ndarray | None]:
    """Generate embeddings for a list of feedback items."""
    texts = [feedback_text(f) for f in feedbacks]
    return embed_texts(texts)


# ---------------------------------------------------------------------------
# TF-IDF fallback vectorizer (no GPU/transformers dependency)
# ---------------------------------------------------------------------------

class _TfidfVectorizer:
    """Lightweight TF-IDF vectorizer for fallback mode.

    No external dependencies beyond the standard library.
    Used when sentence-transformers is not available.
    """

    def __init__(self, max_features: int = 500) -> None:
        self.max_features = max_features
        self.vocabulary: dict[str, int] = {}
        self.idf: dict[str, float] = {}

    def _tokenize(self, text: str) -> list[str]:
        """Simple Vietnamese-aware tokenization."""
        # Split on whitespace and punctuation
        import re
        tokens = re.findall(r'[a-zA-Zà-ỹÀ-Ỹ0-9]+', text.lower())
        # Filter very short tokens
        return [t for t in tokens if len(t) > 1]

    def fit(self, texts: list[str]) -> None:
        """Build vocabulary and compute IDF from corpus."""
        doc_freq: dict[str, int] = {}
        n_docs = 0

        for text in texts:
            tokens = set(self._tokenize(text))
            if not tokens:
                continue
            n_docs += 1
            for token in tokens:
                doc_freq[token] = doc_freq.get(token, 0) + 1

        # Select top-N by frequency
        sorted_terms = sorted(doc_freq.items(), key=lambda x: -x[1])
        self.vocabulary = {
            term: i for i, (term, _) in enumerate(sorted_terms[:self.max_features])
        }

        # Compute IDF
        for term, idx in self.vocabulary.items():
            df = doc_freq.get(term, 1)
            self.idf[term] = math.log((n_docs + 1) / (df + 1)) + 1.0

    def transform(self, text: str) -> np.ndarray:
        """Convert text to TF-IDF vector."""
        tokens = self._tokenize(text)
        if not tokens:
            return np.zeros(self.max_features)

        # TF
        tf: dict[str, float] = defaultdict(float)
        for token in tokens:
            if token in self.vocabulary:
                tf[token] += 1.0

        # TF-IDF
        vec = np.zeros(self.max_features)
        for token, count in tf.items():
            idx = self.vocabulary.get(token)
            if idx is not None:
                vec[idx] = count * self.idf.get(token, 1.0)

        return _l2_normalize(vec)

    def fit_transform(self, texts: list[str]) -> np.ndarray:
        """Fit on corpus and transform all texts."""
        self.fit(texts)
        return np.array([self.transform(t) for t in texts])


# ---------------------------------------------------------------------------
# Similarity search
# ---------------------------------------------------------------------------

def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Compute cosine similarity between two vectors."""
    a_norm = a / (np.linalg.norm(a) + 1e-12)
    b_norm = b / (np.linalg.norm(b) + 1e-12)
    return float(np.dot(a_norm, b_norm))


def _build_fallback_vectors(
    feedbacks: list[dict[str, Any]],
) -> tuple[np.ndarray, _TfidfVectorizer]:
    """Build TF-IDF vectors for fallback mode."""
    texts = [feedback_text(f) for f in feedbacks]
    vectorizer = _TfidfVectorizer()
    vectors = vectorizer.fit_transform(texts)
    return vectors, vectorizer


class SemanticIndex:
    """In-memory semantic search index over feedbacks.

    Stores embeddings (sentence-transformers or TF-IDF) and provides
    cosine similarity search.

    Usage:
        index = SemanticIndex()
        index.index_feedbacks(feedbacks)
        results = index.search("giao hàng trễ", top_k=10)
    """

    def __init__(self) -> None:
        self.feedbacks: list[dict[str, Any]] = []
        self.vectors: np.ndarray | None = None
        self._vectorizer: _TfidfVectorizer | None = None
        self._use_transformer = embeddings_available()

    @property
    def dimension(self) -> int:
        if self.vectors is not None:
            return self.vectors.shape[1]
        return _EMBEDDING_DIM if self._use_transformer else 500

    @property
    def size(self) -> int:
        return len(self.feedbacks)

    def index_feedbacks(self, feedbacks: list[dict[str, Any]]) -> None:
        """Build index from a list of feedbacks."""
        self.feedbacks = list(feedbacks)
        if not feedbacks:
            self.vectors = np.array([]).reshape(0, 1)
            return

        if self._use_transformer:
            embeddings = embed_feedbacks(feedbacks)
            valid = [(i, e) for i, e in enumerate(embeddings) if e is not None]
            if valid:
                dim = valid[0][1].shape[0]
                self.vectors = np.zeros((len(feedbacks), dim))
                for i, emb in valid:
                    self.vectors[i] = emb
                # Fill zeros for None embeddings
                self.vectors = np.array([emb if emb is not None else np.zeros(self.vectors.shape[1])
                                          for emb in embeddings])
            else:
                self._use_transformer = False

        if not self._use_transformer:
            self.vectors, self._vectorizer = _build_fallback_vectors(feedbacks)

    def load_precomputed(
        self,
        feedbacks: list[dict[str, Any]],
        vectors: np.ndarray,
        use_transformer: bool = True,
    ) -> None:
        """Rebuild index from pre-computed vectors (e.g. loaded from DB).

        Parameters
        ----------
        feedbacks : list[dict]
            Feedback records matching the vectors row-by-row.
        vectors : np.ndarray, shape (n_feedbacks, dim)
            Pre-computed embedding vectors aligned with feedbacks.
        use_transformer : bool
            Whether the vectors came from a transformer model.
        """
        self.feedbacks = list(feedbacks)
        self.vectors = np.asarray(vectors, dtype=np.float32)
        self._use_transformer = use_transformer
        self._vectorizer = None

    def _embed_query(self, query: str) -> np.ndarray:
        """Embed a search query."""
        if self._use_transformer:
            emb = embed_text(query)
            if emb is not None:
                return emb
        # Fallback
        if self._vectorizer is not None:
            return self._vectorizer.transform(query)
        # Last resort: build from current feedbacks
        _, vec = _build_fallback_vectors(self.feedbacks)
        return vec.transform(query)

    def search(
        self,
        query: str,
        top_k: int = 10,
        min_score: float = 0.0,
        filter_brand: str | None = None,
        filter_source: str | None = None,
        filter_category: str | None = None,
    ) -> list[dict[str, Any]]:
        """Semantic search over indexed feedbacks.

        Parameters
        ----------
        query : str
            Natural language query, e.g. "giao hàng chậm"
        top_k : int
            Max number of results
        min_score : float
            Minimum similarity score (0-1)
        filter_brand, filter_source, filter_category : str, optional
            Metadata filters
        """
        if self.vectors is None or len(self.feedbacks) == 0:
            return []

        query_vec = self._embed_query(query)
        query_vec = _l2_normalize(query_vec)

        # Compute all similarities (vectorized)
        similarities = self.vectors @ query_vec

        # Get top-k indices
        if top_k >= len(similarities):
            top_indices = list(range(len(similarities)))
        else:
            # Partial argsort for top-k
            top_indices = np.argpartition(-similarities, top_k)[:top_k]

        # Build results with metadata filtering
        results: list[dict[str, Any]] = []
        for idx in top_indices:
            score = float(similarities[idx])
            if score < min_score:
                continue
            item = self.feedbacks[idx]

            # Apply filters
            if filter_brand and item.get("brand") != filter_brand:
                continue
            if filter_source and item.get("source") != filter_source:
                continue
            if filter_category and item.get("product_category") != filter_category:
                continue

            results.append({
                "feedback_id": item.get("feedback_id"),
                "text": feedback_text(item)[:300],
                "source": item.get("source"),
                "brand": item.get("brand"),
                "product_category": item.get("product_category"),
                "sentiment": item.get("sentiment"),
                "topics": item.get("topics", []),
                "similarity_score": round(score, 4),
                "original_index": int(idx),
            })

        results.sort(key=lambda r: -r["similarity_score"])
        return results[:top_k]

    def find_similar(
        self, feedback_id: str, top_k: int = 10, min_score: float = 0.6
    ) -> list[dict[str, Any]]:
        """Find feedbacks similar to a given feedback_id."""
        # Find the reference feedback
        ref_idx = None
        ref_text = None
        for i, item in enumerate(self.feedbacks):
            if item.get("feedback_id") == feedback_id:
                ref_idx = i
                ref_text = feedback_text(item)
                break

        if ref_text is None:
            return []

        results = self.search(ref_text, top_k=top_k + 1, min_score=min_score)
        # Exclude self
        return [r for r in results if r["feedback_id"] != feedback_id][:top_k]


# ---------------------------------------------------------------------------
# Cross-source entity resolution
# ---------------------------------------------------------------------------

def resolve_cross_source_entities(
    feedbacks: list[dict[str, Any]],
    similarity_threshold: float = 0.7,
    time_window_hours: int = 48,
) -> list[dict[str, Any]]:
    """Link feedbacks that likely refer to the same customer/incident across sources.

    Uses text similarity + temporal proximity + optional metadata match
    to detect cross-source duplicates.

    Returns list of linked groups where each group has items from different sources.
    """
    if len(feedbacks) < 2:
        return []

    # Build index
    index = SemanticIndex()
    index.index_feedbacks(feedbacks)

    # Group by time windows
    from datetime import datetime, timedelta

    groups: list[list[int]] = []
    used: set[int] = set()

    for i, item in enumerate(feedbacks):
        if i in used:
            continue

        fid = item.get("feedback_id", "")
        ts_str = item.get("timestamp", "")
        source = item.get("source", "")

        # Parse timestamp
        try:
            ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        except (ValueError, TypeError):
            continue

        # Find similar items
        text = feedback_text(item)
        if not text:
            continue

        similar = index.search(text, top_k=20, min_score=similarity_threshold)

        linked_group: list[int] = [i]
        for sim in similar:
            sim_idx = sim["original_index"]
            if sim_idx in used or sim_idx == i:
                continue

            sim_item = feedbacks[sim_idx]
            sim_source = sim_item.get("source", "")
            sim_ts_str = sim_item.get("timestamp", "")

            # Must be from different sources
            if sim_source == source:
                continue

            # Temporal proximity check
            try:
                sim_ts = datetime.fromisoformat(sim_ts_str.replace("Z", "+00:00"))
                if abs((ts - sim_ts).total_seconds()) > time_window_hours * 3600:
                    continue
            except (ValueError, TypeError):
                pass

            linked_group.append(sim_idx)

        if len(linked_group) > 1:
            groups.append(linked_group)
            used.update(linked_group)
        else:
            used.add(i)

    # Format results
    results = []
    for group_indices in groups:
        items = [feedbacks[i] for i in group_indices]
        sources = list({item.get("source") for item in items})
        results.append({
            "linked_feedback_ids": [item.get("feedback_id") for item in items],
            "sources_linked": sources,
            "source_count": len(sources),
            "items": [
                {
                    "feedback_id": item.get("feedback_id"),
                    "source": item.get("source"),
                    "text_preview": feedback_text(item)[:150],
                    "timestamp": item.get("timestamp"),
                }
                for item in items
            ],
            "confidence": round(
                min(0.95, 0.5 + 0.15 * (len(sources) - 1)), 2
            ),
        })

    return results


# ---------------------------------------------------------------------------
# Unsupervised topic discovery
# ---------------------------------------------------------------------------

def discover_topics(
    feedbacks: list[dict[str, Any]],
    min_cluster_size: int = 5,
    random_state: int = 42,
) -> dict[str, Any]:
    """Discover emerging topics via UMAP + HDBSCAN clustering.

    Returns clusters not covered by the existing taxonomy.

    Falls back gracefully when UMAP/HDBSCAN are not available.
    """
    texts = [feedback_text(f) for f in feedbacks]
    texts = [t for t in texts if t and len(t) > 10]
    if len(texts) < min_cluster_size:
        return {"clusters": [], "method": "insufficient_data", "total_analyzed": len(texts)}

    # Get embeddings
    embeddings = embed_texts(texts)
    valid_embeddings: list[np.ndarray] = []
    valid_texts: list[str] = []
    for emb, txt in zip(embeddings, texts):
        if emb is not None:
            valid_embeddings.append(emb)
            valid_texts.append(txt)

    if len(valid_embeddings) < min_cluster_size:
        return {
            "clusters": [],
            "method": "fallback_pairwise",
            "total_analyzed": len(valid_texts),
            "note": f"Cần ít nhất {min_cluster_size} feedbacks để phân cụm",
        }

    embeddings_matrix = np.array(valid_embeddings)

    # Try UMAP + HDBSCAN
    try:
        import umap
        import hdbscan

        # Reduce dimensionality for clustering
        n_components = min(5, embeddings_matrix.shape[0] // 2, embeddings_matrix.shape[1] // 10)
        if n_components < 2:
            n_components = 2
        reducer = umap.UMAP(
            n_components=n_components,
            n_neighbors=min(15, len(valid_embeddings) - 1),
            min_dist=0.1,
            metric="cosine",
            random_state=random_state,
        )
        reduced = reducer.fit_transform(embeddings_matrix)

        # Cluster
        clusterer = hdbscan.HDBSCAN(
            min_cluster_size=min_cluster_size,
            min_samples=2,
            metric="euclidean",
        )
        labels = clusterer.fit_predict(reduced)

        # Build cluster summaries
        clusters = _build_cluster_summaries(labels, valid_texts, reduced)
        noise_count = int(np.sum(labels == -1))

        return {
            "clusters": clusters,
            "method": "umap_hdbscan",
            "total_analyzed": len(valid_texts),
            "n_clusters": len(clusters),
            "n_noise": noise_count,
            "dimensions": {"original": int(embeddings_matrix.shape[1]), "reduced": n_components},
        }

    except ImportError:
        # Fallback: simple keyword-based clustering
        return _fallback_keyword_clusters(valid_texts, min_cluster_size)


def _build_cluster_summaries(
    labels: np.ndarray,
    texts: list[str],
    reduced_coords: np.ndarray,
) -> list[dict[str, Any]]:
    """Build human-readable cluster summaries."""
    clusters = []
    unique_labels = sorted(set(labels))
    for label in unique_labels:
        if label == -1:
            continue  # noise

        mask = labels == label
        cluster_texts = [texts[i] for i in range(len(texts)) if mask[i]]
        cluster_coords = reduced_coords[mask]

        # Extract distinctive keywords
        keywords = _extract_cluster_keywords(cluster_texts)

        # Representative samples (closest to centroid)
        centroid = cluster_coords.mean(axis=0)
        distances = np.linalg.norm(cluster_coords - centroid, axis=1)
        closest_indices = np.argsort(distances)[:3]

        cluster_indices = [i for i in range(len(texts)) if mask[i]]
        samples = [cluster_texts[min(idx, len(cluster_texts) - 1)] for idx in closest_indices]

        clusters.append({
            "cluster_id": int(label),
            "size": int(mask.sum()),
            "suggested_topic": keywords[0] if keywords else "unknown",
            "keywords": keywords[:10],
            "sample_texts": samples[:3],
            "coherence_score": round(float(1.0 / (1.0 + np.std(distances))), 3),
        })

    clusters.sort(key=lambda c: -c["size"])
    return clusters


def _extract_cluster_keywords(texts: list[str], top_n: int = 10) -> list[str]:
    """Extract distinctive keywords from a cluster of texts."""
    import re
    from collections import Counter

    # All cluster vocabulary
    cluster_counter: Counter[str] = Counter()
    for text in texts:
        tokens = set(re.findall(r'[a-zà-ỹ]+', text.lower()))
        cluster_counter.update(t for t in tokens if len(t) > 2)

    # Simple TF (within-cluster frequency)
    return [word for word, _ in cluster_counter.most_common(top_n)]


def _fallback_keyword_clusters(
    texts: list[str], min_size: int
) -> dict[str, Any]:
    """Fallback clustering using keyword overlap when UMAP/HDBSCAN unavailable."""
    import re
    from collections import Counter

    # Extract bigrams as features
    all_bigrams: Counter[str] = Counter()
    doc_bigrams: list[set[str]] = []
    for text in texts:
        words = re.findall(r'[a-zà-ỹ]+', text.lower())
        bigrams = {f"{words[i]}_{words[i+1]}" for i in range(len(words) - 1)}
        doc_bigrams.append(bigrams)
        all_bigrams.update(bigrams)

    # Use frequent bigrams as cluster seeds (top 20)
    seed_bigrams = [bg for bg, _ in all_bigrams.most_common(20) if all_bigrams[bg] >= min_size]

    clusters: dict[str, list[int]] = defaultdict(list)
    assigned: set[int] = set()

    for bg in seed_bigrams:
        for i, doc_bg in enumerate(doc_bigrams):
            if i in assigned:
                continue
            if bg in doc_bg:
                clusters[bg].append(i)
                assigned.add(i)

    # Format output
    cluster_list = []
    for i, (seed, indices) in enumerate(
        sorted(clusters.items(), key=lambda x: -len(x[1]))
    ):
        if len(indices) < min_size:
            continue
        cluster_texts = [texts[idx] for idx in indices]
        keywords = _extract_cluster_keywords(cluster_texts)
        cluster_list.append({
            "cluster_id": i,
            "size": len(indices),
            "suggested_topic": seed.replace("_", " "),
            "keywords": keywords[:10],
            "sample_texts": cluster_texts[:3],
            "coherence_score": round(len(indices) / max(all_bigrams[seed], 1), 3),
        })

    return {
        "clusters": cluster_list,
        "method": "fallback_bigram",
        "total_analyzed": len(texts),
        "n_clusters": len(cluster_list),
        "n_noise": len(texts) - sum(c["size"] for c in cluster_list),
        "note": "UMAP+HDBSCAN không khả dụng, sử dụng bigram clustering",
    }


# ---------------------------------------------------------------------------
# Convenience functions
# ---------------------------------------------------------------------------

def build_search_index(feedbacks: list[dict[str, Any]]) -> SemanticIndex:
    """Build a semantic search index from feedbacks."""
    index = SemanticIndex()
    index.index_feedbacks(feedbacks)
    return index


def search_across_feedbacks(
    query: str,
    index: SemanticIndex,
    top_k: int = 10,
    **filters: Any,
) -> list[dict[str, Any]]:
    """Search feedbacks semantically with filters."""
    return index.search(query, top_k=top_k, **filters)


# ---------------------------------------------------------------------------
# CLI demo
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from agents.common import load_demo_feedbacks, configure_stdout_utf8

    configure_stdout_utf8()
    feedbacks = load_demo_feedbacks(limit=80)
    print(f"Loaded {len(feedbacks)} feedbacks")
    print(f"Sentence-transformers available: {embeddings_available()}")

    # Build index
    index = SemanticIndex()
    index.index_feedbacks(feedbacks)
    print(f"Index built: {index.size} vectors, dim={index.dimension}")

    # Search demo
    queries = ["giao hàng chậm trễ", "sản phẩm chất lượng tốt", "nhân viên thái độ kém"]
    for q in queries:
        results = index.search(q, top_k=3)
        print(f"\n--- Query: '{q}' ---")
        for r in results:
            print(f"  [{r['similarity_score']:.3f}] {r['text'][:100]}...")

    # Similar feedback demo
    if feedbacks:
        sample_id = feedbacks[0].get("feedback_id", "")
        similar = index.find_similar(sample_id, top_k=3)
        print(f"\n--- Similar to {sample_id} ---")
        for r in similar:
            print(f"  [{r['similarity_score']:.3f}] {r['text'][:100]}...")

    # Topic discovery
    print("\n--- Topic Discovery ---")
    discovered = discover_topics(feedbacks, min_cluster_size=4)
    print(f"Method: {discovered['method']}")
    print(f"Clusters: {discovered.get('n_clusters', 0)}")
    for c in discovered.get("clusters", [])[:5]:
        print(f"  Cluster {c['cluster_id']}: {c['suggested_topic']} (size={c['size']}, coherence={c['coherence_score']})")

    # Cross-source entity resolution
    print("\n--- Cross-source Entity Resolution ---")
    linked = resolve_cross_source_entities(feedbacks)
    print(f"Linked groups: {len(linked)}")
    for g in linked[:3]:
        print(f"  Sources: {g['sources_linked']}, IDs: {g['linked_feedback_ids']}")
