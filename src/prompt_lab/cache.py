"""Disk cache of model responses keyed by the hash of the request.

Only the request content that defines the answer is hashed (model, system, messages, sampling
parameters). Credentials are never part of the key or of the stored file.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from pathlib import Path

from prompt_lab.models import LLMRequest, LLMResponse
from prompt_lab.providers.base import Provider


def request_key(provider: Provider, request: LLMRequest) -> str:
    payload: dict[str, object] = {
        "provider": provider.name,
        "model": provider.model,
        "system": request.system,
        "messages": [m.model_dump() for m in request.messages],
        "temperature": request.temperature,
        "max_tokens": request.max_tokens,
    }
    extra = getattr(provider, "cache_extra", None)
    if extra is not None:  # the mock depends on request metadata, real models do not
        payload["extra"] = extra(request)
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class CachedProvider:
    """Wraps a provider: a repeated identical request is served from disk, for free."""

    def __init__(self, inner: Provider, cache_dir: Path) -> None:
        self.inner = inner
        self.name = inner.name
        self.model = inner.model
        self.dir = cache_dir
        self.hits = 0
        self.misses = 0
        self._lock = threading.Lock()

    def _path(self, key: str) -> Path:
        return self.dir / key[:2] / f"{key}.json"

    def complete(self, request: LLMRequest) -> LLMResponse:
        key = request_key(self.inner, request)
        path = self._path(key)
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                resp = LLMResponse.model_validate(data)
            except (ValueError, OSError):
                pass  # a corrupt cache entry is just a miss
            else:
                with self._lock:
                    self.hits += 1
                return resp
        resp = self.inner.complete(request)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(resp.model_dump_json())
        os.replace(tmp, path)  # atomic: parallel workers never see half-written files
        with self._lock:
            self.misses += 1
        return resp
