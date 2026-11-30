# infernix:profile - the running image + the Nsight Systems CLI, for phase B only.
#
#   docker build -t infernix:profile -f Dockerfile.profile .
#
# `infernix:local-sm120a` is NOT touched: this image only adds a profiling tool on top of it, so the
# engine binary, the model and every library stay exactly as they are in production.
#
# The CUDA base image (nvidia/cuda:13.4.3-runtime-ubuntu24.04) already has NVIDIA's CUDA apt
# repository configured, so no keyring and no extra source is needed here.
# `cuda-nsight-systems-13-4` is the meta-package of the CUDA 13.4 toolkit release; it pulls
# `nsight-systems-2026.3.2` (448 MB download, ~1.5 GB installed: the CLI, its Qt libraries and the
# target injection libraries). CPU sampling is never used by this project, so no perf capability is
# needed: see anatomy-run.sh's smoke step, which runs the same flags with no extra capabilities.
FROM infernix:local-sm120a

RUN apt-get update \
    && apt-get install --yes --no-install-recommends cuda-nsight-systems-13-4 \
    && rm -rf /var/lib/apt/lists/*
