# Advisory structural review pilot (#489)

CodeRabbit documents ast-grep 0.51.3; use the same release locally.
Run from the repository root with Node 22:

```sh
npm exec --yes --package=@ast-grep/cli@0.51.3 -- ast-grep test -c qa/ast-grep/sgconfig.yml --skip-snapshot-tests
python3 qa/ast-grep/check_scope.py
npm exec --yes --package=@ast-grep/cli@0.51.3 -- ast-grep scan -c qa/ast-grep/sgconfig.yml session_search
```

The first rule flags direct Python `hash(value)` calls within session_search. Python's built-in string/bytes hash is process-seeded, so it must not substitute for the existing canonical SHA-256 identity contract. Legitimate in-memory hashing and shadowed names are possible. A structural match asks for review; it is not proof of persistence or a defect. The rule does not resolve imports, aliases, dataflow or all possible unstable identity implementations.

2026-12-04 local pilot: six fixture cases PASS, no baseline matches at ac7a0bb2, temporary positive control inside session_search matched and identical control outside did not. No control files retained. No CI gate or production logic change. Hosted execution on a matching Python diff remains to be demonstrated.

Source: https://docs.coderabbit.ai/tools/ast-grep.md and https://ast-grep.github.io/guide/test-rule.

Persistent scope regression check: two positive and two excluded file controls run in a disposable directory. Broadening or shifting the glob was tested and rejected by the check.
