"""Embeddings: numbers that place texts with a similar meaning close together.

They find "Ինչո՞ւ են տերևները կանաչ" next to a note about chlorophyll, although no word is the
same. A second llama-server with a small model makes them. Without that server the search
still works, with words only.
"""

from __future__ import annotations

import httpx
import numpy as np

BATCH = 16


class Embedder:
    def __init__(self, base_url: str, model: str, query_prefix: str = "", passage_prefix: str = ""):
        self.base_url, self.model = base_url.rstrip("/"), model
        self.query_prefix, self.passage_prefix = query_prefix, passage_prefix  # the models were trained with them
        self._client = httpx.AsyncClient(timeout=60)

    async def is_ready(self) -> bool:
        try:
            return (await self._client.get(f"{self.base_url}/models", timeout=3)).status_code == 200
        except httpx.HTTPError:
            return False

    async def questions(self, texts: list[str]) -> list[np.ndarray]:
        """Empty when the server is off; the search then uses words only."""
        try:
            return list(await self._embed([self.query_prefix + t for t in texts if t.strip()]))
        except httpx.HTTPError:
            return []

    async def passages(self, texts: list[str]) -> np.ndarray:
        try:
            return await self._embed([self.passage_prefix + t for t in texts])
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 400:
                raise
        return np.vstack([await self._shortened(t) for t in texts])  # one text is too long for the model

    async def _shortened(self, text: str) -> np.ndarray:
        while True:
            try:
                return await self._embed([self.passage_prefix + text])
            except httpx.HTTPStatusError:
                if len(text) < 100:
                    raise
                text = text[: len(text) * 3 // 4]

    async def _embed(self, texts: list[str]) -> np.ndarray:
        reply = await self._client.post(f"{self.base_url}/embeddings", json={"model": self.model, "input": texts})
        reply.raise_for_status()
        rows = sorted(reply.json()["data"], key=lambda x: x["index"])
        vectors = np.array([x["embedding"] for x in rows], dtype=np.float32)
        return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)

    async def close(self) -> None:
        await self._client.aclose()
