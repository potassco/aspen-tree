"""Fast access to the parts of clingo symbols.

The properties of clingo.Symbol call the C API of clingo via helpers
that allocate buffers for the results and wrap them into new python
objects on each call, which takes several times as long as the call
itself: e.g. Symbol.match takes about 3us. Processing a model accesses
the parts of several symbols per edit, so this adds up. A SymbolReader
calls the C API directly, reusing its buffers, compares names as bytes,
and hands out arguments as raw symbols (ints) where possible.

As cffi releases the GIL while calling the C API, the buffers of a
SymbolReader may only be used by one thread at a time; each AspenTree
has its own.
"""

from typing import NewType, Optional

# pylint: disable=protected-access
from clingo import _internal
from clingo.symbol import Symbol

_ffi = _internal._ffi  # type: ignore[attr-defined]
_lib = _internal._lib  # type: ignore[attr-defined]

_symbol_type = _lib.clingo_symbol_type
_symbol_name = _lib.clingo_symbol_name
_symbol_string = _lib.clingo_symbol_string
_symbol_arguments = _lib.clingo_symbol_arguments
_symbol_is_positive = _lib.clingo_symbol_is_positive
_FUNCTION = _lib.clingo_symbol_type_function
_STRING = _lib.clingo_symbol_type_string


# The raw form of a symbol: the integer that clingo.Symbol wraps.
RawSymbol = NewType("RawSymbol", int)
# A raw symbol that identifies a node: N in node(N), child(N, M) etc.
NodeId = NewType("NodeId", RawSymbol)
# A raw symbol that is a fact (an atom) reifying a source, e.g. node(N).
RawFact = NewType("RawFact", RawSymbol)


def to_symbol(rep: RawSymbol) -> Symbol:
    """The clingo.Symbol of a raw symbol."""
    return Symbol(rep)  # type: ignore[no-untyped-call]


class SymbolReader:
    """Reads the parts of clingo symbols via the C API of clingo."""

    def __init__(self) -> None:
        self._chars = _ffi.new("char const**")
        self._arguments = _ffi.new("clingo_symbol_t const**")
        self._size = _ffi.new("size_t*")
        self._bool = _ffi.new("bool*")

    def _raw_arguments(self, rep: RawSymbol) -> list[RawSymbol]:
        """The raw arguments of a function symbol."""
        if not _symbol_arguments(rep, self._arguments, self._size):  # nocoverage
            _internal._handle_error(False)
        size = self._size[0]
        # the arguments of a symbol without arguments are NULL
        return _ffi.unpack(self._arguments[0], size) if size else []

    def function(self, symbol: Symbol) -> Optional[tuple[bytes, list[RawSymbol]]]:
        """The name and raw arguments of a positive function symbol
        (including tuples, whose name is empty), or None for other
        symbols."""
        rep = symbol._rep
        if _symbol_type(rep) != _FUNCTION:
            return None
        if not _symbol_is_positive(rep, self._bool):  # nocoverage
            _internal._handle_error(False)
        if not self._bool[0]:
            return None
        if not _symbol_name(rep, self._chars):  # nocoverage
            _internal._handle_error(False)
        return _ffi.string(self._chars[0]), self._raw_arguments(rep)

    def arguments(self, symbol: Symbol) -> list[Symbol]:
        """The arguments of a function symbol."""
        return [to_symbol(arg) for arg in self._raw_arguments(symbol._rep)]

    def match(self, symbol: Symbol, name: bytes, arity: int) -> bool:
        """Whether symbol is a positive function symbol with the given
        name and arity, like Symbol.match."""
        function = self.function(symbol)
        return function is not None and function[0] == name and len(function[1]) == arity

    def node_id(self, symbol: Symbol) -> Optional[NodeId]:
        """The raw identifier N of a symbol node(N), or None if the
        symbol is not of this form."""
        function = self.function(symbol)
        if function is None or function[0] != b"node" or len(function[1]) != 1:
            return None
        return NodeId(function[1][0])

    def is_span(self, symbol: Symbol) -> bool:
        """Whether symbol is of the form span(node(N), node(M))."""
        function = self.function(symbol)
        if function is None or function[0] != b"span" or len(function[1]) != 2:
            return False
        first, last = function[1]
        return self.node_id(to_symbol(first)) is not None and (
            self.node_id(to_symbol(last)) is not None
        )

    def is_target(self, symbol: Symbol) -> bool:
        """Whether symbol is of the form node(N) or span(node(N), node(M))."""
        return self.node_id(symbol) is not None or self.is_span(symbol)

    def cons_list(self, symbol: Symbol) -> list[Symbol]:
        """Convert a list of nested tuples (A, (B, (C, ()))) into a
        python list of symbols, raising a ValueError if symbol is not
        of this form."""
        items: list[Symbol] = []
        while True:
            function = self.function(symbol)
            if function is not None and function[0] == b"":
                if not function[1]:
                    return items
                if len(function[1]) == 2:
                    items.append(to_symbol(function[1][0]))
                    symbol = to_symbol(function[1][1])
                    continue
            raise ValueError(f"Expected tuple of arity 2, found: {symbol}.")

    def string(self, symbol: Symbol) -> Optional[str]:
        """The text of a string symbol, or None for other symbols."""
        rep = symbol._rep
        if _symbol_type(rep) != _STRING:
            return None
        if not _symbol_string(rep, self._chars):  # nocoverage
            _internal._handle_error(False)
        text: str = _ffi.string(self._chars[0]).decode()
        return text
