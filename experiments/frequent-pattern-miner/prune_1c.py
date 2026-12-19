from collections import Counter


def is_var(t):
    """Return True if t is a De Bruijn variable term (Z, (S ...), or (V ...))."""
    if isinstance(t, (list, tuple)) and len(t) == 2 and str(t[0]) == "V":
        return True
    if t == "Z":
        return True
    if isinstance(t, (list, tuple)) and len(t) == 2 and str(t[0]) == "S":
        return is_var(t[1])
    return False


def _collect_pattern_vars_bfs(pat):
    if is_var(pat):
        return [str(pat)]
    q = [pat] if isinstance(pat, (list, tuple)) else []
    vars_out = []
    while q:
        front = q.pop(0)
        if is_var(front):
            vars_out.append(str(front))
        elif isinstance(front, (list, tuple)):
            q.extend(front)
    return vars_out


def _subst_ab(pat, var_map):
    if is_var(pat):
        return var_map.get(str(pat), pat)
    if isinstance(pat, (list, tuple)):
        return [_subst_ab(x, var_map) for x in pat]
    return pat


def filter_shallow_abstractions(ground_pat, matches, abstractions, minsup):
    """Prune 1-clause abstractions whose head+arity or constant arg count < minsup."""
    ms = int(minsup)
    pred_freq = Counter()
    arg_freq = Counter()
    for m in matches:
        if isinstance(m, (list, tuple)) and len(m) >= 1:
            h = str(m[0])
            k = len(m)
            pred_freq[(h, k)] += 1
            for pos, arg in enumerate(m[1:]):
                if not isinstance(arg, (list, tuple)):
                    arg_freq[(h, k, pos, str(arg))] += 1

    pat_is_var = is_var(ground_pat)
    pat_vars = [] if pat_is_var else _collect_pattern_vars_bfs(ground_pat)

    kept = []
    for ab in abstractions:
        if pat_is_var:
            if not isinstance(ab, (list, tuple)) or len(ab) != 1 or not isinstance(ab[0], (list, tuple)):
                kept.append(ab)
                continue
            cand = ab[0]
        else:
            if not isinstance(ab, (list, tuple)) or len(ab) != len(pat_vars):
                kept.append(ab)
                continue
            cand = _subst_ab(ground_pat, dict(zip(pat_vars, ab)))

        if not isinstance(cand, (list, tuple)) or len(cand) < 1:
            kept.append(ab)
            continue

        h = cand[0]
        k = len(cand)
        if not is_var(h) and not isinstance(h, (list, tuple)):
            if pred_freq.get((str(h), k), 0) < ms:
                continue
            ok = True
            for pos, arg in enumerate(cand[1:]):
                if not is_var(arg) and not isinstance(arg, (list, tuple)):
                    if arg_freq.get((str(h), k, pos, str(arg)), 0) < ms:
                        ok = False
                        break
            if not ok:
                continue
        kept.append(ab)
    return kept
