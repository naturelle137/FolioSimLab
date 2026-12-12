"""Document store and knowledge layer: originals, sections and facts with source spans."""

from foliosimlab.knowledge.facts import ExtractionReport, extract_facts
from foliosimlab.knowledge.store import (
    Document,
    Fact,
    KnowledgeError,
    KnowledgeStore,
    SearchHit,
    Section,
)

__all__ = [
    "Document",
    "ExtractionReport",
    "Fact",
    "KnowledgeError",
    "KnowledgeStore",
    "SearchHit",
    "Section",
    "extract_facts",
]
