% Body-decoupled grounding (BDG) of tight normal programs, as a
% meta-encoding.
%
% Prototype of the reduction R of Figure 1 of
%
%   V. Besin, M. Hecher, S. Woltran: Body-Decoupled Grounding via
%   Solving: A Novel Approach on the ASP Bottleneck. IJCAI 2022.
%
% Unlike bdg.lp, which rewrites the input program, this encoding is
% grounded and solved by plain clingo together with the reified syntax
% tree of the input program (in pure ASP, without aspen):
%
%   aspen reify prog.lp -l clingo | clingo - bdg_meta.lp -n 0
%
% The rules below are written so that grounding them yields R(Pi):
% their ground instances are the rules (2)-(12) of the paper, over
% ground atoms represented as terms atom(P,L), where P is the name of
% the predicate and L the list of argument values, e.g.
% atom("p",("1",("2",()))) for p(1,2). The answer sets correspond to
% the stable models of the input program, and show its atoms as
% atom(P,T) with a tuple T, e.g. atom("p",("1","2")).
%
% Constants are represented by their text, as pure ASP cannot convert
% the text of a number into a number. Hence only the comparisons = and
% != are supported, as the order of the texts differs from the order
% of the values (e.g. "10" < "9").
%
% The input consists of facts, normal rules and integrity constraints,
% whose bodies consist of (default negated) atoms and comparisons, and
% whose terms are variables, numbers and constants. Other input is
% reported via error(Node,Message) atoms, which are then the only atoms
% of the (single) answer set.

% =====================================================================
% Reading the input program
% =====================================================================

% stmt(St): St is a statement (comments are children of the root too)
comment("line_comment";"block_comment").
stmt(St) :- source_root(_,Root), child(Root,St), type(St,T), not comment(T).

sign(N) :- child(N,C), field(C,"sign").
has_body(St) :- stmt(St), child(St,B), field(B,"body").

% head(St,A): the head of rule St is the positive atom A
head(St,A) :- stmt(St), type(St,"rule"),
  child(St,H), field(H,"head"), type(H,"literal"), not sign(H),
  child(H,A), field(A,"atom"), type(A,"symbolic_atom").

% lit(St,A,S): St has a body literal with atom (or comparison) A and
% polarity S (pos or neg)
body_lit(St,L,A) :- stmt(St), child(St,B), field(B,"body"),
  child(B,L), type(L,"body_literal"),
  child(L,A), field(A,"atom"), type(A,("symbolic_atom";"comparison")).
lit(St,A,pos) :- body_lit(St,L,A), not sign(L).
lit(St,A,neg) :- body_lit(St,L,A), child(L,G), field(G,"sign"),
  type(G,"default_negation").

% fact(St): St is a fact; srule(St): St is a rule with a body or an
% integrity constraint
fact(St) :- head(St,_), not has_body(St).
srule(St) :- head(St,_), has_body(St).
srule(St) :- stmt(St), type(St,"integrity_constraint").

% atom_node(A): A is an atom or comparison of a statement
atom_node(A) :- head(_,A).
atom_node(A) :- lit(_,A,_).
atom_of(St,A) :- head(St,A).
atom_of(St,A) :- lit(St,A,_).

