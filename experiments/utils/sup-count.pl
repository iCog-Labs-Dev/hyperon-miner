% Succeed iff the pattern has at least Limit matches.
% copy_term/2 prevents match/4 from binding variables in the caller's Pattern.
sup_at_least(_, _, Limit, true) :- number(Limit), Limit =< 0, !.
sup_at_least(Space, Pattern, Limit, true) :-
    number(Limit),
    IntLimit is ceiling(Limit),
    copy_term(Pattern, Copy),
    call_nth(match(Space, Copy, 1, _), IntLimit), !.
sup_at_least(_, _, _, false).

% Count all matches without materializing a list or binding Pattern.
sup_count_exact(Space, Pattern, Count) :-
    copy_term(Pattern, Copy),
    State = count(0),
    (   match(Space, Copy, 1, _),
        arg(1, State, N),
        N1 is N + 1,
        nb_setarg(1, State, N1),
        fail
    ;   arg(1, State, Count)
    ).
