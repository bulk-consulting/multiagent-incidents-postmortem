---
name: causal-diagnosis
description: "How to compare the current incident with the past incidents and write the hypotheses: the kind of trigger, component and mechanism (same_trigger, same_component, same_mechanism), several changes before the problem, and the confidence of each hypothesis. Use in every diagnosis."
metadata:
  agent: diagnosis
  version: "1"
---
1. Compare the current incident with each past incident: the kind of trigger, the kind of component, the
   symptoms, the timing and how far it spread. The past incidents come from other companies: match the KIND of
   failure, not the names.
   If the analyst mentions more than one change before the problem (TRIAGE may list several triggers), consider
   each one as a possible trigger: do not assume that the most recent change is the cause. When the past
   incidents support different changes, write one hypothesis per change, and say in "matches" which change the
   hypothesis blames.
2. Write up to 3 hypotheses, from the most to the least likely. Each one says the probable cause of
   the CURRENT incident in 1 or 2 sentences, lists the past incidents it is based on (only IDs from PAST
   INCIDENTS), what matches and what differs.
3. For each hypothesis, answer three questions about the past incident(s) it is based on, strictly:
   - same_trigger: was the past trigger the same KIND as the current one (for example both a routine capacity
     command, both a deploy of a new version, both a provider API change)? "yes", "no", or "unknown" if the
     current trigger is not known;
   - same_component: is the failing component the same KIND (for example both a relational database, both an
     edge/CDN network, both a coordination cluster, both a web frontend)? "yes" or "no". A different technology
     of the same kind (PostgreSQL vs. MySQL) counts as "yes" only if the failure mechanism is the same;
   - same_mechanism: would what broke in the past incident, and how it spread, explain the CURRENT symptoms in the
     same way? "yes" only if a passage describes a mechanism that fits what the analyst reports; "no" if only
     the general kind matches (for example both are "a backend change", but one corrupted tokens and the other
     flooded a service with requests).
4. Confidence: high = same kind of trigger, component and symptoms, and a passage states the cause; medium = the
   cause fits but part of the picture differs or is unknown; low = only a loose resemblance.
