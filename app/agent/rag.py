"""Small RAG index over hospitals and doctors: embeddings with a keyword fallback."""
import logging
import math
import os
import re
from langchain_openai import OpenAIEmbeddings
from sqlalchemy import select
from ..models import Doctor, Hospital

log = logging.getLogger("uvicorn.error")
_cache: dict[str, list[float]] = {}  # text -> vector, so only changed rows are re-embedded


def documents(db) -> list[str]:
    docs = [f"Hospital {h.name} in {h.area}. Address: {h.address}. Phone: {h.phone}. "
            f"Facilities: {', '.join(h.features or [])}. {h.about or ''}" for h in db.scalars(select(Hospital))]
    docs += [f"{d.name}, {d.specialty} doctor at {d.hospital.name}, {d.experience_years} years, fee ₹{d.fee}."
             for d in db.scalars(select(Doctor))]
    return docs


def cosine(a, b) -> float:
    return sum(x * y for x, y in zip(a, b)) / (math.hypot(*a) * math.hypot(*b) or 1)


async def retrieve(db, query: str, k: int = 4) -> list[str]:
    docs = documents(db)
    try:
        embedder = OpenAIEmbeddings(
            model=os.getenv("LLM_EMBED_MODEL", "text-embedding-3-small"), api_key=os.getenv("LLM_API_KEY"),
            base_url=os.getenv("LLM_BASE_URL") or None, timeout=15)
        missing = [d for d in docs if d not in _cache]
        if missing:
            _cache.update(zip(missing, await embedder.aembed_documents(missing)))
        vector = await embedder.aembed_query(query)
        return sorted(docs, key=lambda d: cosine(vector, _cache[d]), reverse=True)[:k]
    except Exception as error:
        log.warning("Embeddings unavailable, using keyword search: %r", error)
        words = set(re.findall(r"\w{3,}", query.lower()))
        return sorted(docs, key=lambda d: len(words & set(re.findall(r"\w{3,}", d.lower()))), reverse=True)[:k]
