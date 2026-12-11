% aspen_child_index(N, I): node N is the I-th child of its parent,
% counting from 0, for each node N given by aspen_child_index_for(N).
% Roots are 0-th children. The children of the parents of the given
% nodes are indexed by walking along their sibling chains.

_aspen_child_index_parent(P) :- aspen_child_index_for(N), child(P, N).

_aspen_child_index(N, 0) :-
  _aspen_child_index_parent(P), child(P, N), not next_sibling(_, N).
_aspen_child_index(N', I+1) :- _aspen_child_index(N, I), next_sibling(N, N').

aspen_child_index(N, I) :- aspen_child_index_for(N), _aspen_child_index(N, I).
aspen_child_index(N, 0) :- aspen_child_index_for(N), node(N), not child(_, N).

#defined aspen_child_index_for/1.
