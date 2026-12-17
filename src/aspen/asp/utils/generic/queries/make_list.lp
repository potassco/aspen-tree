% aspen_make_list(Id, L): L is the list (E1, (E2, ..., ())) of the
% elements E given by aspen_make_list_for(Id, E, R), ordered by their
% ranks R, which must be distinct for each Id.

% the index of an element, counting from the end of the list
_aspen_make_list_index(Id, E, I) :-
  aspen_make_list_for(Id, E, R),
  I = #count{ R' : aspen_make_list_for(Id, _, R'), R < R' }.

% the lists are built from their ends, prepending one element at a time
_aspen_make_list(Id, (), -1) :- aspen_make_list_for(Id, _, _).
_aspen_make_list(Id, (E, L), I+1) :-
  _aspen_make_list(Id, L, I), _aspen_make_list_index(Id, E, I+1).

aspen_make_list(Id, L) :-
  _aspen_make_list(Id, L, I), not _aspen_make_list_index(Id, _, I+1).

#defined aspen_make_list_for/3.
