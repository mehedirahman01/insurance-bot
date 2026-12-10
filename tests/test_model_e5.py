"""Checks with the real multilingual-e5-small model (downloads ~470 MB once).

Skipped unless RUN_MODEL_TESTS=1, so default test runs stay offline:

    RUN_MODEL_TESTS=1 python -m pytest -m model
"""

import math
import os

import pytest

from insurance_bot.index.embeddings import SentenceTransformerEmbedder, format_passage

pytestmark = [
    pytest.mark.model,
    pytest.mark.skipif(os.environ.get("RUN_MODEL_TESTS") != "1", reason="set RUN_MODEL_TESTS=1"),
]


@pytest.fixture(scope="module")
def embedder():
    pytest.importorskip("sentence_transformers")
    return SentenceTransformerEmbedder()


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b))


def test_vectors_have_384_dimensions_and_unit_length(embedder):
    vector = embedder.embed_query("Pflegezeit")
    assert len(vector) == 384 == embedder.dimensions
    assert math.isclose(math.sqrt(sum(v * v for v in vector)), 1.0, rel_tol=1e-3)


def test_english_question_finds_german_passage(embedder):
    relatives, dentures = embedder.embed_passages([
        format_passage("Pflegezeit", "## Wer sind nahe Angehörige?\n\nGroßeltern, Eltern, Geschwister, Kinder"),
        format_passage("Zahnersatz", "## Festzuschuss\n\nDie TK zahlt einen Zuschuss für Kronen und Brücken."),
    ])
    question = embedder.embed_query("Who counts as a close relative for care leave?")
    assert cosine(question, relatives) > cosine(question, dentures)
