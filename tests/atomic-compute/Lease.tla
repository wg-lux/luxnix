----------------------------- MODULE Lease -----------------------------
EXTENDS Naturals, FiniteSets
CONSTANT MaxFence
Workers == {"A", "B"}
VARIABLES up, connected, admission, owner, ttl, fence, local, results
vars == <<up, connected, admission, owner, ttl, fence, local, results>>
job == <<owner, ttl, fence, local, results>>
network == <<up, connected, admission>>

Init == /\ up = Workers /\ connected = Workers /\ admission = {}
        /\ owner = "none" /\ ttl = 0 /\ fence = 0
        /\ local = [w \in Workers |-> 0] /\ results = {}

Toggle(set, w) == IF w \in set THEN set \ {w} ELSE set \cup {w}
Network(w) ==
  /\ UNCHANGED job
  /\ \/ /\ connected' = Toggle(connected,w) /\ UNCHANGED <<up, admission>>
     \/ /\ up' = Toggle(up,w) /\ admission' = admission \ {w} /\ UNCHANGED connected
     \/ /\ w \in connected \cap up /\ admission' = admission \cup {w}
        /\ UNCHANGED <<up, connected>>
     \/ /\ admission' = admission \ {w} /\ UNCHANGED <<up, connected>>

Claim(w) ==
  /\ w \in up \cap admission /\ owner = "none" /\ results = {} /\ fence < MaxFence
  /\ owner' = w /\ ttl' = 2 /\ fence' = fence + 1
  /\ local' = [local EXCEPT ![w] = fence + 1]
  /\ UNCHANGED <<network, results>>

Valid(w) == w = owner /\ ttl > 0 /\ local[w] = fence /\ w \in up
Renew(w) == Valid(w) /\ ttl' = 2 /\ UNCHANGED <<network, owner, fence, local, results>>
Expire == ttl > 0 /\ ttl' = ttl - 1 /\ UNCHANGED <<network, owner, fence, local, results>>
Recover == /\ ttl = 0 /\ owner # "none" /\ results = {} /\ owner' = "none"
           /\ UNCHANGED <<network, ttl, fence, local, results>>

\* Old local attempts survive partitions, expiry and restart. Commit only
\* with the current database fence, even after losing admission.
Publish(w) ==
  /\ w \in up /\ local[w] > 0
  /\ IF Valid(w) THEN /\ results' = results \cup {<<w, local[w]>>} /\ ttl' = 0
                    ELSE UNCHANGED <<results, ttl>>
  /\ UNCHANGED <<network, owner, fence, local>>

Next == Expire \/ Recover \/ (\E w \in Workers : Network(w) \/ Claim(w) \/ Renew(w) \/ Publish(w))
Spec == Init /\ [][Next]_vars
OneResult == Cardinality(results) <= 1
Terminal == results # {} => (ttl = 0 /\ results = {<<owner, fence>>})
SafeStep == /\ fence' >= fence
            /\ (fence' # fence => owner' \in admission /\ owner' \in up /\ fence' = fence + 1)
            /\ (results' # results => \E w \in Workers : Valid(w) /\ results' = {<<w, fence>>})
Safety == [][SafeStep]_vars
========================================================================
