% Body-decoupled grounding (BDG) of tight normal programs.
%
% Prototype of the reduction R of Figure 1 of
%
%   V. Besin, M. Hecher, S. Woltran: Body-Decoupled Grounding via
%   Solving: A Novel Approach on the ASP Bottleneck. IJCAI 2022.
%
% Usage:
%
%   aspen transform prog.lp -l clingo -f bdg.lp | clingo -n 0
%
% (--control-options='-c header=0' leaves out the comments).
%
% The input consists of facts, normal rules and integrity constraints,
% whose bodies consist of (default negated) atoms and comparisons over
% variables and constants. Each rule r is replaced by a non-ground
% rewriting over the domain predicate bdg_dom/1, which grounds to the
% rules (3)-(5), (7) and (9)-(11) of r, and the rules (2), (6), (8),
% (12) and those defining the domain are appended to the end of the
% program. Facts are kept as they are. As suggested in the paper, the
% disjunctions of (2) and (9) are written as choice rules, so that only
% the saturation of (3) is disjunctive.
%
% Auxiliary atoms (L is the number of rule r, in order of appearance):
%
%   bdg_dom(d)              d is a domain value
%   bdg_sat                 sat:          all rules are satisfied
%   bdg_sat(L)              sat_r:        rule r is satisfied
%   bdg_sat_var(L,"X",d)    sat_X(d):     X is assigned d in the check of r
%   bdg_uf(L,D)             uf_r(D):      r fails to justify its head h(D)
%   bdg_uf_var(L,D,"Y",d)   uf_Y(<D,d>):  Y is assigned d to justify h(D)
%
% For example, the rule  a(X,Y) :- b(X), c(Y,Z).  is replaced by
%
%   bdg_sat_var(1,"X",X) : bdg_dom(X).                                 (3)
%   ...
%   bdg_sat(1) :- bdg_sat_var(1,"X",X), not b(X).                      (4)
%   bdg_sat(1) :- bdg_sat_var(1,"X",X), bdg_sat_var(1,"Y",Y), a(X,Y).  (5)
%   bdg_sat_var(1,"X",X) :- bdg_dom(X), bdg_sat.                       (7)
%   ...
%   1 { bdg_uf_var(1,X,Y,"Z",Z) : bdg_dom(Z) } 1 :- a(X,Y).            (9)
%   bdg_uf(1,X,Y) :- a(X,Y), bdg_uf_var(1,X,Y,"Z",Z), not c(Y,Z).      (10)
%   bdg_uf(1,X,Y) :- a(X,Y), not b(X).                                 (10)

#include "@aspen/clingo/derived_predicates/symbol_signature.lp".
#include "@aspen/generic/queries/make_list.lp".

#const header=1.

% =====================================================================
% Analysis of the input program
% =====================================================================

% stmt(S,St,I): St is the I-th statement of source S
aspen_named_child_index_for(St) :- source_root(_,Root), child(Root,St).
stmt(S,St,I) :- source_root(S,Root), child(Root,St), type(St,_),
  aspen_named_child_index(St,I).

sign(N) :- child(N,C), field(C,"sign").
has_body(St) :- stmt(_,St,_), child(St,B), field(B,"body").

% head_atom(St,A): the head of rule St is the positive atom A
head_atom(St,A) :- stmt(_,St,_), type(St,"rule"),
  child(St,H), field(H,"head"), type(H,"literal"), not sign(H),
  child(H,A), field(A,"atom"), type(A,"symbolic_atom").

% body_lit(St,L,A,S): L is a body literal of St with atom (or
% comparison) A and polarity S (pos or neg)
body_lit(St,L,A) :- stmt(_,St,_), child(St,B), field(B,"body"),
  child(B,L), type(L,"body_literal"),
  child(L,A), field(A,"atom"), type(A,("symbolic_atom";"comparison")).
body_lit(St,L,A,pos) :- body_lit(St,L,A), not sign(L).
body_lit(St,L,A,neg) :- body_lit(St,L,A),
  child(L,G), field(G,"sign"), type(G,"default_negation").

% rule(St): St is rewritten, i.e. a rule with a body or a constraint;
% label(St,L,LS): St is the L-th such statement (LS is L as string)
fact(St) :- head_atom(St,_), not has_body(St).
rule(St) :- head_atom(St,_), has_body(St).
rule(St) :- stmt(_,St,_), type(St,"integrity_constraint").
label(St,L,@symbol_to_string(L)) :- rule(St), stmt(S,St,I),
  L = #count{ S',I' : rule(St'), stmt(S',St',I'), (S',I') <= (S,I) }.

