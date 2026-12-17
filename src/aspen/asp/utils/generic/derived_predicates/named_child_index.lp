% aspen_named_child_index(N, I): node N is the I-th named child of its
% parent, counting from 0, for each node N given by
% aspen_named_child_index_for(N). Children whose types T are given by
% aspen_skip_named_child_index(T) are not counted, and have no index,
% as unnamed children. The children of the parents of the given nodes
% are indexed by walking along their sibling chains.

_aspen_named_child_index_parent(P) :- aspen_named_child_index_for(N), child(P, N).

% a child is counted if it is named and its type is not skipped
_aspen_named_child_index_counted(N) :-
  _aspen_named_child_index_parent(P), child(P, N), type(N, T),
  not aspen_skip_named_child_index(T).

% the number of counted siblings before a child
_aspen_named_child_index_before(N, 0) :-
  _aspen_named_child_index_parent(P), child(P, N), not next_sibling(_, N).
_aspen_named_child_index_before(N', I+1) :-
  _aspen_named_child_index_before(N, I), next_sibling(N, N'),
  _aspen_named_child_index_counted(N).
_aspen_named_child_index_before(N', I) :-
  _aspen_named_child_index_before(N, I), next_sibling(N, N'),
  not _aspen_named_child_index_counted(N).

aspen_named_child_index(N, I) :-
  aspen_named_child_index_for(N), _aspen_named_child_index_counted(N),
  _aspen_named_child_index_before(N, I).

#defined aspen_named_child_index_for/1.
#defined aspen_skip_named_child_index/1.
