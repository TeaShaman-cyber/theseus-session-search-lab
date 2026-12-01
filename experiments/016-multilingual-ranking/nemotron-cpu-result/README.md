# Nemotron 3.5 Embed 8B CPU Q8_0 (#390)

Research only. Standard free ubuntu-24.04 hosted runner, run 46714329723,
job 142882125607, source 77546a842f7b40fa1e95d8bda4059da51f6a4853.
Artifact 15523758829 ZIP SHA256
47270fbdd8827e9ca1723c3f9d6eeb1ae2720943ea451b586773081a1a76cb1c.
ZIP and each manifest member checked independently; original SHA256SUMS retained.
Model/runtime pins and exact command in .github/workflows/nemotron-cpu-research.yml.
No external inference calls, paid runner, private inputs or production changes.

54 vectors, dimensions 4096, mean pooling and L2 normalization. All three
batches complete; independent cosine rankings and offline replay pass.
Gold IDs k3/5/8 28/31/32 of 32; complete packets 12/15/16 of 16.
Cloud control source 3306e45fd8315b7c05e4ce345d69f9f8db1b903d
(archive nemotron-result); paired k5 gold 16 ties, vector cosine mean
0.99984855, min 0.99966946, top8 exact order 11/18, top5 sets 15/18.
The cloud provider's exact implementation is not independently known;
comparison is empirical, not a pure controlled quantization ablation.
Absent control still eight irrelevant candidates. Small reused fixture only.

4 vCPU AMD EPYC 9V45, MemTotal 16760320000 bytes, model 8458438144
bytes, server VmHWM 8655396 KiB, swap used zero at both snapshots.
Model fetch 71.69s, health readiness 2s, batch request wall sum 60.344s,
client wall 61.42s including scoring and serialization. Disk free before
90.91 GB and after download 82.39 GB. Btrfs not needed. No model weights
stored in Git or artifact. No claim about full corpus throughput.
