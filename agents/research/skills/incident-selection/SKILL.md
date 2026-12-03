---
name: incident-selection
description: "How to compare the incidents found with the current one and decide which to look inside: same kind of failure, component and trigger, not just words in common. Use after find_similar_incidents returned incidents, to call search_inside_incidents or to search again."
metadata:
  agent: research
  version: "1"
---
2. Read the summaries found and compare them with the current incident: same kind of failure, same
   component, same trigger? Words in common are not enough.
3. If one of them really looks similar, call search_inside_incidents for it (and for other similar ones,
   up to 3).
4. If none looks similar, call find_similar_incidents again with other words.