% atom(St,A): A is an atom or comparison of statement St
atom(St,A) :- head_atom(St,A).
atom(St,A) :- body_lit(St,_,A,_).

% arg(A,T): T is an argument of atom or comparison A
args(A,Ts) :- atom(_,A), child(A,Ts), field(Ts,"arguments"), type(Ts,"terms").
arg(A,T) :- args(A,Ts), child(Ts,T), type(T,_).
arg(A,T) :- atom(_,A), type(A,"comparison"), child(A,T), type(T,Ty),
  Ty != "relation".

constant(T) :- arg(_,T), type(T,("number";"string")).
constant(T) :- arg(_,T), type(T,"function"),
  #false: child(T,C), field(C,"arguments").

% var(A,V): variable V occurs in atom A; rvar(St,V): in statement St
var(A,V) :- arg(A,T), type(T,"variable"), leaf_text(T,V).
rvar(St,V) :- atom(St,A), var(A,V).
head_var(St,V) :- head_atom(St,A), var(A,V).
nonhead_var(St,V) :- rvar(St,V), head_atom(St,_), not head_var(St,V).

% predicates: idb are those defined by rules, edb the others
aspen_symbol_signature_for(A) :- atom(_,A), type(A,"symbolic_atom").
pred(A,P) :- atom(_,A), type(A,"symbolic_atom"), aspen_symbol_signature(A,P).
idb(P) :- rule(St), head_atom(St,A), pred(A,P).
edb(P) :- atom(_,A), pred(A,P), not idb(P).

% =====================================================================
% Restrictions of the prototype
% =====================================================================

supported_stmt("rule";"integrity_constraint";"show_signature").
unsupported(St,"statement") :- stmt(_,St,_), type(St,T), not supported_stmt(T).
unsupported(H,"head") :- type(St,"rule"), not head_atom(St,_),
  child(St,H), field(H,"head").
unsupported(C,"body element") :- stmt(_,St,_), child(St,B), field(B,"body"),
  child(B,C), type(C,_), not body_lit(St,C,_,_).
unsupported(C,"classical negation") :- atom(_,A), child(A,C), field(C,"sign").
unsupported(A,"pool") :- atom(_,A), child(A,C), field(C,"arguments"),
  leaf_text(C,";").
unsupported(T,"anonymous variable") :- arg(_,T), type(T,"anonymous").
unsupported(T,"term (only variables and constants are supported)") :- arg(_,T),
  not type(T,"variable"), not type(T,"anonymous"), not constant(T).
unsupported(T,"head argument (only variables are supported)") :- rule(St),
  head_atom(St,A), arg(A,T), not type(T,"variable").
