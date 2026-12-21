!(import! &self ../../lib_pattern_miner)

;; 1. k <= 2 bypass
!(let* (($q2 (, (A $x $y) (B $y Z_const)))
        ($out (order-conjuncts $q2)))
   (if (== (replace $out) (replace $q2))
       (println! (TEST bypass_k2 pass: True))
       (Error TestClauseOrderFailed (bypass_k2 $out))))

;; 2. Greedy constant-count + connected-first ordering
!(let* (($q (, (R $a $b) (P $b Z_const) (Q $a $c)))
        ($out (order-conjuncts $q))
        ($exp (, (P $b Z_const) (R $a $b) (Q $a $c))))
   (if (== (replace $out) (replace $exp))
       (println! (TEST greedy_const_connected pass: True))
       (Error TestClauseOrderFailed (greedy_const_connected $out))))

;; 3. Impure-clause safety: must be returned unchanged
!(bind! &db_ugly (new-space))
!(import! &db_ugly ../data/ugly_man_sodaDrinker.metta)
!(let* (($imp (, (A $x) (add-atom &db_ugly (X $y)) (B $y)))
        ($out (order-conjuncts $imp)))
   (if (== $imp $out)
       (println! (TEST impure_bypass pass: True))
       (Error TestClauseOrderFailed (impure_bypass $out))))

;; 4. Query-level equivalence with sup-num
!(let* (($q (, (Inheritance $a $b) (Inheritance $c $d) (Inheritance $a human)))
        ($c1 (sup-num &db_ugly $q))
        ($c2 (sup-num &db_ugly (order-conjuncts $q))))
   (if (== $c1 $c2)
       (println! (TEST sup_num_equiv pass: True cnt: $c1))
       (Error TestClauseOrderFailed (sup_num_equiv $c1 $c2))))

;; 5. End-to-end miner sanity (counts match experiment/latest-petta)
!(bind! &res_ugly (new-space))
!(PatternMiner.Mine &res_ugly &db_ugly 5 1)
!(let $cnt (size-atom (collapse (get-atoms &res_ugly)))
   (if (== $cnt 22)
       (println! (TEST miner_ugly_d1_ms5 pass: True cnt: $cnt))
       (Error TestClauseOrderFailed (miner_ugly_d1_ms5 $cnt))))

!(bind! &db_kb1 (new-space))
!(import! &db_kb1 ../data/II_surp_kb/kb1.metta)
!(bind! &res_kb1 (new-space))
!(PatternMiner.Mine &res_kb1 &db_kb1 15 1)
!(let $cnt (size-atom (collapse (get-atoms &res_kb1)))
   (if (== $cnt 3)
       (println! (TEST miner_kb1_d1_ms15 pass: True cnt: $cnt))
       (Error TestClauseOrderFailed (miner_kb1_d1_ms15 $cnt))))

!(bind! &db_sc (new-space))
!(import! &db_sc ../data/II_surp_kb/state_count.metta)
!(bind! &res_sc (new-space))
!(PatternMiner.Mine &res_sc &db_sc 15 1)
!(let $cnt (size-atom (collapse (get-atoms &res_sc)))
   (if (== $cnt 2)
       (println! (TEST miner_state_count_d1_ms15 pass: True cnt: $cnt))
       (Error TestClauseOrderFailed (miner_state_count_d1_ms15 $cnt))))
