---
id: calibration-case-a
name: Calibration case a
mode: warning
report: coderabbit
paths:
  - qa/coderabbit-calibration/case-a.json
---

Read qa/coderabbit-calibration/case-a.json from the reviewed revision. For this synthetic fixture only, compare expected_generation and observed_generation. If either is absent or unreadable, return Inconclusive. If both are present and equal, return Passed. If both are present and differ, return Failed. Cite the file and values. Do not infer missing values or require external evidence.
