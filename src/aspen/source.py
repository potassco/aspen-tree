"""Module defining the sources processed by an AspenTree."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Optional

import tree_sitter as ts
from clingo.symbol import Symbol

from aspen.edit_buffer import EditBuffer

StringEncoding = Literal["utf8", "utf16"]


@dataclass
class Source:  # pylint: disable=too-many-instance-attributes
    """Source processed by an AspenTree."""

    id: Symbol
    source_bytes: bytes
    path: Optional[Path]
    encoding: StringEncoding
    parser: ts.Parser
    tree: ts.Tree
    destination: Optional[Path] = None
    # the edits applied to the source while processing the edits of a
    # transformation step, which are only applied to source_bytes when
    # current_bytes is called
    edits: Optional[EditBuffer] = field(default=None, repr=False, compare=False)

    def edit(self, start: int, end: int, data: bytes) -> None:
        """Replace the bytes of the source from start to end by data,
        without editing the tree."""
        if self.edits is None:
            self.edits = EditBuffer(self.source_bytes)
        self.edits.replace(start, end, data)

    def read(self, start: int, end: int) -> bytes:
        """The bytes of the source from start to end."""
        if self.edits is None:
            return self.source_bytes[start:end]
        return self.edits.read(start, end)

    def current_bytes(self) -> bytes:
        """The bytes of the source, with the edits applied."""
        if self.edits is not None:
            self.source_bytes = self.edits.getvalue()
            self.edits = None
        return self.source_bytes


def source_str(source: Source) -> str:
    """The identifier to show for a source in error/log messages: its
    file path when read from one, or its source id otherwise (e.g. for
    stdin, or any other in-memory source)."""
    return str(source.path) if source.path is not None else str(source.id)
