#program metasp_preprocess.

% The positions of the children of the nodes whose children metasp needs
% positions of: the operands of metasp symbols, argument definitions and
% macro definitions. As named_child_index/2 of @aspen/clingo, only named
% children count, except comments. Indexing only these nodes is much
% cheaper than indexing all nodes of the program.

metasp_indexed_parent(M) :-
  type(N, ("metasp_symbolic_atom"; "metasp_function")), child(N, M), type(M, "terms").
metasp_indexed_parent(P) :-
  type(P, ("metasp_argument_definitions"; "metasp_macro_definition")).

metasp_comment("line_comment"; "block_comment"; "doc_comment").

metasp_indexed_child(C) :-
  metasp_indexed_parent(P), child(P, C), type(C, T), not metasp_comment(T).

% number of indexed siblings before a child, walking the sibling chain
metasp_siblings_before(C, 0) :-
  metasp_indexed_parent(P), child(P, C), not next_sibling(_, C).
metasp_siblings_before(C', I + 1) :-
  metasp_siblings_before(C, I), next_sibling(C, C'), metasp_indexed_child(C).
metasp_siblings_before(C', I) :-
  metasp_siblings_before(C, I), next_sibling(C, C'), not metasp_indexed_child(C).

metasp_child_index(C, I) :- metasp_indexed_child(C), metasp_siblings_before(C, I).
