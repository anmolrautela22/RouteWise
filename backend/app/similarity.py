"""Near-duplicate prompt cache using local TF-IDF cosine similarity.

Exact-prompt caching misses the common case where the same question is
asked again with the words shuffled or a filler word added. This cache
keeps recent prompt/answer pairs per project and tier, and serves a
stored answer when a new prompt is similar enough to a stored one.

It is deliberately simple and local: token counts, inverse document
frequency over the prompts currently held for that project and tier, and
cosine similarity. No embeddings service, no extra dependency, and no
prompt ever leaves the gateway. Memory is bounded: the oldest entries
are evicted once the configured cap is reached.

Similarity is scoped by project and tier (or pinned model), so an answer
cached for one project or tier is never served to another.
"""
import math
import re
import threading
from collections import Counter, OrderedDict

_TOKEN = re.compile(r"[a-z0-9]+")


def tokenize(text):
    return _TOKEN.findall((text or "").lower())


class SimilarityCache:
    def __init__(self, max_entries=500):
        self.max_entries = max(1, max_entries)
        # (project_id, scope, prompt) -> entry, oldest first.
        self._entries = OrderedDict()
        self._lock = threading.Lock()

    def clear(self):
        with self._lock:
            self._entries.clear()

    def __len__(self):
        with self._lock:
            return len(self._entries)

    def store(self, project_id, scope, prompt, payload):
        tokens = Counter(tokenize(prompt))
        if not tokens:
            return
        key = (project_id, scope, prompt)
        with self._lock:
            self._entries.pop(key, None)
            self._entries[key] = {
                "project_id": project_id,
                "scope": scope,
                "prompt": prompt,
                "tokens": tokens,
                "payload": payload,
            }
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def find(self, project_id, scope, prompt, threshold):
        """Return (payload, similarity) for the best match, or None."""
        query = Counter(tokenize(prompt))
        if not query:
            return None
        with self._lock:
            entries = [entry for entry in self._entries.values()
                       if entry["project_id"] == project_id
                       and entry["scope"] == scope]
        if not entries:
            return None
        # Inverse document frequency across this scope's stored prompts
        # plus the query itself, so common words count for less.
        documents = [entry["tokens"] for entry in entries] + [query]
        doc_count = len(documents)
        idf = {}
        for tokens in documents:
            for term in tokens:
                idf[term] = idf.get(term, 0) + 1
        idf = {term: math.log((1 + doc_count) / (1 + count)) + 1.0
               for term, count in idf.items()}

        def vector(tokens):
            total = sum(tokens.values())
            return {term: (count / total) * idf[term]
                    for term, count in tokens.items()}

        query_vector = vector(query)
        query_norm = math.sqrt(sum(v * v for v in query_vector.values()))
        if query_norm == 0:
            return None
        best, best_score = None, 0.0
        for entry in entries:
            if entry["prompt"] == prompt:
                continue  # exact cache owns identical prompts
            doc_vector = vector(entry["tokens"])
            doc_norm = math.sqrt(sum(v * v for v in doc_vector.values()))
            if doc_norm == 0:
                continue
            dot = sum(value * doc_vector.get(term, 0.0)
                      for term, value in query_vector.items())
            score = dot / (query_norm * doc_norm)
            if score > best_score:
                best, best_score = entry, score
        if best is not None and best_score >= threshold:
            return best["payload"], best_score
        return None


similarity_cache = SimilarityCache()
