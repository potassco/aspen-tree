"""A buffer of bytes for applying many edits to a source.

Applying an edit to bytes copies all of them, so applying an edit per
node of a source takes time quadratic in its size. An EditBuffer keeps
the bytes in front of a frontier as they were, and the edited bytes
behind it as a list of pieces, so that an edit in front of the frontier
moves it to the start of the edit, at a cost independent of the size of
the bytes. Applying edits from the end of the bytes towards their start
thus takes linear time overall, also when edits and reads around the
frontier are interleaved (e.g. when the text of an edited node is read
for an edit of its parent).

Edits and reads behind the frontier cost time proportional to the
number of pieces from the frontier to their end, so other orders work,
at a cost that is at worst linear in the size of the bytes per edit.
"""


class EditBuffer:
    """Bytes to which edits are applied in place."""

    def __init__(self, data: bytes) -> None:
        # the bytes up to the frontier are those of _head
        self._head = data
        self._frontier = len(data)
        # the bytes after the frontier, as pieces in reverse order, so
        # that the pieces at the frontier are at the end of the list
        self._tail: list[bytes] = []

    def _pop(self, size: int) -> list[bytes]:
        """Remove the given number of bytes after the frontier from the
        tail, and return them as pieces in order."""
        tail = self._tail
        pieces = []
        while size > 0:
            piece = tail.pop()
            if len(piece) > size:
                tail.append(piece[size:])
                piece = piece[:size]
            pieces.append(piece)
            size -= len(piece)
        return pieces

    def _push(self, pieces: list[bytes]) -> None:
        """Insert the given pieces right after the frontier."""
        self._tail.extend(piece for piece in reversed(pieces) if piece)

    def replace(self, start: int, end: int, data: bytes) -> None:
        """Replace the bytes from start to end by data."""
        frontier = self._frontier
        if end <= frontier:
            self._push([data, self._head[end:frontier]])
            self._frontier = start
        elif start < frontier:
            self._pop(end - frontier)
            self._push([data])
            self._frontier = start
        else:
            kept = self._pop(start - frontier)
            self._pop(end - start)
            self._push(kept + [data])

    def read(self, start: int, end: int) -> bytes:
        """The bytes from start to end."""
        frontier = self._frontier
        if end <= frontier:
            return self._head[start:end]
        pieces = [self._head[start:frontier]] if start < frontier else []
        position = frontier
        for piece in reversed(self._tail):
            piece_end = position + len(piece)
            if piece_end > start:
                pieces.append(piece[max(start - position, 0) : end - position])
            if piece_end >= end:
                break
            position = piece_end
        return b"".join(pieces)

    def getvalue(self) -> bytes:
        """All bytes."""
        return self._head[: self._frontier] + b"".join(reversed(self._tail))
