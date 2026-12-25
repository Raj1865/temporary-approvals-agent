"""Hybrid search over messages and rules (Qdrant).

Combines embeddings and BM25. Texts that the user may not read are filtered out before the search.
"""
import re
import threading
import uuid
import zlib
from collections import Counter
from contextlib import contextmanager

from langchain_core.documents import Document
from langchain_ollama import OllamaEmbeddings
from langchain_qdrant import QdrantVectorStore, RetrievalMode, SparseEmbeddings, SparseVector
from langchain_text_splitters import RecursiveCharacterTextSplitter
from qdrant_client import QdrantClient, models

from . import company, settings
from .ai import AIProblem, plain_errors
from .systems import day

COLLECTION, VECTOR_SIZE = "texts", 768
MESSAGE, RULE = "message", "rule"
# Stop words.
COMMON = set("""a about after again all also an and any are as at be because been before being both but by can could did do does
doing down during each few for from further get got had has have having he her here him his how i if in into is it its itself just
may me more most my no nor not now of off on once only or other our out over own please same she should so some such than that the
their them then there these they this those through to too under until up us very was we were what when where which while who why
will with would you your yours""".split())
HOW = {"both": RetrievalMode.HYBRID, "meaning": RetrievalMode.DENSE, "words": RetrievalMode.SPARSE}


class Meaning(OllamaEmbeddings):
    """Embedding model with task prefixes."""

    def embed_documents(self, texts):
        return super().embed_documents([f"search_document: {text}" for text in texts])

    def embed_query(self, text):
        return super().embed_documents([f"search_query: {text}"])[0]


class Words(SparseEmbeddings):
    """BM25 sparse vectors."""
    usual_length = 25

    def _count(self, text):
        words = (word for word in re.findall(r"[a-z0-9]+", text.lower()) if word not in COMMON)
        return Counter(zlib.crc32(re.sub(r"(?<=..[^s])s$", "", word).encode()) for word in words)     # simple plural stemming

    def embed_documents(self, texts):
        vectors = []
        for count in map(self._count, texts):
            long = 0.25 + 0.75 * count.total() / self.usual_length
            vectors.append(SparseVector(indices=list(count), values=[n * 2.2 / (n + 1.2 * long) for n in count.values()]))
        return vectors

    def embed_query(self, text):
        count = self._count(text)
        return SparseVector(indices=list(count), values=[1.0] * len(count))


def library():
    """Return messages and rules as LangChain documents. Long texts are split into overlapping chunks."""
    texts = [Document(f"{m.subject}\n{m.text}", metadata={
        "id": m.id, "kind": MESSAGE, "title": m.subject, "where": f"{m.sender} wrote this to {m.to} on {day(m.date)}, {m.source}",
        "date": m.date.isoformat(), "readers": company.readers(m)}) for m in company.messages()[0]]
    texts += [Document(f"{r.title}\n{r.text}", metadata={
        "id": r.id, "kind": RULE, "title": r.title, "where": "Company rules and contracts",
        "readers": [company.EVERYONE]}) for r in company.rules()]
    return RecursiveCharacterTextSplitter(chunk_size=2000, chunk_overlap=200).split_documents(texts)


class Search:
    """Search index. Open it with open_search()."""

    def __init__(self, client):
        self.client = client
        if not client.collection_exists(COLLECTION):
            client.create_collection(
                COLLECTION, vectors_config=models.VectorParams(size=VECTOR_SIZE, distance=models.Distance.COSINE),
                sparse_vectors_config={"words": models.SparseVectorParams(modifier=models.Modifier.IDF)})
        # Embeddings run on the CPU to keep the GPU free.
        meaning = Meaning(model=settings.SEARCH_MODEL, base_url=settings.OLLAMA_URL, num_gpu=0)
        self._stores = {how: QdrantVectorStore(client, COLLECTION, embedding=meaning, sparse_embedding=Words(),
                                               sparse_vector_name="words", retrieval_mode=mode) for how, mode in HOW.items()}

    def update(self, texts, kinds):
        """Sync the index with the given texts."""
        wanted = {str(uuid.uuid5(uuid.NAMESPACE_OID, f"{settings.SEARCH_MODEL} {t.metadata} {t.page_content}")): t for t in texts}
        of_these_kinds = models.Filter(must=[_is("kind", kinds)])
        with _lock:
            there, _ = self.client.scroll(COLLECTION, of_these_kinds, limit=1_000_000, with_payload=False)
            there = {point.id for point in there}
            if new := [id for id in wanted if id not in there]:
                with plain_errors():
                    self._stores["both"].add_documents([wanted[id] for id in new], ids=new)
            if gone := list(there - wanted.keys()):
                self.client.delete(COLLECTION, models.PointIdsList(points=gone))
        return len(new)

    def find(self, question, kinds, count=5, since=None, reader=None, leave_out=(), how="both"):
        """Return the best matches that the reader may see."""
        only = [_is("kind", kinds)]
        if since:
            only.append(models.FieldCondition(key="metadata.date", range=models.DatetimeRange(gte=since)))
        if reader:
            only.append(_is("readers", [reader, company.EVERYONE]))
        never = [_is("id", list(leave_out))] if leave_out else None
        with _lock, plain_errors():
            # Fetch more results than needed for a better merge.
            found = self._stores[how].similarity_search(question, k=max(20, 3 * count), filter=models.Filter(must=only, must_not=never))
        best = {}
        for text in found:                      # count chunks of the same text once
            best.setdefault(text.metadata["id"], text)
        return list(best.values())[:count]


def _is(name, values):
    return models.FieldCondition(key=f"metadata.{name}", match=models.MatchAny(any=list(values)))


# Qdrant locks the folder, so all callers share one connection.
_lock, _shared = threading.RLock(), {}


@contextmanager
def open_search():
    folder = settings.here().workspace / "search"
    with _lock:
        if folder not in _shared:
            try:
                _shared[folder] = {"client": QdrantClient(path=str(folder), force_disable_check_same_thread=True), "users": 0}
            except RuntimeError:
                raise AIProblem("The search is in use by another window of this agent. Close it, then try again.") from None
        shared = _shared[folder]
        shared["users"] += 1
        search = Search(shared["client"])
    try:
        yield search
    finally:
        with _lock:
            shared["users"] -= 1
            if not shared["users"]:
                _shared.pop(folder)["client"].close()
