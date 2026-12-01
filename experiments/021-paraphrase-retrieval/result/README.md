# Cross-lingual paraphrase diagnostic (#390)

Research only. GitHub Actions run 46722619862, source 8041891b5777120c8b167926de05b9bb095cd46a. Three standard CPU jobs succeeded. Frozen query pairs SHA256 40f5d67ca246ef70c6d32868b07d0056c5a6ebb34fcc7cf60f22787d60c81932. Original 020 corpus, 40 documents, 16 positive queries from 8 paired scenarios and four absent queries. Queries omit opaque identifiers; comparative scope cues are potentially ambiguous. Gold is inherited intended case, not unique scope adjudication. The same experimenter authored both languages; the counterpart is reference query expansion, NOT an Azure or other machine translation result or a proven upper bound. Symmetric translated-only aggregate equals original by construction. Original and opposite-language lexical rankings are fused with fixed RRF; additional hybrid arm fuses that result with dense ranking. Equal final k, not equal compute or intermediate candidate budget. No tuned thresholds.

| Arm | Complete k3/k5/k8 of 16 |
|---|---|
| native recall original | 0/0/1 |
| native recall reference counterpart | 0/0/1 |
| native recall bilingual | 8/10/12 |
| Nemotron dense | 16/16/16 |
| Nemotron + original lexical | 2/13/16 |
| Nemotron + bilingual lexical | 13/14/16 |
| Qwen4 dense | 12/16/16 |
| Qwen4 + original lexical | 1/14/15 |
| Qwen4 + bilingual lexical | 13/13/16 |
| Harrier06 dense | 6/10/16 |
| Harrier06 + original lexical | 0/3/11 |
| Harrier06 + bilingual lexical | 10/14/15 |

All dense and hybrid arms produce k false candidates per absent query. Bilingual expansion increases absent-control candidates vs original recall. A strong dense model can be hurt by unconditional fusion. No model selection, independent historical qualification, relation judgment or sufficiency decision. Compare actual machine translation quality and query privacy before adopting a translator. Microsoft Azure Translator F0 advertises 2M characters/month (https://azure.microsoft.com/en-us/pricing/details/translator/); exe.dev Azure CLI login unavailable and no observed native translator integration. No Azure resource or actual translation call made.

Only new query vectors computed. Document vectors reused from exact frozen 020 receipts; request identity, response hash, model and dimensions verified; same model revision, weights, prefixes, normalization, pooling and llama.cpp version. Independent ranking and offline replay pass. ZIP digest and manifest members verified:
- Nemotron 15529825105 c12aae8651cc086e9364116ea39bb5c210128fcb5ef4e8316b99dbb8da685fbd
- Qwen4 15527209907 7dc23bb66a3915eb4ffe1016db4859845fd48605602c1f6c22952a2bf4997f97
- Harrier06 15527920230 2568be692582d36b7bbad14d3578e1d1bad088885dd5e1238dc153b9a8be0813

No weights, private inputs, paid calls or production changes. Next independently adjudicated scope-aware tasks, real translation arm if authorized free resource is verified, and deterministic selective routing vs strongest individual baseline at equal evidence budget. Preserve original query/source and fail closed on partial coverage, missing identity, or unverified scope.
