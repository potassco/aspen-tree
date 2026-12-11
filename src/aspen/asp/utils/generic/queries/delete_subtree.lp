% aspen_delete_subtree(N, F): F is a fact of the subtree of node N,
% including the child/2 fact connecting N to its parent, and the
% next_sibling/2 facts connecting N to its siblings, for each node N
% given by aspen_delete_subtree_for(N).

aspen(exception(format("Expected node identifier for aspen_delete_subtree_for/1, found {}.",
                       (@symbol_to_string(N), ())))) :-
  aspen_delete_subtree_for(N), not node(N).

% the nodes of the subtree
_aspen_delete_subtree(N, N) :- aspen_delete_subtree_for(N), node(N).
_aspen_delete_subtree(N, M') :- _aspen_delete_subtree(N, M), child(M, M').

aspen_delete_subtree(N, child(P, N)) :- aspen_delete_subtree_for(N), node(N), child(P, N).
aspen_delete_subtree(N, node(M)) :- _aspen_delete_subtree(N, M).
aspen_delete_subtree(N, child(M, M')) :- _aspen_delete_subtree(N, M), child(M, M').
aspen_delete_subtree(N, next_sibling(M, M')) :- _aspen_delete_subtree(N, M), next_sibling(M, M').
aspen_delete_subtree(N, next_sibling(M', M)) :- _aspen_delete_subtree(N, M), next_sibling(M', M).
aspen_delete_subtree(N, type(M, T)) :- _aspen_delete_subtree(N, M), type(M, T).
aspen_delete_subtree(N, error(M)) :- _aspen_delete_subtree(N, M), error(M).
aspen_delete_subtree(N, missing(M)) :- _aspen_delete_subtree(N, M), missing(M).
aspen_delete_subtree(N, extra(M)) :- _aspen_delete_subtree(N, M), extra(M).
aspen_delete_subtree(N, leaf_text(M, T)) :- _aspen_delete_subtree(N, M), leaf_text(M, T).
aspen_delete_subtree(N, field(M, F)) :- _aspen_delete_subtree(N, M), field(M, F).

#defined aspen_delete_subtree_for/1.
