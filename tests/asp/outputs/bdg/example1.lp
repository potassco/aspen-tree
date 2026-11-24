% Example 1 of the paper.
b(1). c(1,2). c(2,1).
%* BDG rule 1: a(X,Y) :- b(X), c(Y,Z). *%
bdg_sat_var(1,"X",X) : bdg_dom(X).
bdg_sat_var(1,"Y",Y) : bdg_dom(Y).
bdg_sat_var(1,"Z",Z) : bdg_dom(Z).
bdg_sat(1) :- bdg_sat_var(1,"Y",Y), bdg_sat_var(1,"Z",Z), not c(Y,Z).
bdg_sat(1) :- bdg_sat_var(1,"X",X), not b(X).
bdg_sat(1) :- bdg_sat_var(1,"X",X), bdg_sat_var(1,"Y",Y), a(X,Y).
bdg_sat_var(1,"X",X) :- bdg_dom(X), bdg_sat.
bdg_sat_var(1,"Y",Y) :- bdg_dom(Y), bdg_sat.
bdg_sat_var(1,"Z",Z) :- bdg_dom(Z), bdg_sat.
1 { bdg_uf_var(1,X,Y,"Z",Z) : bdg_dom(Z) } 1 :- a(X,Y).
bdg_uf(1,X,Y) :- a(X,Y), bdg_uf_var(1,X,Y,"Z",Z), not c(Y,Z).
bdg_uf(1,X,Y) :- a(X,Y), not b(X).
%* BDG: domain *%
bdg_dom(Y) :- c(Y,Z).
bdg_dom(Z) :- c(Y,Z).
bdg_dom(X) :- b(X).
%* BDG: (2) guess answer set candidates *%
{ a(X,Y) } :- bdg_dom(X), bdg_dom(Y).
%* BDG: (6), (8) all rules are satisfied *%
bdg_sat :- bdg_sat(1).
:- not bdg_sat.
%* BDG: (12) every atom is justified *%
:- a(X,Y), bdg_uf(1,X,Y).
#show a/2.
#show b/1.
#show c/2.
