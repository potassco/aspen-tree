% aspen_named(N): N is a named node, i.e. has a type.
aspen_named(N) :- node(N), type(N, _).
