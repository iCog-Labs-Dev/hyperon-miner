:- use_module(library(rbtrees)).
:- use_module(library(lists)).

%% prune_by_support_bound(+Pattern, +Matches, +Abstractions, +Minsup, -Kept)
%  Sound anti-monotone 1-clause pre-filter in SWI-Prolog for both ground
%  and non-ground stored atoms.
prune_by_support_bound(_Pattern, Matches, Abstractions, _Minsup, Abstractions) :-
    member(M, Matches),
    var(M), !.
prune_by_support_bound(Pattern, Matches, Abstractions, Minsup, Kept) :-
    collect_match_keys(Matches, PKeys, AKeys, WHKeys, WAKeys),
    keys_to_rbtree(PKeys, PredTree),
    keys_to_rbtree(AKeys, ArgTree),
    keys_to_rbtree(WHKeys, WildHeadTree),
    keys_to_rbtree(WAKeys, WildArgTree),
    ( var(Pattern) ->
        Mode = var_pat,
        PatVars = []
    ; is_list(Pattern) ->
        Mode = expr_pat,
        collect_vars_bfs(Pattern, PatVars)
    ; Mode = unknown,
      PatVars = []
    ),
    ( Mode == unknown ->
        Kept = Abstractions
    ; filter_abs(Abstractions, Mode, Pattern, PatVars,
                 PredTree, ArgTree, WildHeadTree, WildArgTree, Minsup, Kept)
    ).

keys_to_rbtree(Keys, Tree) :-
    msort(Keys, SKeys),
    rle_pairs(SKeys, Pairs),
    list_to_rbtree(Pairs, Tree).

collect_match_keys([], [], [], [], []).
collect_match_keys([M|Ms], PKeys, AKeys, WHKeys, WAKeys) :-
    ( is_list(M), M = [H|Args] ->
        length(M, K),
        ( var(H) ->
            WHKeys = [wh(K)|WHRest],
            PKeys = PRest,
            AKeys = ARest,
            WAKeys = WARest
        ; atomic(H) ->
            WHKeys = WHRest,
            PKeys = [p(H, K)|PRest],
            collect_arg_keys(Args, 0, H, K, AKeys, ARest, WAKeys, WARest)
        ; WHKeys = WHRest,
          PKeys = PRest,
          AKeys = ARest,
          WAKeys = WARest
        )
    ; WHKeys = WHRest,
      PKeys = PRest,
      AKeys = ARest,
      WAKeys = WARest
    ),
    collect_match_keys(Ms, PRest, ARest, WHRest, WARest).

collect_arg_keys([], _, _, _, ATail, ATail, WATail, WATail).
collect_arg_keys([Arg|Args], Pos, H, K, AOut, ATail, WAOut, WATail) :-
    ( var(Arg) ->
        AOut = AOut1,
        WAOut = [wa(H, K, Pos)|WAOut1]
    ; \+ is_list(Arg) ->
        AOut = [a(H, K, Pos, Arg)|AOut1],
        WAOut = WAOut1
    ; AOut = AOut1,
      WAOut = WAOut1
    ),
    Pos1 is Pos + 1,
    collect_arg_keys(Args, Pos1, H, K, AOut1, ATail, WAOut1, WATail).

rle_pairs([], []).
rle_pairs([X|Xs], Pairs) :-
    rle_count(Xs, X, 1, Pairs).

rle_count([], Cur, Cnt, [Cur-Cnt]).
rle_count([X|Xs], Cur, Cnt, Pairs) :-
    ( X == Cur ->
        Cnt1 is Cnt + 1,
        rle_count(Xs, Cur, Cnt1, Pairs)
    ; Pairs = [Cur-Cnt|Rest],
      rle_count(Xs, X, 1, Rest)
    ).

collect_vars_bfs(Pattern, Vars) :-
    bfs_loop([Pattern], Vars).

bfs_loop([], []).
bfs_loop([Front|Q], Vars) :-
    ( var(Front) ->
        Vars = [Front|VarsRest],
        bfs_loop(Q, VarsRest)
    ; is_list(Front) ->
        append(Q, Front, Q1),
        bfs_loop(Q1, Vars)
    ; bfs_loop(Q, Vars)
    ).

is_pat_var(T) :- var(T), !.
is_pat_var('Z') :- !.
is_pat_var(['S', Inner]) :- !, is_pat_var(Inner).
is_pat_var(['V', _]) :- !.

lookup_cnt(Key, Tree, Cnt) :-
    ( rb_lookup(Key, Cnt, Tree) -> true ; Cnt = 0 ).

filter_abs([], _, _, _, _, _, _, _, _, []).
filter_abs([Ab|Abs], Mode, Pattern, PatVars, PredTree, ArgTree, WHTree, WATree, Minsup, Kept) :-
    ( cand_from_ab(Mode, Pattern, PatVars, Ab, Cand),
      is_list(Cand),
      Cand = [H|Args],
      \+ is_pat_var(H),
      \+ is_list(H) ->
        length(Cand, K),
        lookup_cnt(p(H, K), PredTree, PCnt),
        lookup_cnt(wh(K), WHTree, WHCnt),
        HeadBound is PCnt + WHCnt,
        ( HeadBound >= Minsup,
          args_ok(Args, 0, H, K, WHCnt, ArgTree, WATree, Minsup) ->
            Kept = [Ab|KeptRest]
        ; Kept = KeptRest
        )
    ; Kept = [Ab|KeptRest]
    ),
    filter_abs(Abs, Mode, Pattern, PatVars, PredTree, ArgTree, WHTree, WATree, Minsup, KeptRest).

cand_from_ab(var_pat, _, _, [Cand], Cand) :- !.
cand_from_ab(expr_pat, Pattern, PatVars, Ab, Cand) :-
    same_length(PatVars, Ab),
    copy_term(Pattern-PatVars, Cand-PatVarsCopy),
    PatVarsCopy = Ab.

args_ok([], _, _, _, _, _, _, _).
args_ok([Arg|Args], Pos, H, K, WHCnt, ArgTree, WATree, Minsup) :-
    ( \+ is_pat_var(Arg), \+ is_list(Arg) ->
        lookup_cnt(a(H, K, Pos, Arg), ArgTree, ACnt),
        lookup_cnt(wa(H, K, Pos), WATree, WACnt),
        ArgBound is ACnt + WACnt + WHCnt,
        ArgBound >= Minsup
    ; true
    ),
    Pos1 is Pos + 1,
    args_ok(Args, Pos1, H, K, WHCnt, ArgTree, WATree, Minsup).
