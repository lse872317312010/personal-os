; Optional arithmetic check: z3 ecosystem/tests/lease_clock.smt2
; Expected: sat sat sat unsat unsat unsat sat
; One active attempt, unchanged identity and inputs, under the write lock.
; S, H, R and T are wall-clock milliseconds. U and V are elapsed seconds
; sampled before and after waiting for the lock or reviewing the evidence.
(set-logic QF_LIRA)
(declare-const B Int)
(declare-const S Int)
(declare-const H Int)
(declare-const R Int)
(declare-const T Int)
(declare-const U Real)
(declare-const V Real)
(define-fun D () Int (+ S (* 1000 B)))
(define-fun expiry ((h Int)) Int
  (ite (< (+ h 15000) (+ D 5000)) (+ h 15000) (+ D 5000)))
(define-fun live ((t Int)) Bool (and (<= H t) (< t (expiry H))))
(assert (and (<= 1 B) (<= B 300) (<= S H) (<= H D) (<= 0 U) (<= U V)))

; Before: an earlier lease read R and elapsed sample U could authorize T.
(define-fun old () Bool (and (live R) (<= U B) (<= T D)))
(push 1)
(assert (and old (= R (- (expiry H) 1)) (= T (expiry H))))
(check-sat)
(pop 1)
(push 1)
(assert (and old (= R H) (= T (- H 1))))
(check-sat)
(pop 1)
(push 1)
(assert (and old (= T R) (> V B)))
(check-sat)
(pop 1)

; Now: every ordinary worker close checks T. Saving progress or certifying
; success also requires both budget checks. Operator reconciliation is separate.
(define-fun close-ok () Bool (and (live R) (live T)))
(define-fun advance () Bool (and old close-ok (<= V B)))
(push 1)
(assert (and close-ok (or (< T H) (>= (- T H) 15000) (>= (- T D) 5000))))
(check-sat)
(pop 1)
(push 1)
(assert (and advance (or (> (- T S) (* 1000 B)) (> V B))))
(check-sat)
(pop 1)
; Inductive step. After saving T as the next heartbeat, the lease cannot
; shrink, move past the original cap, or leave less than five seconds.
(push 1)
(assert (and advance (or (< T H) (> T D) (< (expiry T) (expiry H))
                         (> (expiry T) (+ D 5000)) (< (- (expiry T) T) 5000))))
(check-sat)
(pop 1)
; Positive control: accept an on-time checkpoint at the exact budget limit.
(assert (and advance (= H S) (= B 10) (= T D) (= V B)))
(check-sat)