unsupported(T,"repeated head variable") :- rule(St), head_atom(St,A),
  arg(A,T), arg(A,T'), T' < T, leaf_text(T,V), leaf_text(T',V).
unsupported(St,"fact of a predicate defined by rules") :- fact(St),
  head_atom(St,A), pred(A,P), idb(P).

aspen(exception(node(N),format("BDG: unsupported {}.",(Msg,()))))
  :- unsupported(N,Msg).

% safety: every variable occurs in a positive body atom
safe(St,V) :- body_lit(St,_,A,pos), type(A,"symbolic_atom"), var(A,V).
aspen(exception(node(St),format("BDG: variable {} is unsafe.",(V,()))))
  :- rvar(St,V), not safe(St,V).

% tightness, checked on the level of predicates
dep(P,Q) :- rule(St), head_atom(St,H), pred(H,P),
  body_lit(St,_,A,pos), pred(A,Q), idb(Q).
reach(P,Q) :- dep(P,Q).
reach(P,R) :- reach(P,Q), dep(Q,R).
aspen(exception(node(St),"BDG: the program is not tight (positive cycle through this rule).")) :-
  rule(St), head_atom(St,H), pred(H,P), body_lit(St,_,A,pos), pred(A,Q),
  reach(Q,P).

% =====================================================================
% Output
% =====================================================================
%
% The output consists of two kinds of sections: rule(St), which
% replaces rule St, and global, which is appended to the program. A
% section consists of texts, text(Sec,Rank,T), printed in the order of
% their ranks. Most texts are rules, given by
%
%   out(Sec,Rank,H)       a rule with head H (none for a constraint),
%   body((Sec,Rank),K,B)  whose body contains the literal B at position
%                         K (literals with equal K are ordered by text).
%
% The texts of heads and literals are templates (see the aspen
% documentation), mostly made from the text of input nodes and
% variable names V of the input rule, which are reused in the output.

% ---------------------------------------------------------------------
% Printing
% ---------------------------------------------------------------------

% the body literals of a rule, as a list
aspen_make_list_for(Id,B,(K,B)) :- body(Id,K,B).
has_out_body(Sec,R) :- body((Sec,R),_,_).

text(Sec,R,format("{}.",(H,()))) :- out(Sec,R,H), not has_out_body(Sec,R).
text(Sec,R,format("{} :- {}.",(H,(join(", ",L),())))) :-
  out(Sec,R,H), H != none, aspen_make_list((Sec,R),L).
text(Sec,R,format(":- {}.",(join(", ",L),()))) :-
  out(Sec,R,none), aspen_make_list((Sec,R),L).

% lines(Sec,L): the list of the texts of section Sec, ordered by rank.
% This cannot use make_list, as its elements are themselves built from
% lists, which make_list does not support.
next(Sec,R,R') :- text(Sec,R,_), text(Sec,R',_), R < R',
  #false: text(Sec,R'',_), R < R'', R'' < R'.
lines_from(Sec,R,(T,())) :- text(Sec,R,T), not next(Sec,R,_).
lines_from(Sec,R,(T,L)) :- text(Sec,R,T), next(Sec,R,R'), lines_from(Sec,R',L).
lines(Sec,L) :- lines_from(Sec,R,L), not next(Sec,_,R).

aspen(replace(node(St),join("\n",L))) :- rule(St), lines(rule(St),L).

last(St) :- stmt(S,St,I), (S,I) = #max{ (S',I') : stmt(S',St',I') }.
aspen(append(node(St),format("\n{}",(join("\n",L),())))) :-
  last(St), rule(_), lines(global,L).

% ---------------------------------------------------------------------
% Building blocks
% ---------------------------------------------------------------------

% sat_var(St,V,T): T is the atom sat_V(V) of rule St
sat_var(St,V,format("bdg_sat_var({},\"{}\",{})",(LS,(V,(V,()))))) :-
  label(St,_,LS), rvar(St,V).

% head_args(H,T): T is ",t1,...,tn" for head atom H = p(t1,...,tn)
head_args(H,format(",{}",(original(node(Ts)),()))) :- head_atom(_,H), args(H,Ts).
head_args(H,"") :- head_atom(_,H), not args(H,_).

% uf(St,T): T is the atom uf_r(D) of rule St, where D are the
% variables of its head; uf_var(St,V,T): T is the atom uf_V(<D,V>)
uf(St,format("bdg_uf({}{})",(LS,(D,())))) :-
  label(St,_,LS), head_atom(St,H), head_args(H,D).
uf_var(St,V,format("bdg_uf_var({}{},\"{}\",{})",(LS,(D,(V,(V,())))))) :-
  label(St,_,LS), head_atom(St,H), head_args(H,D), nonhead_var(St,V).

% falsify(A,T): T is the literal that holds if the body literal with
% atom A is false, or if the head atom A is true
falsify(A,format("not {}",(original(node(A)),()))) :- body_lit(_,_,A,pos).
falsify(A,original(node(A))) :- body_lit(_,_,A,neg).
falsify(A,original(node(A))) :- head_atom(St,A), rule(St).

% ---------------------------------------------------------------------
% The rewriting of each rule r (section rule(St))
% ---------------------------------------------------------------------

text(rule(St),(0,0),format("%* BDG rule {}: {} *%",(LS,(original(node(St)),()))))
  :- label(St,_,LS), header=1.

% Ensure satisfiability: r is satisfied by every assignment of its
% variables to domain values. An assignment is guessed by (3), and
% sat_r derived by (4) and (5) if it falsifies a body literal or
% satisfies the head. Together with (6)-(8) below, this is saturation:
% sat holds in an answer set only if it is derived for every guess.

% (3)  sat_V(d) : dom(d).
out(rule(St),(1,V),format("{} : bdg_dom({})",(T,(V,())))) :- sat_var(St,V,T).

% (4), (5)  sat_r :- sat_V(V) for each variable V of A, falsify(A).
out(rule(St),(2,A),format("bdg_sat({})",(LS,()))) :- label(St,_,LS), atom(St,A).
body((rule(St),(2,A)),1,T) :- out(rule(St),(2,A),_), var(A,V), sat_var(St,V,T).
body((rule(St),(2,A)),2,T) :- out(rule(St),(2,A),_), falsify(A,T).

% (7)  sat_V(V) :- dom(V), sat.
out(rule(St),(3,V),T) :- sat_var(St,V,T).
body((rule(St),(3,V)),1,format("bdg_dom({})",(V,()))) :- out(rule(St),(3,V),_).
body((rule(St),(3,V)),2,"bdg_sat") :- out(rule(St),(3,V),_).

% Prevent unfoundedness: each true head atom h(D) is justified by some
% rule. For each non-head variable Y, (9) guesses one value to justify
% h(D) with, and (10), (11) derive uf_r(D) if the guessed values
% falsify a body literal, i.e. if r fails to justify h(D).

% (9)  1 { uf_Y(<D,Y>) : dom(Y) } 1 :- h(D).
out(rule(St),(4,V),format("1 {{ {} : bdg_dom({}) }} 1",(T,(V,())))) :- uf_var(St,V,T).
body((rule(St),(4,V)),1,original(node(H))) :- out(rule(St),(4,V),_), head_atom(St,H).

% (10), (11)  uf_r(D) :- h(D), uf_Y(<D,Y>) for each non-head variable Y
%                        of A, falsify(A).
out(rule(St),(5,A),U) :- uf(St,U), body_lit(St,_,A,_).
body((rule(St),(5,A)),0,original(node(H))) :- out(rule(St),(5,A),_), head_atom(St,H).
body((rule(St),(5,A)),1,T) :- out(rule(St),(5,A),_), var(A,V), uf_var(St,V,T).
body((rule(St),(5,A)),2,T) :- out(rule(St),(5,A),_), falsify(A,T).

% ---------------------------------------------------------------------
% The global rules (section global)
% ---------------------------------------------------------------------

% Domain. The values of the extensional atoms of the rules, and the
% constants of the rules: dom(X) :- q(...,X,...). Unlike in the paper,
% the values of facts not used by any rule are not included, which they
% do not need to be.
text(global,(1,0),"%* BDG: domain *%") :- header=1.
out(global,(1,(A,V)),format("bdg_dom({})",(V,()))) :-
  rule(St), body_lit(St,_,A,pos), pred(A,P), edb(P), var(A,V).
body((global,(1,(A,V))),1,original(node(A))) :- out(global,(1,(A,V)),_).

% (the rank is the text of the constant if available, to avoid duplicates)
rule_constant(T) :- rule(St), atom(St,A), arg(A,T), constant(T).
const_rank(T,C) :- rule_constant(T), type(T,"number"), leaf_text(T,C).
const_rank(T,C) :- rule_constant(T), type(T,"function"), child(T,I), leaf_text(I,C).
const_rank(T,T) :- rule_constant(T), type(T,"string").
out(global,(2,C),format("bdg_dom({})",(original(node(T)),()))) :-
  const_rank(T,C), T = #min{ T' : const_rank(T',C) }.

% (2) Guess answer set candidates: { h(D) } :- dom(D). The head atom of
% the first rule of each predicate is used as generic atom h(D).
generic(P,H) :- idb(P), H = #min{ H' : rule(St), head_atom(St,H'), pred(H',P) }.

text(global,(3,0),"%* BDG: (2) guess answer set candidates *%") :- header=1, idb(_).
out(global,(3,P),format("{{ {} }}",(original(node(H)),()))) :- generic(P,H).
body((global,(3,P)),1,format("bdg_dom({})",(V,()))) :- generic(P,H), var(H,V).

% (6), (8) All rules are satisfied: sat :- sat_r1, ..., sat_rn.  :- not sat.
text(global,(4,0),"%* BDG: (6), (8) all rules are satisfied *%") :- header=1, rule(_).
out(global,(4,1),"bdg_sat") :- rule(_).
body((global,(4,1)),L,format("bdg_sat({})",(LS,()))) :- label(_,L,LS).
out(global,(4,2),none) :- rule(_).
body((global,(4,2)),1,"not bdg_sat") :- rule(_).

% (12) Every true atom is justified: :- h(D), uf_r1(D), ..., uf_rm(D).
% for the rules r1, ..., rm with head predicate h.
text(global,(5,0),"%* BDG: (12) every atom is justified *%") :- header=1, idb(_).
out(global,(5,P),none) :- generic(P,_).
body((global,(5,P)),0,original(node(H))) :- generic(P,H).
body((global,(5,P)),L,format("bdg_uf({}{})",(LS,(D,())))) :- generic(P,H),
  head_args(H,D), rule(St), head_atom(St,H'), pred(H',P), label(St,L,LS).

% Show the predicates of the input, unless it has show statements.
show_stmt :- stmt(_,St,_), type(St,"show_signature").
shown(P) :- idb(P).
shown(P) :- edb(P).
text(global,(6,P),format("#show {}/{}.",(Name,(@symbol_to_string(N),())))) :-
  not show_stmt, shown(P), P = (Name,N).
