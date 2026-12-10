"""Mermaid diagrams inside answers.

The answer model may add a small ```mermaid block when a picture helps; the
chat widget draws it. To the pipeline a diagram is answer content like any
sentence: the grounding check reads its labels (not its syntax), and a
diagram the judge rejects is dropped as a whole, since half a diagram is
not a diagram.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class AnswerPart:
    """A slice of an answer: prose, or one whole ```mermaid block."""

    text: str
    diagram: bool = False


class DiagramText:
    """Finds ```mermaid blocks in answer text and reads the words they show."""

    # A closed block, exactly as the widget looks for it.
    FENCE = re.compile(r"```mermaid[^\S\n]*\n(.*?)\n[^\S\n]*```", re.DOTALL)
    _OPENING = re.compile(r"```mermaid\b")
    # Arrows, brackets, pipes and colons separate labels; they are never labels.
    _SYNTAX = re.compile(r"[-=.~<>]{2,}|[\[\](){}|\"`;:&]+")
    # Statement keywords at the start of a line (mermaid keywords are lower-case,
    # except Note, which is also accepted lower-case).
    _STATEMENT = re.compile(
        r"^(?:subgraph|end|direction\s+\w+|participant|actor|[Nn]ote\s+(?:over|left of|right of)"
        r"|loop|alt|else|opt|par|and|critical|break|rect|autonumber|activate|deactivate|state)\b"
    )
    _ALIAS = re.compile(r"^\S+\s+as\s+")
    # Node ids: the prompt asks for single letters, optionally with digits.
    _NODE_ID = re.compile(r"^[A-Za-z]\d*$")
    _EDGE_TRIM = re.compile(r"^[\s\-=.~>*]+|[\s\-=.~>*]+$")

    def parts(self, text: str) -> list[AnswerPart]:
        """The answer split into prose and diagram parts, in order."""
        parts: list[AnswerPart] = []
        last = 0
        for match in self.FENCE.finditer(text):
            if match.start() > last:
                parts.append(AnswerPart(text[last : match.start()]))
            parts.append(AnswerPart(match.group(0), diagram=True))
            last = match.end()
        if last < len(text):
            parts.append(AnswerPart(text[last:]))
        return parts

    def without_unclosed(self, text: str) -> str:
        """Drops a ```mermaid block that was opened but never closed.

        The widget would only show its raw source, and its syntax would read
        as nonsense to the grounding check, so the answer stops before it.
        """
        closed_up_to = 0
        for match in self.FENCE.finditer(text):
            closed_up_to = match.end()
        dangling = self._OPENING.search(text, closed_up_to)
        return text[: dangling.start()].rstrip() if dangling else text

    def labels(self, block: str) -> str:
        """The words a reader sees in a diagram, one label per sentence.

        Separating labels with full stops keeps the fact extractor from
        mistaking every capitalised label for a product name.
        """
        match = self.FENCE.fullmatch(block.strip())
        source = match.group(1) if match else block
        labels: list[str] = []
        for line in source.splitlines()[1:]:  # the first line names the diagram kind
            statement = self._STATEMENT.sub("", line.strip()).strip()
            statement = self._ALIAS.sub("", statement)
            for piece in self._SYNTAX.split(statement):
                label = self._EDGE_TRIM.sub("", piece).strip()
                if label and not self._NODE_ID.match(label) and re.search(r"\w", label):
                    labels.append(label)
        return ". ".join(dict.fromkeys(labels))
