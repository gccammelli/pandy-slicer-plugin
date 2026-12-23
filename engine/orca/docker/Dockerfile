# Orca 2.5.4's Ubuntu 24.04 release reports Clang/LLD 18.1.3 and GCC 14.2.0
# in its ELF .comment section. Keep this separate from Bambu's GCC 13 image.
FROM pandy-studio-build
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    clang-18 lld-18 g++-14 g++-14-aarch64-linux-gnu \
    && rm -rf /var/lib/apt/lists/*
RUN clang++-18 --version && g++-14 --version && aarch64-linux-gnu-g++-14 --version
