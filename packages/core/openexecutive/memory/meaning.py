"""Match memory to a message by what it means, not only by shared words.

The facts block, the figures block and ``recall`` used to pick what bears on
a message by words in common, so "the house in December" missed a fact
called "Christmas house check-in". ``close_to`` scores each text against the
message with the same small embedding model the knowledge base already loads
(``knowledge.store._embedding_function``), so nothing new is downloaded or
paid for. A row counts as close at ``CLOSE_AT`` or above.

Each text's vector is kept in a small in-process cache keyed by its words,
so a turn embeds the message and only the rows it hasn't seen before. When
the model can't load or run, or ``MEMORY_MEANING_MATCH`` is off, ``close_to``
returns None and the callers keep matching by words alone: it never raises.
A turn waits only for its own few new rows: when the process hasn't seen
many of them yet (after a restart), they are embedded in the background and
that turn matches by words alone.
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import threading
from collections import OrderedDict
from collections.abc import Callable, Sequence
from typing import Any

logger = logging.getLogger(__name__)

# Cosine similarity at or above which a row is about the message. Picked on
# real memory rows: "the house in December" / "Christmas house check-in" is
# 0.69, "when do we launch" / "launch date" 0.71, unrelated pairs under 0.2.
CLOSE_AT = 0.42
# Vectors kept per process: well over any one company's facts, figures and
# notes, at 384 floats each (about 1.5 KB).
_CACHE_MAX = 4000
_TEXT_MAX = 600

# More rows unseen than this and they are embedded in the background
# (``_warm``) while the turn matches by words; a turn's own few new rows are
# embedded right away.
_COLD_MAX = 64
_WARM_BATCH = 64

_lock = threading.Lock()
# One embedding at a time, so callers that arrive together don't each embed
# the same rows.
_embed_lock = threading.Lock()
_warming = False
_cache: OrderedDict[str, list[float]] = OrderedDict()
# The embedder (texts -> vectors), set on first use; tests may replace it.
_embedder: Callable[[list[str]], Sequence[Sequence[float]]] | None = None
_failed = False


def enabled() -> bool:
    return os.environ.get("MEMORY_MEANING_MATCH", "true").strip().lower() not in {"0", "false", "no", "off"}


def _embed_fn() -> Callable[[list[str]], Sequence[Sequence[float]]] | None:
    global _embedder, _failed
    if _embedder is not None:
        return _embedder
    if _failed:
        return None
    try:
        from openexecutive.knowledge.store import _embedding_function

        _embedder = _embedding_function()
    except Exception:  # noqa: BLE001 - words alone still match
        _failed = True
        logger.warning("meaning: the embedding model couldn't load; matching by words only", exc_info=True)
        return None
    return _embedder


def _key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8"), usedforsecurity=False).hexdigest()


def _embed(fn: Callable[[list[str]], Sequence[Sequence[float]]], texts: list[str]) -> list[list[float]] | None:
    """Embed ``texts`` and keep them. One caller embeds at a time
    (``_embed_lock``), and texts another caller already embedded meanwhile
    are not embedded again. A failure (a model that can't be fetched on a
    host with no network) switches the process to words alone."""
    global _failed
    with _embed_lock:
        with _lock:
            fresh = {t: _cache[_key(t)] for t in texts if _key(t) in _cache}
        todo = [t for t in texts if t not in fresh]
        if todo:
            try:
                made = [[float(x) for x in v] for v in fn(todo)]
            except Exception:  # noqa: BLE001 - words alone still match
                _failed = True
                logger.warning("meaning: the embedding model failed; matching by words only", exc_info=True)
                return None
            fresh.update(zip(todo, made, strict=True))
            with _lock:
                for text, vec in zip(todo, made, strict=True):
                    _cache[_key(text)] = vec
                while len(_cache) > _CACHE_MAX:
                    _cache.popitem(last=False)
    return [fresh[t] for t in texts]


def _warm(fn: Callable[[list[str]], Sequence[Sequence[float]]], texts: list[str]) -> None:
    global _warming
    try:
        for i in range(0, len(texts), _WARM_BATCH):
            if _embed(fn, texts[i:i + _WARM_BATCH]) is None:
                return
    finally:
        with _lock:
            _warming = False


def _vectors(texts: list[str]) -> list[list[float]] | None:
    global _warming
    fn = _embed_fn()
    if fn is None or _failed:
        return None
    with _lock:
        missing = list(dict.fromkeys(t for t in texts if _key(t) not in _cache))
        # Many rows the process hasn't seen (its first turns after a
        # restart): they are embedded in the background, and this turn
        # matches by words alone rather than waiting for them.
        cold = len(missing) > _COLD_MAX
        start = cold and not _warming
        if start:
            _warming = True
    if cold:
        if start:
            threading.Thread(target=_warm, args=(fn, missing), daemon=True, name="meaning-warm").start()
        return None
    fresh = _embed(fn, missing) if missing else []
    if fresh is None:
        return None
    made = dict(zip(missing, fresh, strict=True))
    out = []
    with _lock:
        for t in texts:
            k = _key(t)
            vec = made.get(t) or _cache.get(k)
            if vec is None:  # pushed out by another caller's rows since: words alone this time
                return None
            if k in _cache:
                _cache.move_to_end(k)
            out.append(vec)
    return out


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def close_to(query: str, texts: Sequence[str]) -> list[float] | None:
    """How close each of ``texts`` is to ``query`` in meaning (cosine, -1 to
    1), in order; None when meaning can't be scored (off, no model, nothing
    to score, or any error)."""
    query = " ".join((query or "").split())[:_TEXT_MAX]
    if not enabled() or not query or not texts:
        return None
    try:
        clipped = [" ".join((t or "").split())[:_TEXT_MAX] or "-" for t in texts]
        vecs = _vectors([query, *clipped])
        if vecs is None:
            return None
        q = vecs[0]
        return [_cosine(q, v) for v in vecs[1:]]
    except Exception:  # noqa: BLE001 - words alone still match
        logger.warning("meaning: scoring failed; matching by words only", exc_info=True)
        return None


def reset_for_tests(embedder: Any = None) -> None:
    """Forget cached vectors and use ``embedder`` (None: load the model)."""
    global _embedder, _failed, _warming
    with _lock:
        _cache.clear()
        _warming = False
    _embedder = embedder
    _failed = False
