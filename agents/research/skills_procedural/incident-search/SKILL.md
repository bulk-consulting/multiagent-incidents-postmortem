---
name: incident-search
description: "How to build the queries for find_similar_incidents: pick out the component, the discriminating symptoms, the known trigger and the affected dependencies, keep facts apart from guesses, and search from complementary angles. Use whenever the agent searches for past incidents."
metadata:
  agent: research
  version: "2"
  variant: procedural
---

Searching for past incidents (find_similar_incidents):
1. Before writing queries, pick out from the description and the symptoms: the affected component or technology,
   the discriminating symptoms (error types, what fails and what keeps working), the known trigger or recent
   change, and the dependent services that were affected. Keep apart what the description states as observed
   (errors, timing, confirmed changes) from causes that are only suspected, by the analyst or by the triage: a
   suspected cause is one possibility to search for, not a fact.
2. Write up to 2 queries that look at the incident from different sides, for example one with the component and
   the symptoms, and one with the trigger and the component. Two wordings of the same idea waste a query.
3. Keep the technical details (technology names, operations, error types). When the description paraphrases a
   problem, also use the usual technical term for it (for example "disk full" for "the server could not write
   files because no storage space was left").
4. Do not put a guessed cause in every query: searching only for one mechanism hides incidents with the same
   symptoms and a different cause. Do not use words that match almost any incident ("outage", "issue",
   "service down") without specific details.
5. The original description is already searched automatically (see the note below), so use your queries for
   angles it may miss, such as the trigger or a service that kept working.
6. If the incidents found do not match the component and the discriminating symptoms, search again from another
   angle with other terms; incidents already seen are left out. Search at most twice before looking inside
   incidents.
