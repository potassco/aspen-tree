% aspen_descendant(N, M): M is a descendant of node N, including N
% itself, for each node N given by aspen_descendant_for(N).

aspen(exception(format("Expected node identifier for aspen_descendant_for/1, found {}.",
                       (@symbol_to_string(N), ())))) :-
  aspen_descendant_for(N), not node(N).

aspen_descendant(N, N) :- aspen_descendant_for(N), node(N).
aspen_descendant(N, M') :- aspen_descendant(N, M), child(M, M').

#defined aspen_descendant_for/1.
