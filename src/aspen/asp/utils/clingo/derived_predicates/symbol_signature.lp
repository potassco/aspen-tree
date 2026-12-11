#include "./named_child_index.lp".

% aspen_symbol_signature(N, (Name, Arity)): atom or function N has the
% given name and arity, for each node N given by
% aspen_symbol_signature_for(N) (other nodes have no signature). We
% assume that there are no pools in the input, which can be compiled
% away first via @aspen/clingo/compile_pools.lp.

_aspen_symbol_signature_symbol(N) :-
  aspen_symbol_signature_for(N), type(N, ("symbolic_atom";"function")).

_aspen_symbol_signature_arguments(N, M) :-
  _aspen_symbol_signature_symbol(N), child(N, M), type(M, "terms"), field(M, "arguments").

aspen_named_child_index_for(A) :- _aspen_symbol_signature_arguments(_, M), child(M, A).

aspen_symbol_signature(N, (Name, Arity)) :-
  _aspen_symbol_signature_arguments(N, M),
  MaxIdx = #max{ Idx : child(M, A), aspen_named_child_index(A, Idx) }, Arity = MaxIdx+1,
  child(N, J), type(J, "identifier"), field(J, "name"), leaf_text(J, Name).

aspen_symbol_signature(N, (Name, 0)) :-
  _aspen_symbol_signature_symbol(N), #false: child(N, M), type(M, "terms");
  child(N, J), type(J, "identifier"), field(J, "name"), leaf_text(J, Name).

#defined aspen_symbol_signature_for/1.
