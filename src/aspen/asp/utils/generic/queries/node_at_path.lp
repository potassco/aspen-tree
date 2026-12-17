#include "../derived_predicates/child_index.lp".

% aspen_node_at_path(S, P, N): N is the node at path P (a list of child
% indices such as (0, (2, ())), see path_of_node.lp) in source S, for
% each S and P given by aspen_node_at_path_for(S, P).

aspen(exception(format("Source {} not found.", (@symbol_to_string(S), ())))) :-
  aspen_node_at_path_for(S, _), not source_root(S, _).

% _aspen_node_at_path((S, P), N, Rest): Rest is what is left of path P
% after following it down to node N
_aspen_node_at_path((S, P), R, P) :- aspen_node_at_path_for(S, P), source_root(S, R).

% the children by index of the nodes on paths, so that each step along a
% path is a lookup instead of an enumeration of the children of a node
_aspen_node_at_path_on(N) :- _aspen_node_at_path(_, N, (_, _)).
aspen_child_index_for(C) :- _aspen_node_at_path_on(N), child(N, C).
_aspen_node_at_path_child(N, I, C) :-
  _aspen_node_at_path_on(N), child(N, C), aspen_child_index(C, I).

_aspen_node_at_path(Q, C, Rest) :-
  _aspen_node_at_path(Q, N, (I, Rest)), _aspen_node_at_path_child(N, I, C).

aspen(exception(node(N),
  format("No node found at path {} of source {}: this node has no child with index {}.",
         (@symbol_to_string(P), (@symbol_to_string(S), (@symbol_to_string(I), ())))))) :-
  _aspen_node_at_path((S, P), N, (I, _)),
  #false : _aspen_node_at_path_child(N, I, _).

aspen_node_at_path(S, P, N) :- _aspen_node_at_path((S, P), N, ()).

#defined aspen_node_at_path_for/2.
