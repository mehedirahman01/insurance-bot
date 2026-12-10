"""Turning text into vectors with a multilingual embedding model.

Model: ``intfloat/multilingual-e5-small``
  - 384-dimensional vectors, about 118 million parameters (~470 MB download).
  - Trained for retrieval in ~100 languages, including German and English,
    so a German passage can be found with an English question.
  - Small enough to run on a laptop CPU for a few thousand passages.
  - Expects prefixes: ``"query: "`` for questions and ``"passage: "`` for
    texts being searched. Vectors are L2-normalized, so cosine distance works.

The model is only downloaded and loaded when ``SentenceTransformerEmbedder``
is first used, so importing this module needs no model and no network.
"""

from collections.abc import Sequence
from typing import Protocol

DEFAULT_MODEL_ID = "intfloat/multilingual-e5-small"
DEFAULT_DIMENSIONS = 384


class Embedder(Protocol):
    """Anything that turns queries and passages into vectors."""

    model_id: str
    dimensions: int

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        """Embeds passage texts (already formatted with ``format_passage``)."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """Embeds one search query (raw user text)."""
        ...


def format_passage(title: str, text: str) -> str:
    """Builds the E5 input for a passage: the page title, then the passage text.

    Args:
        title: Document title, e.g. ``"Pflegezeit"``.
        text: Passage text, starting with its heading.

    Returns:
        ``"passage: Pflegezeit\\n## Wer sind ..."``
    """
    title = title.strip()
    return f"passage: {title}\n{text.strip()}" if title else f"passage: {text.strip()}"


def format_query(text: str) -> str:
    """Builds the E5 input for a search query.

    Args:
        text: The user's question.

    Returns:
        ``"query: <question>"``
    """
    return f"query: {' '.join(text.split())}"


def to_pgvector(values: Sequence[float]) -> str:
    """Formats a vector as a pgvector text literal.

    Args:
        values: Vector components.

    Returns:
        Text like ``"[0.1,-0.2,0.3]"`` that PostgreSQL can cast to ``vector``.

    Raises:
        ValueError: If the vector is empty.
    """
    if not values:
        raise ValueError("cannot store an empty vector")
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


class SentenceTransformerEmbedder:
    """E5 embeddings computed locally with sentence-transformers on CPU.

    Args:
        model_id: Hugging Face model ID.
        batch_size: Passages per forward pass.
    """

    def __init__(self, model_id: str = DEFAULT_MODEL_ID, batch_size: int = 16):
        self.model_id = model_id
        self.batch_size = batch_size
        self._model = None
        self.dimensions = DEFAULT_DIMENSIONS if model_id == DEFAULT_MODEL_ID else 0

    def _load(self):
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError:
                raise RuntimeError(
                    "sentence-transformers is not installed. Run: "
                    'python -m pip install -e ".[embeddings]"'
                ) from None
            self._model = SentenceTransformer(self.model_id, device="cpu")
            # Newer sentence-transformers renamed the method; support both.
            get_dimension = getattr(self._model, "get_embedding_dimension", None) \
                or self._model.get_sentence_embedding_dimension
            self.dimensions = get_dimension()
        return self._model

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        """Embeds already formatted passage texts.

        Args:
            texts: Outputs of ``format_passage``.

        Returns:
            One normalized vector per text.
        """
        vectors = self._load().encode(
            list(texts), batch_size=self.batch_size, normalize_embeddings=True,
            show_progress_bar=False, convert_to_numpy=True,
        )
        return [vector.tolist() for vector in vectors]

    def embed_query(self, text: str) -> list[float]:
        """Embeds one query, adding the ``"query: "`` prefix.

        Args:
            text: The user's question.

        Returns:
            A normalized vector.
        """
        vector = self._load().encode(
            [format_query(text)], normalize_embeddings=True, show_progress_bar=False,
            convert_to_numpy=True,
        )[0]
        return vector.tolist()
