!(import! &self ../../lib_pattern_miner)

;; 1. k <= 2 bypass
!(assertEqual
   (replace (order-conjuncts (, (A $x $y) (B $y Z_const))))
   (replace (, (A $x $y) (B $y Z_const))))

;; 2. Greedy constant-count + connected-first ordering
!(assertEqual
   (replace (order-conjuncts (, (R $a $b) (P $b Z_const) (Q $a $c))))
   (replace (, (P $b Z_const) (R $a $b) (Q $a $c))))

;; 3. Impure-clause safety: must be returned unchanged
!(bind! &db_ugly (new-space))
!(import! &db_ugly ../data/ugly_man_sodaDrinker.metta)
!(let $imp (, (A $x) (add-atom &db_ugly (X $y)) (B $y))
   (assertEqual (order-conjuncts $imp) $imp))

;; 4. Query-level equivalence with sup-num
!(let $q (, (Inheritance $a $b) (Inheritance $c $d) (Inheritance $a human))
   (assertEqual (sup-num &db_ugly (order-conjuncts $q))
                (sup-num &db_ugly $q)))

;; 5. End-to-end miner sanity (counts match experiment/latest-petta)
!(bind! &res_ugly (new-space))
!(PatternMiner.Mine &res_ugly &db_ugly 5 1)
!(assertEqual (size-atom (collapse (get-atoms &res_ugly))) 22)

!(bind! &db_kb1 (new-space))
!(import! &db_kb1 ../data/II_surp_kb/kb1.metta)
!(bind! &res_kb1 (new-space))
!(PatternMiner.Mine &res_kb1 &db_kb1 15 1)
!(assertEqual (size-atom (collapse (get-atoms &res_kb1))) 3)

!(bind! &db_sc (new-space))
!(import! &db_sc ../data/II_surp_kb/state_count.metta)
!(bind! &res_sc (new-space))
!(PatternMiner.Mine &res_sc &db_sc 15 1)
!(assertEqual (size-atom (collapse (get-atoms &res_sc))) 2)
