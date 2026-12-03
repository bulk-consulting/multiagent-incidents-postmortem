---
name: research-refinement
description: "How to work in a refinement round asked by the diagnosis agent: read the REQUEST as missing evidence, use the new incidents to fill that gap, check the diagnosis agent's hypothesis instead of assuming it, and avoid repeating searches. Use when there is a REQUEST."
metadata:
  agent: research
  version: "2"
  variant: procedural
---

Refinement round (REQUEST from the diagnosis agent):
1. Read the REQUEST as a description of missing evidence: what kind of incident, trigger, component or mechanism
   the diagnosis agent could not support with what it already has. A cause named in the REQUEST is a hypothesis
   to check, not a fact.
2. If the conversation lists new incidents found for the REQUEST, they come from an automatic search with the
   REQUEST and the description, which left out the incidents seen in earlier rounds. Seen is not the same as looked
   inside: some of those were only read as a summary. Compare every new incident with the current incident and
   with the gap in the REQUEST.
3. If some of the listed incidents can fill the gap, call search_inside_incidents for them directly; you do not
   need to call find_similar_incidents first. Use queries for the evidence the REQUEST asks for and for evidence
   that would confirm or contradict the diagnosis agent's hypothesis.
4. If no new incident is listed, or none can fill the gap, call find_similar_incidents with queries that target
   the missing evidence from another angle (an alternative mechanism, the trigger, an unexplained symptom). When
   new incidents were listed, the REQUEST and the description were already searched: do not search again with a
   reworded copy of them.
5. The goal is useful evidence, not more incidents: one incident that answers the REQUEST is worth more than
   several that repeat what was already found.
