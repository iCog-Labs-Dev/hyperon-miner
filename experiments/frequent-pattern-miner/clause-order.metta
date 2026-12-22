;; Pure MeTTa greedy clause ordering for conjunction evaluation.
;; Exposes (order-conjuncts $ptrn) with no global state or space lookup overhead.

(= (co-var-in? $v $vs)
   (if (== $vs ())
       False
       (if (== $v (car-atom $vs))
           True
           (co-var-in? $v (cdr-atom $vs)))))

(= (co-union-vars $vs $acc)
   (if (== $vs ())
       $acc
       (let* (($h (car-atom $vs))
              ($nacc (if (co-var-in? $h $acc) $acc (cons-atom $h $acc))))
         (co-union-vars (cdr-atom $vs) $nacc))))

(= (co-vars $t $acc)
   (if (== (get-metatype $t) Variable)
       (if (co-var-in? $t $acc) $acc (cons-atom $t $acc))
       (if (== $t ())
           $acc
           (if (== (get-metatype $t) Expression)
               (co-vars (cdr-atom $t) (co-vars (car-atom $t) $acc))
               $acc))))

(= (co-consts $t)
   (if (== (get-metatype $t) Variable)
       0
       (if (== $t ())
           0
           (if (== (get-metatype $t) Expression)
               (+ (co-consts (car-atom $t)) (co-consts (cdr-atom $t)))
               1))))

(= (co-shared-count $vs $bound)
   (if (== $vs ())
       0
       (+ (if (co-var-in? (car-atom $vs) $bound) 1 0)
          (co-shared-count (cdr-atom $vs) $bound))))

(= (co-impure-head? $h)
   (if (== (get-metatype $h) Variable)
       False
       (or (== $h add-atom) (or (== $h remove-atom) (or (== $h change-state!)
       (or (== $h eval) (or (== $h let) (or (== $h let*)
       (or (== $h case) (or (== $h if) (or (== $h superpose)
       (or (== $h collapse) (or (== $h match) (== $h py-call))))))))))))))

(= (co-all-pure? $cs)
   (if (== $cs ())
       True
       (let $h (car-atom $cs)
         (if (== (get-metatype $h) Expression)
             (if (== $h ()) False
                 (if (co-impure-head? (car-atom $h)) False (co-all-pure? (cdr-atom $cs))))
             False))))

(= (co-annotate $cs)
   (if (== $cs ())
       ()
       (let $c (car-atom $cs)
         (cons-atom ($c (co-vars $c ()) (co-consts $c)) (co-annotate (cdr-atom $cs))))))

(= (co-better-first? $nc1 $nc2) (> $nc1 $nc2))

(= (co-pick-first-rec $items $best $rest)
   (if (== $items ())
       ($best $rest)
       (let* (($cur (car-atom $items))
              (($c1 $v1 $nc1) $cur)
              (($c2 $v2 $nc2) $best))
         (if (co-better-first? $nc1 $nc2)
             (co-pick-first-rec (cdr-atom $items) $cur (cons-atom $best $rest))
             (co-pick-first-rec (cdr-atom $items) $best (cons-atom $cur $rest))))))

(= (co-reverse $xs $acc)
   (if (== $xs ()) $acc (co-reverse (cdr-atom $xs) (cons-atom (car-atom $xs) $acc))))

(= (co-score $item $bound)
   (let* ((($c $vs $nc) $item)
          ($sh (co-shared-count $vs $bound))
          ($conn (if (> $sh 0) 1 0)))
     ($conn $sh $nc)))

(= (co-better? $s1 $s2)
   (let* ((($c1 $sh1 $nc1) $s1)
          (($c2 $sh2 $nc2) $s2))
     (if (> $c1 $c2) True
         (if (< $c1 $c2) False
             (if (> $sh1 $sh2) True
                 (if (< $sh1 $sh2) False
                     (> $nc1 $nc2)))))))

(= (co-pick-next-rec $items $bound $best $bscore $rest)
   (if (== $items ())
       ($best $rest)
       (let* (($cur (car-atom $items))
              ($cscore (co-score $cur $bound)))
         (if (co-better? $cscore $bscore)
             (co-pick-next-rec (cdr-atom $items) $bound $cur $cscore (cons-atom $best $rest))
             (co-pick-next-rec (cdr-atom $items) $bound $best $bscore (cons-atom $cur $rest))))))

(= (co-greedy $items $bound)
   (if (== $items ())
       ()
       (let* ((($best $rest_rev) (co-pick-next-rec (cdr-atom $items) $bound (car-atom $items) (co-score (car-atom $items) $bound) ()))
              ($rest (co-reverse $rest_rev ()))
              (($c $vs $nc) $best)
              ($nbound (co-union-vars $vs $bound)))
         (cons-atom $c (co-greedy $rest $nbound)))))

(= (co-order-clauses $cs)
   (let* (($items (co-annotate $cs))
          (($first $rest_rev) (co-pick-first-rec (cdr-atom $items) (car-atom $items) ()))
          ($rest (co-reverse $rest_rev ()))
          (($c0 $vs0 $nc0) $first))
     (cons-atom $c0 (co-greedy $rest $vs0))))

(= (order-conjuncts $ptrn)
   (if (== (get-metatype $ptrn) Expression)
       (if (== $ptrn ())
           $ptrn
           (if (== (car-atom $ptrn) ,)
               (let $cs (cdr-atom $ptrn)
                 (if (and (>= (size-atom $cs) 3) (co-all-pure? $cs))
                     (cons-atom , (co-order-clauses $cs))
                     $ptrn))
               $ptrn))
       $ptrn))
