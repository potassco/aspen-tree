#include "../derived_predicates/child_index.lp".

% For each pair of sources S and S' given by aspen_isomorphic_for(S, S'),
% aspen_isomorphic(S, S') if their trees are isomorphic, and otherwise
% aspen_isomorphic_difference(S, S', D) for each difference D, such as
% missing_path(Root, Path).

#defined extra/1.
#defined missing/1.
#defined error/1.
#defined field/2.
#defined aspen_isomorphic_for/2.

% the nodes of the sources of each query
_aspen_iso_source(S;S') :- aspen_isomorphic_for(S, S').
_aspen_iso_in_source(R, S) :- _aspen_iso_source(S), source_root(S, R).
_aspen_iso_in_source(C, S) :- _aspen_iso_in_source(N, S), child(N, C).
_aspen_iso_in_query((S, S'), N) :-
  aspen_isomorphic_for(S, S'), _aspen_iso_in_source(N, (S;S')).

_aspen_iso_member((S, S'), 0, R; (S, S'), 1, R') :-
  aspen_isomorphic_for(S, S'), source_root(S, R), source_root(S', R').

% _aspen_iso_subtree(Q, Root, Path, N): node N is at Path below Root
_aspen_iso_subtree(Q, R, (), R) :- _aspen_iso_member(Q, _, R).
aspen_child_index_for(C) :- _aspen_iso_subtree(_, _, _, N), child(N, C).
_aspen_iso_subtree(Q, R, (Path, I), C) :-
  _aspen_iso_subtree(Q, R, Path, N), child(N, C), aspen_child_index(C, I).

_aspen_iso_attr(N, type(T)) :- _aspen_iso_in_source(N, _), type(N, T).
_aspen_iso_attr(N, error) :- _aspen_iso_in_source(N, _), error(N).
_aspen_iso_attr(N, missing) :- _aspen_iso_in_source(N, _), missing(N).
_aspen_iso_attr(N, extra) :- _aspen_iso_in_source(N, _), extra(N).
_aspen_iso_attr(N, leaf_text(T)) :- _aspen_iso_in_source(N, _), leaf_text(N, T).
_aspen_iso_attr(N, field(F)) :- _aspen_iso_in_source(N, _), field(N, F).
_aspen_iso_attr(N, source_root(S)) :- _aspen_iso_in_source(N, _), source_root(S, N).

% every path of one tree should be a path of the other
_aspen_iso_diff(Q, missing_path(R', Path)) :-
  _aspen_iso_member(Q, I, R), _aspen_iso_member(Q, I', R'), I != I',
  _aspen_iso_subtree(Q, R, Path, _),
  not _aspen_iso_subtree(Q, R', Path, _).

% every path should have exactly one node identifier
_aspen_iso_diff(Q, duplicate_nodes_at_path(Path, N)) :-
  _aspen_iso_member(Q, _, R),
  _aspen_iso_subtree(Q, R, Path, N), _aspen_iso_subtree(Q, R, Path, N'), N != N'.

% there should not be any dangling tree facts, that is, facts that
% contain a term that is not a node id which occurs at some path in
% the subtree
_aspen_iso_diff(Q, dangling_node(N)) :-
  node(N), _aspen_iso_in_query(Q, N), not _aspen_iso_subtree(Q, _, _, N).

_aspen_iso_diff(Q, dangling_attr(N, A)) :-
  _aspen_iso_attr(N, A), _aspen_iso_in_query(Q, N), not _aspen_iso_subtree(Q, _, _, N).

_aspen_iso_diff(Q, dangling_child(P, C)) :-
  child(P, C), _aspen_iso_in_query(Q, P), _aspen_iso_in_query(Q, C),
  #false: _aspen_iso_subtree(Q, _, _, P), _aspen_iso_subtree(Q, _, _, C).

_aspen_iso_diff(Q, dangling_next(N, M)) :-
  next_sibling(N, M), _aspen_iso_in_query(Q, N), _aspen_iso_in_query(Q, M),
  #false: _aspen_iso_subtree(Q, _, _, N), _aspen_iso_subtree(Q, _, _, M).

% if a node id in one tree has an attribute, then the node id at the
% same path in the other tree should also have it
_aspen_iso_diff(Q, missing_attr(N', A)) :-
  _aspen_iso_member(Q, I, R), _aspen_iso_member(Q, I', R'), I != I',
  _aspen_iso_subtree(Q, R, Path, N), _aspen_iso_subtree(Q, R', Path, N'),
  _aspen_iso_attr(N, A), not _aspen_iso_attr(N', A).

% if two node ids are connected via next_sibling/2, then the node ids at
% the same paths in the other tree should also be
_aspen_iso_diff(Q, missing_next_sibling(Path, NextPath)) :-
  _aspen_iso_member(Q, I, R), _aspen_iso_member(Q, I', R'), I != I',
  _aspen_iso_subtree(Q, R, Path, N), next_sibling(N, M),
  _aspen_iso_subtree(Q, R, NextPath, M),
  #false: _aspen_iso_subtree(Q, R', Path, N'),
          _aspen_iso_subtree(Q, R', NextPath, M'),
          next_sibling(N', M').

aspen_isomorphic_difference(S, S', D) :- _aspen_iso_diff((S, S'), D).
aspen_isomorphic(S, S') :- aspen_isomorphic_for(S, S'), not _aspen_iso_diff((S, S'), _).