% arg(A,I,T): T is the I-th argument of atom or comparison A
terms(A,Ts) :- atom_node(A), child(A,Ts), field(Ts,"arguments"), type(Ts,"terms").
targ(Ts,T) :- terms(_,Ts), child(Ts,T), type(T,_).
tpos(T,1) :- targ(_,T), not next_sibling(_,T).
tpos(T',I+1) :- tpos(T,I), targ(Ts,T), next_sibling(T,C), next_sibling(C,T'),
  targ(Ts,T').
arg(A,I,T) :- terms(A,Ts), targ(Ts,T), tpos(T,I).

cmp_term(A,T) :- atom_node(A), type(A,"comparison"), child(A,T), type(T,Ty),
  Ty != "relation".
arg(A,1,T) :- cmp_term(A,T), not next_sibling(_,T).
arg(A,2,T) :- cmp_term(A,T), next_sibling(R,T), type(R,"relation").
op(A,O) :- atom_node(A), child(A,R), type(R,"relation"), leaf_text(R,O).

% name(A,P), arity(A,N): atom A has predicate P/N
name(A,P) :- atom_node(A), type(A,"symbolic_atom"),
  child(A,I), field(I,"name"), leaf_text(I,P).
arity(A,N) :- atom_node(A), N = #count{ I : arg(A,I,_) }.
pred(A,(P,N)) :- name(A,P), arity(A,N).

% const(T,C): T is a constant with text C; var(T,X): T is variable X
fun_args(T) :- child(T,C), field(C,"arguments").
const(T,C) :- arg(_,_,T), type(T,"number"), leaf_text(T,C).
const(T,C) :- arg(_,_,T), type(T,"function"), not fun_args(T),
  child(T,I), field(I,"name"), leaf_text(I,C).
var(T,X) :- arg(_,_,T), type(T,"variable"), leaf_text(T,X).

% avar(A,X): variable X occurs in atom A
avar(A,X) :- arg(A,_,T), var(T,X).

% variables of rules: all, those of the head, and the others
rvar(R,X) :- srule(R), atom_of(R,A), avar(A,X).
hvar(R,X) :- srule(R), head(R,H), avar(H,X).
nhvar(R,X) :- rvar(R,X), head(R,_), not hvar(R,X).
% hpos(R,X,I): head variable X of rule R is at position I of the head
hpos(R,X,I) :- srule(R), head(R,H), arg(H,I,T), var(T,X).

% sidb(P): predicate P is defined by rules
sidb(P) :- srule(R), head(R,H), pred(H,P).

% =====================================================================
% Restrictions of the prototype
% =====================================================================

error(St,"unsupported statement") :- stmt(St),
  not type(St,"rule"), not type(St,"integrity_constraint").
error(H,"unsupported head") :- type(St,"rule"), stmt(St), not head(St,_),
  child(St,H), field(H,"head").
error(C,"unsupported body element") :- stmt(St), child(St,B), field(B,"body"),
  child(B,C), type(C,_), not body_lit(St,C,_).
error(C,"unsupported classical negation") :- atom_node(A), child(A,C),
  field(C,"sign").
error(A,"unsupported pool") :- atom_node(A), child(A,C), field(C,"arguments"),
  leaf_text(C,";").
error(T,"unsupported term (only variables, numbers and constants)") :-
  arg(_,_,T), not const(T,_), not var(T,_).
error(A,"unsupported comparison (only = and !=)") :- op(A,O), O != "=", O != "!=".
error(A,"unsupported comparison chain") :- atom_node(A), type(A,"comparison"),
  2 != #count{ T : cmp_term(A,T) }.
error(T,"unsupported head argument (only variables)") :- srule(R), head(R,H),
  arg(H,_,T), not var(T,_).
error(T,"unsupported repeated head variable") :- srule(R), head(R,H),
  arg(H,I,T), arg(H,J,T'), I < J, var(T,X), var(T',X).
error(St,"unsupported fact of a predicate defined by rules") :- fact(St),
  head(St,A), pred(A,P), sidb(P).
error(A,"unsupported arity (at most 6)") :- arity(A,N), N > 6.

% safety: every variable occurs in a positive body atom
safe(R,X) :- lit(R,A,pos), type(A,"symbolic_atom"), avar(A,X).
error(St,"unsafe variable") :- stmt(St), atom_of(St,A), avar(A,X), not safe(St,X).

% tightness, checked on the level of predicates
dep(P,Q) :- srule(R), head(R,H), pred(H,P), lit(R,A,pos), pred(A,Q), sidb(Q).
reach(P,Q) :- dep(P,Q).
reach(P,Q) :- reach(P,P'), dep(P',Q).
error(R,"not tight (positive cycle through this rule)") :- srule(R), head(R,H),
  pred(H,P), lit(R,A,pos), pred(A,Q), reach(Q,P).

% only programs without errors are evaluated
ok :- not error(_,_).
rule(R) :- srule(R), ok.

% =====================================================================
% Domain, value lists and assignments
% =====================================================================

% dom(C): the domain, i.e. the constants of the program
dom(C) :- const(_,C).

% vals(N,L): L is a list of N domain values, for N up to the maximal
% arity; lval(L,I,D): D is the I-th value of L
max_len(M) :- M = #max{ 0; N : arity(_,N) }.
vals(0,()).
vals(K+1,(D,L)) :- vals(K,L), dom(D), max_len(M), K < M.
lval((D,L),1,D) :- vals(_,(D,L)).
lval((D,L),I+1,E) :- vals(_,(D,L)), lval(L,I,E).

% The variables X of an atom A are numbered by vidx(A,X,I), and an
% assignment S of them to domain values is a list of their values. Only
% assignments of the variables of single atoms are built, which is what
% bounds the size of the grounding by the arity: this is the
% decoupling of the bodies.
nvars(A,K) :- atom_node(A), K = #count{ X : avar(A,X) }.
vidx(A,X,I) :- avar(A,X), I = #count{ Y : avar(A,Y), Y <= X }.
sigma(A,S) :- nvars(A,K), vals(K,S).
% in(A,S,X,D): assignment S of atom A assigns D to X
in(A,S,X,D) :- sigma(A,S), vidx(A,X,I), lval(S,I,D).

% val(A,S,I,V): under assignment S, the I-th argument of A has value V
val(A,S,I,C) :- sigma(A,S), arg(A,I,T), const(T,C).
val(A,S,I,D) :- arg(A,I,T), var(T,X), in(A,S,X,D).

% gatom(A,S,G): G is the ground atom of A under assignment S, built
% from the last argument to the first; for a comparison, G is cmp(A,S),
% which is true if the comparison holds
inst(A,S,N+1,()) :- sigma(A,S), arity(A,N).
inst(A,S,I,(V,L)) :- inst(A,S,J,L), I = J-1, I >= 1, val(A,S,I,V).
gatom(A,S,atom(P,L)) :- name(A,P), inst(A,S,1,L).
gatom(A,S,cmp(A,S)) :- op(A,_), sigma(A,S).
true(cmp(A,S)) :- op(A,"="), val(A,S,1,V), val(A,S,2,V).
true(cmp(A,S)) :- op(A,"!="), val(A,S,1,V), val(A,S,2,W), V != W.

% the facts
true(G) :- fact(St), head(St,A), gatom(A,(),G), ok.

% =====================================================================
% (2) Guess answer set candidates
% =====================================================================

idb(P,N) :- rule(R), head(R,H), name(H,P), arity(H,N).
{ true(atom(P,L)) } :- idb(P,N), vals(N,L).

% =====================================================================
% Ensure satisfiability
% =====================================================================
%
% Each rule R is satisfied by every assignment of its variables. An
% assignment is guessed by (3), and sat(R) derived by (4) and (5) if it
% falsifies a body literal or satisfies the head; each of these rules
% only refers to the variables of one atom A, via the conditional
% literal over in(A,S,X,D). Together with (6)-(8), this is saturation:
% sat holds in an answer set only if it is derived for every guess.

% (3) sat_x(d) : d in dom
sat_var(R,X,D) : dom(D) :- rule(R), rvar(R,X).

% (4) sat_r :- sat_x1(d1), ..., sat_xk(dk), not p(d1,...,dk).
sat(R) :- rule(R), lit(R,A,pos), gatom(A,S,G), not true(G),
  sat_var(R,X,D) : in(A,S,X,D).
% (5) sat_r :- sat_x1(d1), ..., sat_xk(dk), p(d1,...,dk).
sat(R) :- rule(R), lit(R,A,neg), gatom(A,S,G), true(G),
  sat_var(R,X,D) : in(A,S,X,D).
sat(R) :- rule(R), head(R,A), gatom(A,S,G), true(G),
  sat_var(R,X,D) : in(A,S,X,D).

% (6) sat :- sat_r1, ..., sat_rn.
sat :- sat(R) : rule(R).
% (7) sat_x(d) :- sat.
sat_var(R,X,D) :- rule(R), rvar(R,X), dom(D), sat.
% (8)
:- not sat.

% =====================================================================
% Prevent unfoundedness
% =====================================================================
%
% Each true atom h(L) is justified by some rule R with head h(X). For
% each non-head variable Y of R, (9) guesses a value to justify h(L)
% with, and (10), (11) derive uf(R,L) if the guessed values falsify a
% body literal, i.e. if R fails to justify h(L).

% hinst(R,L): L are the values of a ground instance of the head of R
hinst(R,L) :- rule(R), head(R,H), gatom(H,_,atom(_,L)).

% (9) 1 { uf_y(L,d) : d in dom } 1 :- h(L).
1 { uf_var(R,L,Y,D) : dom(D) } 1 :-
  hinst(R,L), head(R,H), name(H,P), true(atom(P,L)), nhvar(R,Y).

% hsigma(R,A,L,S): S is an assignment of the variables of body atom A
% of R, which agrees with the head values L. It is built from the last
% variable of A to the first: head variables take their value from L,
% the others any value (to be chosen by uf_var).
ext(R,A,L,K+1,()) :- rule(R), lit(R,A,_), hinst(R,L), nvars(A,K).
ext(R,A,L,I,(D,S)) :- ext(R,A,L,J,S), I = J-1, I >= 1, vidx(A,X,I),
  hpos(R,X,P), lval(L,P,D).
ext(R,A,L,I,(D,S)) :- ext(R,A,L,J,S), I = J-1, I >= 1, vidx(A,X,I),
  nhvar(R,X), dom(D).
hsigma(R,A,L,S) :- ext(R,A,L,1,S).

% (10) uf_r(L) :- h(L), uf_y1(L,d1), ..., uf_yk(L,dk), not p(...).
uf(R,L) :- lit(R,A,pos), hsigma(R,A,L,S), head(R,H), name(H,P),
  true(atom(P,L)), gatom(A,S,G), not true(G),
  uf_var(R,L,Y,D) : in(A,S,Y,D), nhvar(R,Y).
% (11) uf_r(L) :- h(L), uf_y1(L,d1), ..., uf_yk(L,dk), p(...).
uf(R,L) :- lit(R,A,neg), hsigma(R,A,L,S), head(R,H), name(H,P),
  true(atom(P,L)), gatom(A,S,G), true(G),
  uf_var(R,L,Y,D) : in(A,S,Y,D), nhvar(R,Y).

% (12) :- h(L), uf_r1(L), ..., uf_rm(L).
:- idb(P,N), vals(N,L), true(atom(P,L)),
   uf(R,L) : rule(R), head(R,H), name(H,P), arity(H,N).

% =====================================================================
% Output
% =====================================================================

% tup(L,T): T is the tuple of the values of list L
tup((),()) :- vals(0,()).
tup((A,()),(A,)) :- vals(1,(A,())).
tup((A,(B,())),(A,B)) :- vals(2,(A,(B,()))).
tup((A,(B,(C,()))),(A,B,C)) :- vals(3,(A,(B,(C,())))).
tup((A,(B,(C,(D,())))),(A,B,C,D)) :- vals(4,(A,(B,(C,(D,()))))).
tup((A,(B,(C,(D,(E,()))))),(A,B,C,D,E)) :- vals(5,(A,(B,(C,(D,(E,())))))).
tup((A,(B,(C,(D,(E,(F,())))))),(A,B,C,D,E,F)) :-
  vals(6,(A,(B,(C,(D,(E,(F,()))))))).

#show.
#show error/2.
#show atom(P,T) : true(atom(P,L)), tup(L,T).
