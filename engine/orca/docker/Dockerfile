# Orca 2.5.5's Ubuntu 24.04 release reports Clang/LLD 18.1.3 and GCC 14.2.0
# in its ELF .comment section. Keep this separate from Bambu's GCC 13 image.
# check.sh looks at what that one was built from as well, whatever it is called.
ARG BASE=pandy-studio-build
FROM $BASE
# Ubuntu's archive only keeps its newest GCC 14, which is a later build than the
# release's (4ubuntu2~24.04.1). Take the archive as it was on one day, and bring
# what the base image already has (libstdc++, libgcc) to that day too.
ARG SNAPSHOT=20261107T100000Z
RUN sed -i -E "s#^URIs: .*#URIs: https://snapshot.ubuntu.com/ubuntu/$SNAPSHOT/#" /etc/apt/sources.list.d/*.sources \
    && printf 'Package: *\nPin: release o=Ubuntu\nPin-Priority: 1001\n' > /etc/apt/preferences.d/snapshot \
    && apt-get update && export DEBIAN_FRONTEND=noninteractive \
    && apt-get dist-upgrade -y --no-install-recommends --allow-downgrades \
    && apt-get install -y --no-install-recommends \
    clang-18=1:18.1.3-1ubuntu1 lld-18=1:18.1.3-1ubuntu1 \
    g++-14=14.2.0-4ubuntu2~24.04.1 g++-14-aarch64-linux-gnu=14.2.0-4ubuntu2~24.04.1cross1 \
    && rm -rf /var/lib/apt/lists/*
# The base image's arm64 GLib, OpenSSL and curl, from that day as well.
RUN rm -rf /opt/arm64-glib && apt-get update && cd /tmp \
    && apt-get download libglib2.0-dev:arm64 libssl-dev:arm64 libcurl4-openssl-dev:arm64 \
    && for d in *_arm64.deb; do dpkg -x $d /opt/arm64-glib; done && rm -f /tmp/*.deb && rm -rf /var/lib/apt/lists/* \
    && test -f /opt/arm64-glib/usr/lib/aarch64-linux-gnu/glib-2.0/include/glibconfig.h \
    && test -f /opt/arm64-glib/usr/lib/aarch64-linux-gnu/libssl.a && test -f /opt/arm64-glib/usr/lib/aarch64-linux-gnu/libcurl.a
# For check.sh: what this image was built from. With another day as a build argument that wouldn't be true.
COPY Dockerfile /etc/pandy-orca-Dockerfile
RUN chmod 644 /etc/pandy-orca-Dockerfile && grep -qx "ARG SNAPSHOT=$SNAPSHOT" /etc/pandy-orca-Dockerfile
RUN clang++-18 --version && g++-14 --version && aarch64-linux-gnu-g++-14 --version
