"""Offline tests for embedding input formats and the model wrapper (no download)."""

import sys
import types

import pytest

from insurance_bot.index.embeddings import (
    DEFAULT_MODEL_ID,
    SentenceTransformerEmbedder,
    format_passage,
    format_query,
    to_pgvector,
)


def test_e5_prefixes():
    assert format_query("  Wer zählt als\\n naher Angehöriger? ".replace("\\n", "\n")) == (
        "query: Wer zählt als naher Angehöriger?"
    )
    assert format_passage("Pflegezeit", "## Wer sind nahe Angehörige?\n\n- Eltern") == (
        "passage: Pflegezeit\n## Wer sind nahe Angehörige?\n\n- Eltern"
    )
    assert format_passage("", "Text") == "passage: Text"


def test_pgvector_literal():
    assert to_pgvector([0.5, -1, 2.25]) == "[0.5,-1.0,2.25]"
    with pytest.raises(ValueError):
        to_pgvector([])


class FakeArray(list):
    def tolist(self):
        return list(self)


class FakeSentenceTransformer:
    instances = []

    def __init__(self, model_id, device=None):
        self.model_id, self.device, self.calls = model_id, device, []
        FakeSentenceTransformer.instances.append(self)

    def get_sentence_embedding_dimension(self):
        return 3

    def encode(self, texts, **kwargs):
        self.calls.append((texts, kwargs))
        return [FakeArray([1.0, 0.0, 0.0]) for _ in texts]


@pytest.fixture
def fake_sentence_transformers(monkeypatch):
    module = types.ModuleType("sentence_transformers")
    module.SentenceTransformer = FakeSentenceTransformer
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    FakeSentenceTransformer.instances.clear()
    return FakeSentenceTransformer


def test_wrapper_uses_cpu_prefixes_and_normalization(fake_sentence_transformers):
    embedder = SentenceTransformerEmbedder()
    assert embedder.model_id == DEFAULT_MODEL_ID and embedder.dimensions == 384

    assert embedder.embed_query("Wer zählt?") == [1.0, 0.0, 0.0]
    assert embedder.embed_passages(["passage: a", "passage: b"]) == [[1.0, 0.0, 0.0]] * 2

    [model] = fake_sentence_transformers.instances  # loaded once, lazily
    assert model.device == "cpu"
    (query_texts, query_kwargs), (passage_texts, passage_kwargs) = model.calls
    assert query_texts == ["query: Wer zählt?"]
    assert passage_texts == ["passage: a", "passage: b"]
    assert query_kwargs["normalize_embeddings"] and passage_kwargs["normalize_embeddings"]
    assert embedder.dimensions == 3  # taken from the loaded model


def test_missing_library_explains_the_install(monkeypatch):
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    with pytest.raises(RuntimeError, match=r'pip install -e "\.\[embeddings\]"'):
        SentenceTransformerEmbedder().embed_query("x")
