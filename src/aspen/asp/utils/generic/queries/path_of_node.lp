#include "../derived_predicates/child_index.lp".

% aspen_path_of_node(N, (S, P)): node N is in source S, and P is the
% list of child indices leading from the root of S to N, such as
% (0, (2, ())), for each node N given by aspen_path_of_node_for(N).

aspen(exception(format("Expected node identifier for aspen_path_of_node_for/1, found {}.",
                       (@symbol_to_string(N), ())))) :-
  aspen_path_of_node_for(N), not node(N).

% _aspen_path_of_node(N, M, P): P is the path from ancestor M to N
_aspen_path_of_node(N, N, ()) :- aspen_path_of_node_for(N), node(N).
aspen_child_index_for(M) :- _aspen_path_of_node(_, M, _), child(_, M).
_aspen_path_of_node(N, P, (I, Path)) :-
  _aspen_path_of_node(N, M, Path), child(P, M), aspen_child_index(M, I).

aspen_path_of_node(N, (S, Path)) :- _aspen_path_of_node(N, M, Path), source_root(S, M).

#defined aspen_path_of_node_for/1.
