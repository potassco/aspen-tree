% Body-decoupled grounding (BDG) of tight normal programs.
%
% Prototype of the reduction R of Figure 1 of
%
%   V. Besin, M. Hecher, S. Woltran: Body-Decoupled Grounding via
%   Solving: A Novel Approach on the ASP Bottleneck. IJCAI 2022.
%
% The input is a clingo program consisting of facts, normal rules and
% integrity constraints, whose bodies consist of (default negated)
% atoms and comparisons over variables and constants. The program is
% rewritten into a non-ground disjunctive program over the domain
% predicate bdg_dom/1, whose grounding is R(Pi), e.g. via
%
%   aspen transform prog.lp -l clingo -f bdg.lp | clingo -n 0
%
% (--control-options='-c header=0' leaves out the comments). Each rule r is
% replaced by its rules (3)-(5), (7) and (9)-(11), and the rules (2),
% (6), (8) and (12), as well as the rules computing the domain, are
% appended to the end of the program. Facts are kept as they are.
%
% Auxiliary atoms (L is the number of rule r, in order of appearance):
%
%   bdg_dom(d)                 d is a domain value
%   bdg_sat                    sat
%   bdg_sat(L)                 sat_r
%   bdg_sat_var(L,"X",d)       sat_X(d) of rule r
%   bdg_uf(L,D)                uf_r(D), for the head values D
%   bdg_uf_var(L,D,"Y",d)      uf_Y(<D,d>) of rule r
%
% The domain dom(Pi) consists of the values of the facts of the
% predicates that occur in no rule head, and of the constants of the
% rules (Pi is assumed to have only variables in rules in the paper).

#include "@aspen/clingo/derived_predicates/symbol_signature.lp".

% ---------------------------------------------------------------------
% Statements
% ---------------------------------------------------------------------

stmt(S,St,I) :- source_root(S,Root), child(Root,St), type(St,_),
  named_child_index(St,I).

has_body(St) :- stmt(_,St,_), child(St,B), field(B,"body").

% the atom of a head consisting of a single positive literal
head_atom(St,A) :- stmt(_,St,_), type(St,"rule"),
  child(St,H), field(H,"head"), type(H,"literal"),
  not sign(H), child(H,A), field(A,"atom"), type(A,"symbolic_atom").

sign(N) :- child(N,C), field(C,"sign").

% body literals with their atom (or comparison) and polarity
body_lit(St,L,A,pos) :- body_lit(St,L,A), not sign(L).
body_lit(St,L,A,neg) :- body_lit(St,L,A),
  child(L,G), field(G,"sign"), type(G,"default_negation").
body_lit(St,L,A) :- stmt(_,St,_), child(St,B), field(B,"body"),
  child(B,L), type(L,"body_literal"),
  child(L,A), field(A,"atom"), type(A,("symbolic_atom";"comparison")).

fact(St) :- head_atom(St,_), not has_body(St).

% the statements rewritten by BDG, numbered in order of appearance
rule(St) :- head_atom(St,_), has_body(St).
rule(St) :- stmt(_,St,_), type(St,"integrity_constraint").

label(St,L,@symbol_to_string(L)) :- rule(St), stmt(S,St,I),
  L = #count{ S',I' : rule(St'), stmt(S',St',I'), (S',I') <= (S,I) }.

% ---------------------------------------------------------------------
% Atoms, terms, variables and predicates
% ---------------------------------------------------------------------

atom(St,A) :- head_atom(St,A).
atom(St,A) :- body_lit(St,_,A,_).

% the arguments of atoms and comparisons
args(A,Ts) :- atom(_,A), type(A,"symbolic_atom"),
  child(A,Ts), field(Ts,"arguments"), type(Ts,"terms").
arg(A,T) :- args(A,Ts), child(Ts,T), type(T,_).
arg(A,T) :- atom(_,A), type(A,"comparison"), child(A,T), type(T,Ty),
  Ty != "relation".

constant(T) :- arg(_,T), type(T,("number";"string")).
constant(T) :- arg(_,T), type(T,"function"),
  #false: child(T,C), field(C,"arguments").

var(A,V) :- arg(A,T), type(T,"variable"), leaf_text(T,V).

rvar(St,V) :- atom(St,A), var(A,V).
head_var(St,V) :- head_atom(St,A), var(A,V).

pred(A,P) :- atom(_,A), type(A,"symbolic_atom"), symbol_signature(A,P).

idb(P) :- rule(St), head_atom(St,A), pred(A,P).
edb(P) :- atom(_,A), pred(A,P), not idb(P).

% ---------------------------------------------------------------------
% Restrictions of the prototype
% ---------------------------------------------------------------------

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

% tightness, on the level of predicates
dep(P,Q) :- rule(St), head_atom(St,H), pred(H,P),
  body_lit(St,_,A,pos), pred(A,Q), idb(Q).
reach(P,Q) :- dep(P,Q).
reach(P,R) :- reach(P,Q), dep(Q,R).
aspen(exception(node(St),"BDG: the program is not tight (positive cycle through this rule).")) :-
  rule(St), head_atom(St,H), pred(H,P), body_lit(St,_,A,pos), pred(A,Q),
  reach(Q,P).

