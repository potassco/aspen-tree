% Example 2 of the paper: choose edges such that there is no triangle.
e(1,2). e(2,3). e(1,3). e(3,4). e(2,4). e(4,1).
p(A,B) :- e(A,B), not np(A,B).
np(A,B) :- e(A,B), not p(A,B).
:- p(X,Y), p(Y,Z), p(X,Z), X != Y, Y != Z, X != Z.
