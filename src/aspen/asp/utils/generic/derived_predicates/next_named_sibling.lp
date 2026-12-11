#include "./named_child_index.lp".

% aspen_next_named_sibling(N, M): M is the next named sibling of node N,
% for each node N given by aspen_next_named_sibling_for(N), skipping
% the children not counted by aspen_named_child_index/2.

aspen_named_child_index_for(M) :-
  aspen_next_named_sibling_for(N), child(P, N), child(P, M).

aspen_next_named_sibling(N, M) :-
  aspen_next_named_sibling_for(N), child(P, N), child(P, M),
  aspen_named_child_index(N, I), aspen_named_child_index(M, I+1).

#defined aspen_next_named_sibling_for/1.
