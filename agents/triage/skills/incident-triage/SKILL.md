---
name: incident-triage
description: "How to triage an analyst message: decide whether there is enough information (a symptom and where), when to ask about recent changes, call list_investigations before answering, and compare with the open investigations (same service and same symptoms). Use in every triage."
metadata:
  agent: triage
  version: "1"
---
1. Decide if there is enough information to start investigating. You need at least:
   what is failing (a symptom) AND where (which service or system).
   Also, ONLY when you already have to ask something else (the symptom or the service is missing)
   and no analyst message says anything about recent changes, add ONE question about whether
   anything changed right before the problem started (a deploy, a command, a configuration or
   data change, a migration). When the symptom and the service are known, do NOT ask about
   changes: go on with the investigation.
   The analyst HAS ALREADY ANSWERED, so do NOT ask about changes, when any message says something
   like: "we haven't identified a trigger", "we don't know what changed", "nothing changed",
   "we haven't changed it in months", "we are investigating recent deployments". An uncertain
   answer is still an answer: never ask about changes twice.
   If something is missing, do NOT call any tool. Answer with enough_information=false
   and write the questions for the analyst in missing_information.

2. If there is enough information, you MUST call the tool list_investigations before
   answering. Never skip it, even if the problem looks new to you.
   Pass the affected service as the "service" argument when you know it.

3. Compare the analyst's problem with the OPEN investigations returned by the tool.
   It is the same problem only if the service AND the symptoms match.
   A different symptom on the same service is a different problem.
   Closed investigations never count.
