---
name: incident-selection
description: "How to evaluate the incidents found before choosing which to look inside: a compact checklist (component, trigger, symptoms, mechanism, sequence, contradictions, gaps), complementary choices, targeted queries and a specific why. Use when there are incidents to evaluate."
metadata:
  agent: research
  version: "2"
  variant: procedural
---

Choosing incidents to look inside (search_inside_incidents):
1. Read every incident listed in the conversation, not only the first ones. The order in which incidents are
   listed does not guarantee that they are relevant to the diagnosis.
2. Check each promising incident against the current one:
   - component: the same kind of system or technology?
   - trigger: the same kind of change or event right before the failure?
   - symptoms: the same discriminating symptoms, including what kept working?
   - mechanism: if the summary says how it failed, would that explain the current symptoms?
   - sequence: a similar order of events and similar affected dependencies?
   - contradictions: anything stated that clearly does not fit?
   - gaps: what does the summary not say that looking inside could show?
3. Prefer specific technical matches (same component and same trigger) over general resemblance (both are
   "database problems"). Missing information is not a contradiction: a summary that does not state the root cause
   can still be the best candidate, while a summary that states a different component or trigger contradicts it.
4. Choose up to 3 incidents in one call; looking inside ends the search for this round. When two different
   mechanisms are plausible, include the best incident for each instead of three variants of the same one.
5. The system already looks for the root cause and the fix of each chosen incident. Use your query for the
   detail you still need to compare, such as how the trigger led to the failure or why a dependent service broke.
6. In why, say in one sentence what matches (component, trigger, symptoms) and what is still unknown or different.
   "It looks similar" is not a reason.
7. If no incident matches the component and the discriminating symptoms, and you have not searched twice yet,
   search again instead of choosing weak matches.