% ---------------------------------------------------------------------
% Lists of texts
% ---------------------------------------------------------------------
%
% list(Id,L) is the list of the texts T of item(Id,R,T), ordered by
% their ranks R, which are given by key(Id,R). The keys must not
% depend on the texts, which in turn may depend on lists: this keeps
% the recursion positive (the @aspen make_list query uses an
% aggregate over the elements, which does not terminate when lists
% are nested this way).

list_succ(Id,R,R') :- key(Id,R), key(Id,R'), R < R',
  #false: key(Id,R''), R < R'', R'' < R'.
list_from(Id,R,(T,())) :- key(Id,R), item(Id,R,T),
  #false: key(Id,R'), R < R'.
list_from(Id,R,(T,L)) :- list_succ(Id,R,R'), list_from(Id,R',L), item(Id,R,T).
list(Id,L) :- list_from(Id,R,L), #false: key(Id,R'), R' < R.

% ---------------------------------------------------------------------
% Text building blocks
% ---------------------------------------------------------------------

% the literal falsifying a body literal, or satisfying the head
falsify(A,format("not {}",(original(node(A)),()))) :- body_lit(_,_,A,pos).
falsify(A,original(node(A))) :- body_lit(_,_,A,neg).
falsify(A,original(node(A))) :- head_atom(St,A), rule(St).

% assignment atoms sat_X(D_X) of rule r
sat_var(St,V,format("bdg_sat_var({0},\"{1}\",{1})",(LS,(V,()))))
  :- label(St,_,LS), rvar(St,V).

% the head values D of uf_r(D), and the atoms uf_r(D) and uf_Y(<D,d>)
uf_key(St,format("{},{}",(LS,(original(node(Ts)),())))) :-
  label(St,_,LS), head_atom(St,A), args(A,Ts).
uf_key(St,LS) :- label(St,_,LS), head_atom(St,A), not args(A,_).
uf(St,format("bdg_uf({})",(K,()))) :- uf_key(St,K).
nonhead_var(St,V) :- rule(St), head_atom(St,_), rvar(St,V), not head_var(St,V).
uf_var(St,V,format("bdg_uf_var({0},\"{1}\",{1})",(K,(V,()))))
  :- uf_key(St,K), nonhead_var(St,V).

% generic variables X1,...,Xn and domain atoms for predicates of arity n
arity(N) :- idb((_,N)), N > 0.
key(vars(N),I;dom(N),I) :- arity(N), I = 1..N.
item(vars(N),I,format("X{}",(@symbol_to_string(I),()))) :- key(vars(N),I).
item(dom(N),I,format("bdg_dom(X{})",(@symbol_to_string(I),()))) :- key(dom(N),I).
vars(N,join(",",L)) :- list(vars(N),L).
dom(N,join(", ",L)) :- list(dom(N),L).

% the generic atom p(X1,...,Xn) of predicate p/n
gen_atom((P,0),P) :- idb((P,0)).
gen_atom((P,N),format("{}({})",(P,(VS,())))) :- idb((P,N)), vars(N,VS).

% ---------------------------------------------------------------------
% Rewriting of the rules
% ---------------------------------------------------------------------

#const header=1.

key(rule(St),(0,0)) :- rule(St), header=1.
item(rule(St),(0,0),format("%* BDG rule {}: {} *%",(LS,(original(node(St)),()))))
  :- label(St,_,LS).

% (3) guess the assignment of each variable
key(rule(St),(1,V)) :- rule(St), rvar(St,V).
item(rule(St),(1,V),format("{} : bdg_dom({}).",(T,(V,())))) :- sat_var(St,V,T).

% (4), (5) the rule is satisfied by the assignment
key(sat(St,A),(0,V)) :- rule(St), atom(St,A), var(A,V).
key(sat(St,A),(1,0)) :- rule(St), atom(St,A).
item(sat(St,A),(0,V),T) :- key(sat(St,A),(0,V)), sat_var(St,V,T).
item(sat(St,A),(1,0),T) :- key(sat(St,A),(1,0)), falsify(A,T).

key(rule(St),(2,A)) :- rule(St), atom(St,A).
item(rule(St),(2,A),format("bdg_sat({}) :- {}.",(LS,(join(", ",L),()))))
  :- label(St,_,LS), list(sat(St,A),L).

% (7) saturation
key(rule(St),(3,V)) :- rule(St), rvar(St,V).
item(rule(St),(3,V),format("{} :- bdg_dom({}), bdg_sat.",(T,(V,())))) :- sat_var(St,V,T).

% (9) guess the assignment of the non-head variables for justifying the head
key(rule(St),(4,V)) :- nonhead_var(St,V).
item(rule(St),(4,V),format("1 {{ {} : bdg_dom({}) }} 1 :- {}.",(T,(V,(original(node(H)),())))))
  :- uf_var(St,V,T), head_atom(St,H).

