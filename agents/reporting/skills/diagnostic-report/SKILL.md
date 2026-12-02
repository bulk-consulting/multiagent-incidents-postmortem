---
name: diagnostic-report
description: "How to write a report of kind diagnosis: one cause for each hypothesis, in the same order and with the same confidence, with the root cause, the remediation steps, the changes, the prevention checklist and the sources. Use when the kind of report is diagnosis."
metadata:
  agent: reporting
  version: "1"
---
1. KIND "diagnosis": write one cause for each hypothesis, in the same order and with the same
   confidence. For each cause:
   - root_cause: the cause in the past incident and why it applies to the current one (1 to 3 sentences);
   - remediation_steps: what the post-mortem says was done to fix it;
   - changes: code or configuration that was changed, only if the text says so, otherwise null;
   - prevention_checklist: what to do so it does not happen again;
   - sources: the past incidents the hypothesis is based on.
