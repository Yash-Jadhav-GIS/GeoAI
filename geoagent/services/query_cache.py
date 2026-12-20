"""Per-principal translation cache reproducing app.py's 200-entry cache (Phase 1).

Only translator outputs are cached — never query results — matching the
existing UI behavior. Key includes layer revision so a new upload cannot reuse
stale translations.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Tuple

Scope = Tuple[str, str, int]
CacheKey = Tuple[str, str]

_MAX_ENTRIES = 200
_caches: Dict[Scope, Dict[CacheKey, Any]] = {}


def _normalize(value: str) -> str:
    return (value or "").strip().lower()


def cached_translation(
    *,
    principal_id: str,
    layer_id: str,
    revision: int,
    kind: str,
    query: str,
    translator: Callable[..., Any],
    translator_args: Tuple[Any, ...] = (),
) -> Any:
    """Return a cached translator result, or compute and cache it."""
    scope: Scope = (principal_id, layer_id, int(revision))
    cache = _caches.setdefault(scope, {})
    key: CacheKey = (kind, _normalize(query))
    if key in cache:
        return cache[key]
    result = translator(query, *translator_args)
    if result:
        if len(cache) >= _MAX_ENTRIES:
            cache.clear()
        cache[key] = result
    return result


def invalidate(*, principal_id: str, layer_id: str) -> None:
    """Drop all translation entries for one layer."""
    for scope in [s for s in _caches if s[0] == principal_id and s[1] == layer_id]:
        _caches.pop(scope, None)


def clear() -> None:
    """Test/operator hook; never required for correctness."""
    _caches.clear()


def stats() -> Dict[str, int]:
    return {"scopes": len(_caches), "entries": sum(len(c) for c in _caches.values())}
