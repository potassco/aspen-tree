#include "@aspen/clingo/derived_predicates/named_child_index.lp".

#program add_var_to_atoms(var).

aspen_named_child_index_for(O) :-
  type(N,"symbolic_atom"), child(N,M), type(M,"terms"), child(M,O).

aspen(append(node(N), format("({0})", (var, ())))) :-
  node(N); type(N,"symbolic_atom"); #false : child(N,M), type(M,"terms").

aspen(append(node(P), format(",{0}", (var, ())))) :-
  node(N); type(N,"symbolic_atom"); child(N,M); type(M,"terms");
  Max = #max{ Idx: child(M,O), aspen_named_child_index(O,Idx) }; child(M,P);
  aspen_named_child_index(P,Max).
