# Actual Azure Translator v3 control (#390)

Correction: exe.dev's bare az login absence is intentional. Canonical cloud-shell
provider adapter at 847248c93cee5f69109b020dca4c9265511e4e5c documents az-owner,
which authenticates ephemerally with a keyring-backed certificate. Live account
and inventory readback confirmed existing enabled subscription and
theseus-translator F0, North Europe. Reused documented experiment 005 token
acquisition (Cognitive Services audience) and custom-domain v3 endpoint.
No static keys, resource creation, role changes or private text sent.

On 2026-12-01/02, two batches EN->RU and RU->EN, HTTP 200 each, 10 texts each,
1265+1269 source characters, 261.868/340.238 ms request wall time. Receipt
SHA256 98c07ba0acd60a761fe71560827fcfe3e9b2bf70a0cb1199f1e8a33a3b6f8d65
frozen before retrieval; request and raw response hashes independently checked.
F0 observed; exact monthly consumption and invoice not independently queried.

Complete packages k3/k5/k8 of16 on the same 021 corpus and queries:
- Original recall 0/0/1; authored bilingual 8/10/12.
- Azure translation alone 0/0/0; actual bilingual recall 4/6/9.
- Harrier dense 6/10/16; actual Azure bilingual hybrid 8/11/15.
- Qwen4 dense 12/16/16; actual Azure bilingual hybrid 9/13/16.
- Nemotron dense 16/16/16; actual Azure bilingual hybrid 8/13/16.
All dense/hybrid absent controls remain noisy. Reference translations are not
actual provider results. Equal final k, not equal compute. Same-author synthetic
queries and ambiguous comparative scope, no real-history qualification.

Prior independent research #127/#182/#184 on different frozen historical set:
Azure plain R@10 .9 MRR .465, notranslate .9/.542222, Dynamic Dictionary
.9/.492222, reasoning-model translation 1/.753. Standard Azure NMT was not
promoted. Preserve that decision; translation is optional discovery, not
replacement of original query or evidence. No production change.

Replay: python3 -B experiments/021-paraphrase-retrieval/azure_probe.py