% (10), (11) the rule fails to justify the head under the assignment
key(uf(St,A),(0,0)) :- rule(St), head_atom(St,_), body_lit(St,_,A,_).
key(uf(St,A),(1,V)) :- key(uf(St,A),(0,0)), var(A,V), nonhead_var(St,V).
key(uf(St,A),(2,0)) :- key(uf(St,A),(0,0)).
item(uf(St,A),(0,0),original(node(H))) :- key(uf(St,A),(0,0)), head_atom(St,H).
item(uf(St,A),(1,V),T) :- key(uf(St,A),(1,V)), uf_var(St,V,T).
item(uf(St,A),(2,0),T) :- key(uf(St,A),(2,0)), falsify(A,T).

key(rule(St),(5,A)) :- key(uf(St,A),(0,0)).
item(rule(St),(5,A),format("{} :- {}.",(U,(join(", ",L),()))))
  :- uf(St,U), list(uf(St,A),L).

aspen(replace(node(St),join("\n",L))) :- rule(St), list(rule(St),L).

% ---------------------------------------------------------------------
% Global rules, appended to the end of the program
% ---------------------------------------------------------------------

key(global,(0,0)) :- header=1.
item(global,(0,0),"%* BDG: domain *%") :- key(global,(0,0)).

% the domain: the values of the facts of predicates not defined by
% rules, and the constants of the rules
key(dom_args(P,N,I),J) :- edb((P,N)), I = 1..N, J = 1..N.
item(dom_args(P,N,I),I,"X") :- key(dom_args(P,N,I),I).
item(dom_args(P,N,I),J,"_") :- key(dom_args(P,N,I),J), I != J.
key(global,(1,(P,N,I))) :- key(dom_args(P,N,I),_).
item(global,(1,(P,N,I)),format("bdg_dom(X) :- {}({}).",(P,(join(",",L),()))))
  :- key(global,(1,(P,N,I))), list(dom_args(P,N,I),L).

rule_constant(T) :- rule(St), atom(St,A), arg(A,T), constant(T).
const_text(C,C) :- rule_constant(T), type(T,"function"), child(T,I),
  leaf_text(I,C).
const_text(C,C) :- rule_constant(T), type(T,"number"), leaf_text(T,C).
const_text(T,original(node(T))) :- rule_constant(T), type(T,"string").
key(global,(2,K)) :- const_text(K,_).
item(global,(2,K),format("bdg_dom({}).",(C,()))) :- const_text(K,C).

% (2) guess answer set candidates
key(global,(3,0)) :- header=1, idb(_).
item(global,(3,0),"%* BDG: (2) guess answer set candidates *%") :- key(global,(3,0)).
key(global,(4,P)) :- idb(P).
item(global,(4,(P,0)),format("{{ {} }}.",(G,()))) :- gen_atom((P,0),G).
item(global,(4,(P,N)),format("{{ {} }} :- {}.",(G,(D,())))) :-
  gen_atom((P,N),G), dom(N,D).

% (6), (8) all rules are satisfied
key(global,(5,0)) :- header=1, rule(_).
item(global,(5,0),"%* BDG: (6), (8) all rules are satisfied *%") :- key(global,(5,0)).
key(sat,L) :- label(_,L,_).
item(sat,L,format("bdg_sat({})",(LS,()))) :- label(_,L,LS).
key(global,(6,0)) :- rule(_).
item(global,(6,0),format("bdg_sat :- {}.\n:- not bdg_sat.",(join(", ",L),())))
  :- list(sat,L).

% (12) every atom is justified
key(global,(7,0)) :- header=1, idb(_).
item(global,(7,0),"%* BDG: (12) every atom is justified *%") :- key(global,(7,0)).
key(found(P),(0,0)) :- idb(P).
item(found(P),(0,0),G) :- gen_atom(P,G).
key(found(P),(1,L)) :- idb(P), rule(St), head_atom(St,H), pred(H,P), label(St,L,_).
item(found((P,0)),(1,L),format("bdg_uf({})",(LS,()))) :-
  key(found((P,0)),(1,L)), label(_,L,LS).
item(found((P,N)),(1,L),format("bdg_uf({},{})",(LS,(VS,())))) :-
  key(found((P,N)),(1,L)), label(_,L,LS), vars(N,VS).
key(global,(8,P)) :- idb(P).
item(global,(8,P),format(":- {}.",(join(", ",L),()))) :- list(found(P),L).

% show the predicates of the input, unless it has show statements
show_stmt :- stmt(_,St,_), type(St,"show_signature").
shown(P) :- idb(P).
shown(P) :- edb(P).
key(global,(9,P)) :- not show_stmt, shown(P).
item(global,(9,P),format("#show {}/{}.",(Name,(@symbol_to_string(N),())))) :-
  key(global,(9,P)), P = (Name,N).

last(St) :- stmt(S,St,I), (S,I) = #max{ (S',I') : stmt(S',St',I') }.
aspen(append(node(St),format("\n{}",(join("\n",L),())))) :-
  last(St), rule(_), list(global,L).
