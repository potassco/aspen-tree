node(1). node(2). node(3). node(4).
edge(1,2). edge(2,3). edge(3,1). edge(3,4).
col(r). col(g). col(b).
% 3-colouring with an even loop (tight)
assign(X,C) :- node(X), col(C), not other(X,C).
other(X,C) :- node(X), col(C), assign(X,D), C != D.
colored(X) :- assign(X,C).
:- node(X), not colored(X).
:- edge(X,Y), assign(X,C), assign(Y,C).
