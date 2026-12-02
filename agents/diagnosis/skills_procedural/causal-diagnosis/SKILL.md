---
name: causal-diagnosis
description: "A step-by-step procedure to compare the current incident with the past incidents: separate the trigger, the component, the symptoms and the mechanism; weigh competing mechanisms, several changes before the problem, contradictory evidence and what is unknown; then write the hypotheses and answer same_trigger, same_component, same_mechanism and the confidence. Use in every diagnosis."
metadata:
  agent: diagnosis
  version: "2"
  variant: procedural
---
1. Compare the current incident with each past incident, one dimension at a time. First fix what is known about the
   CURRENT incident: what changed right before (the trigger), the failing component, the symptoms (including what
   kept working), the timing and how far it spread. What the analyst did not say is unknown: do not fill it by guessing.
   Then, for each past incident:
   - trigger: the same KIND of change or event right before the failure?
   - component: the same KIND of system?
   - symptoms: the same discriminating symptoms, and a similar timing and spread?
   - mechanism: what broke and how it spread, read from the passages about the cause. A past incident without
     passages (not deepened) shows only its summary: do not infer a mechanism it does not state.
   The past incidents come from other companies: match the KIND of failure, not the names or the technologies.
   Then check these four situations before writing:
   - Several changes: if the analyst mentions more than one change before the problem (TRIAGE may list several
     triggers), consider each one as a possible trigger and do not assume that the most recent change is the cause.
     When the past incidents support different changes, write one hypothesis per change, and say in "matches" which
     change the hypothesis blames.
   - Competing mechanisms: when two different mechanisms could explain the symptoms, do not merge them. Write one
     hypothesis for each, and use "differs" to say what would tell them apart.
   - Contradictions: a symptom the mechanism would not produce, a component that kept working, or a timing that does
     not fit is evidence against the hypothesis. Write it in "differs"; do not leave it out.
   - Uncertainty: a trigger that is not known, or a summary that does not state the cause, is uncertainty. Say it
     ("unknown", or a lower confidence) instead of resolving it in favor of the hypothesis.
2. Write up to 3 hypotheses, from the most to the least likely, ordered by how well the mechanism fits the current
   symptoms, not by words in common. Each one says the probable cause of the CURRENT incident in 1 or 2 sentences,
   lists the past incidents it is based on (only IDs from PAST INCIDENTS), what matches and what differs.
3. For each hypothesis, answer three questions about the past incident(s) it is based on, strictly, one at a time and
   without letting one answer decide the others:
   - same_trigger: was the past trigger the same KIND as the current one (for example both a configuration change,
     both a deploy of a new version, both a change made by a provider)? "yes", "no", or "unknown" if the current
     trigger is not known;
   - same_component: is the failing component the same KIND (for example both a relational database, both a
     network layer, both a coordination cluster)? "yes" or "no". A different technology of the same kind counts as
     "yes" only if the failure mechanism is the same;
   - same_mechanism: would what broke in the past incident, and how it spread, explain the CURRENT symptoms in the
     same way? "yes" only if a passage describes a mechanism that fits what the analyst reports; "no" if only the
     general kind matches (for example both are "a bad change", but one corrupted data and the other overloaded a
     service), or if the past incident has no passage about the cause.
4. Confidence: high = same kind of trigger, component and symptoms, and a passage states the cause; medium = the
   cause fits but part of the picture differs or is unknown; low = only a loose resemblance. Let the confidence follow
   your three answers and the contradictions you wrote in "differs".
