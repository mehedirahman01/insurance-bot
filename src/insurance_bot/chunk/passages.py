"""Pure, heading-aware chunking of extracted documents.

Extraction gives text like::

    # Pflegezeit
    ## Wer sind nahe Angehörige?
    Alle nahen Angehörigen haben wir im Folgenden aufgelistet.
    - Großeltern
    - Eltern

(with blank lines between blocks). This module turns each section into
one passage that starts with its heading, keeps a list together with the
sentence that introduces it, and splits only long sections, at paragraph
boundaries first. The same input always gives the same passages and IDs.
"""

import hashlib
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

DEFAULT_MAX_CHARS = 1200
HEADING_RE = re.compile(r"^(#{1,6}) +(.+?)\s*$")
LIST_LINE_RE = re.compile(r"^\s*(?:-|\d+\.) ")
SENTENCE_END_RE = re.compile(r"(?<=[.!?:])\s+(?=\S)")


@dataclass(frozen=True)
class Section:
    """A heading and the text blocks below it (until the next heading).

    Attributes:
        heading_path: Headings from the top level down to this one,
            e.g. ``("Pflegezeit", "Wer sind nahe Angehörige?")``.
        level: Markdown heading level (1 for ``#``), or 0 for text before
            the first heading.
        blocks: Paragraphs and lists, in page order.
    """

    heading_path: tuple[str, ...]
    level: int
    blocks: tuple[str, ...]

    @property
    def heading(self) -> str:
        """The section's own heading, or an empty string."""
        return self.heading_path[-1] if self.heading_path else ""

    @property
    def heading_line(self) -> str:
        """The heading as a Markdown line, e.g. ``"## Pflegezeit"``."""
        return f"{'#' * self.level} {self.heading}" if self.level else ""


def split_sections(text: str) -> list[Section]:
    """Splits extracted text into sections at Markdown headings.

    Sections with a heading but no text of their own (for example an
    ``##`` heading directly followed by ``###`` subsections) produce no
    section; their heading still appears in the children's ``heading_path``.

    Args:
        text: Extracted text with ``#`` headings and blank lines between blocks.

    Returns:
        Sections in document order.
    """
    sections: list[Section] = []
    path: list[tuple[int, str]] = []  # (level, heading) from top to current
    level = 0
    blocks: list[str] = []

    def close() -> None:
        if blocks:
            sections.append(Section(tuple(h for _, h in path), level, tuple(blocks)))

    for block in _blocks(text):
        match = HEADING_RE.match(block) if "\n" not in block else None
        if match:
            close()
            level = len(match.group(1))
            while path and path[-1][0] >= level:
                path.pop()
            path.append((level, match.group(2)))
            blocks = []
        else:
            blocks.append(block)
    close()
    return sections


def group_units(blocks: Iterable[str]) -> list[str]:
    """Joins each list block to the paragraph directly before it.

    A list on its own rarely makes sense ("- Eltern"), so it travels with
    its introduction ("Alle nahen Angehörigen ...:").

    Args:
        blocks: A section's blocks in order.

    Returns:
        Units that should not be separated, in order.
    """
    units: list[str] = []
    for block in blocks:
        if is_list_block(block) and units and not is_list_block(units[-1].split("\n\n")[-1]):
            units[-1] = units[-1] + "\n\n" + block
        else:
            units.append(block)
    return units


def is_list_block(block: str) -> bool:
    """True if every line of the block is a list item.

    Args:
        block: One block of extracted text.

    Returns:
        Whether the block is a list.
    """
    lines = [line for line in block.split("\n") if line.strip()]
    return bool(lines) and all(LIST_LINE_RE.match(line) for line in lines)


def section_texts(section: Section, max_chars: int = DEFAULT_MAX_CHARS) -> list[str]:
    """Turns one section into one or more passage texts, each starting with the heading.

    Units are packed in order until the next one would exceed ``max_chars``.
    A unit that is too long by itself is split: lists at item boundaries
    (repeating the introduction), paragraphs at sentence boundaries.

    Args:
        section: The section to split.
        max_chars: Soft size limit per passage, heading included.

    Returns:
        Passage texts in order.
    """
    header = section.heading_line + "\n\n" if section.heading_line else ""
    budget = max(max_chars - len(header), 1)
    pieces: list[str] = []
    for unit in group_units(section.blocks):
        pieces.extend(_split_unit(unit, budget))

    texts: list[str] = []
    current = ""
    for piece in pieces:
        candidate = f"{current}\n\n{piece}" if current else piece
        if current and len(candidate) > budget:
            texts.append(header + current)
            current = piece
        else:
            current = candidate
    if current:
        texts.append(header + current)
    return texts


def chunk_document(document: dict, max_chars: int = DEFAULT_MAX_CHARS,
                   skip_headings: frozenset[str] = frozenset()) -> list[dict]:
    """Splits one extracted document into passage records.

    Args:
        document: A record from ``documents.jsonl`` with ``insurer_id``,
            ``source_url``, ``final_url``, ``title`` and ``text``.
        max_chars: Soft size limit per passage.
        skip_headings: Sections to leave out. The other passages keep the
            positions and IDs they would have had.

    Returns:
        Passage dicts in document order.
    """
    final_url = document.get("final_url") or document["source_url"]
    passages = []
    position = 0
    for section in split_sections(document["text"]):
        for text in section_texts(section, max_chars):
            index = position
            position += 1
            if section.heading in skip_headings:
                continue
            passages.append({
                "chunk_id": make_chunk_id(document["insurer_id"], final_url, index),
                "insurer_id": document["insurer_id"],
                "source_url": document["source_url"],
                "final_url": final_url,
                "title": document.get("title", ""),
                "heading": section.heading,
                "heading_path": list(section.heading_path),
                "chunk_index": index,
                "text": text,
                "content_hash": content_hash(text),
            })
    return passages


def make_chunk_id(insurer_id: str, final_url: str, index: int) -> str:
    """Builds a stable, readable chunk ID.

    Args:
        insurer_id: e.g. ``"tk"``.
        final_url: The document's URL after redirects.
        index: Position of the passage in its document, from 0.

    Returns:
        ID like ``"tk-3f9a1c2b4d5e-004"``. Same inputs, same ID.
    """
    url_key = hashlib.sha256(final_url.encode("utf-8")).hexdigest()[:12]
    return f"{insurer_id}-{url_key}-{index:03d}"


def content_hash(text: str) -> str:
    """Returns a short SHA-256 of the passage text, for spotting changes later.

    Args:
        text: Passage text.

    Returns:
        The first 16 hex characters of the hash.
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _blocks(text: str) -> Iterator[str]:
    for block in re.split(r"\n\s*\n", text):
        block = block.strip("\n")
        if block.strip():
            yield block


def _split_unit(unit: str, budget: int) -> list[str]:
    if len(unit) <= budget:
        return [unit]
    parts = unit.split("\n\n")
    if len(parts) == 2 and is_list_block(parts[1]):
        return _split_list(parts[0], parts[1], budget)
    if is_list_block(unit):
        return _split_list("", unit, budget)
    return _split_long_text(unit, budget)


def _split_list(intro: str, list_block: str, budget: int) -> list[str]:
    """Splits a long list into item groups, repeating the intro on each."""
    prefix = intro + "\n\n" if intro else ""
    items: list[str] = []
    for item in _list_items(list_block):
        if len(prefix + item) > budget:  # one very long item: split it by sentences
            items.extend(_split_long_text(item, max(budget - len(prefix), 1)))
        else:
            items.append(item)
    groups: list[str] = []
    current: list[str] = []
    for item in items:
        if current and len(prefix + "\n".join([*current, item])) > budget:
            groups.append(prefix + "\n".join(current))
            current = []
        current.append(item)
    if current:
        groups.append(prefix + "\n".join(current))
    return groups


def _list_items(list_block: str) -> list[str]:
    """Groups list lines so nested (indented) items stay with their parent."""
    items: list[str] = []
    for line in list_block.split("\n"):
        if items and line.startswith(" "):
            items[-1] += "\n" + line
        else:
            items.append(line)
    return items


def _split_long_text(text: str, budget: int) -> list[str]:
    """Splits a long paragraph at sentence ends, then at spaces if needed."""
    pieces: list[str] = []
    current = ""
    for sentence in SENTENCE_END_RE.split(text):
        while len(sentence) > budget:  # one huge sentence: cut at a space
            cut = sentence.rfind(" ", 0, budget)
            cut = cut if cut > 0 else budget
            if current:
                pieces.append(current)
                current = ""
            pieces.append(sentence[:cut].rstrip())
            sentence = sentence[cut:].lstrip()
        candidate = f"{current} {sentence}" if current else sentence
        if current and len(candidate) > budget:
            pieces.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces
