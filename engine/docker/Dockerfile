# Build environment for Pandy Studio's slicing engine. Bambu Studio 02.09.02.65 for Linux is built with
# GCC 13.3 on Ubuntu 24.04 (its binary says "GCC: (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0"), so the engine is built
# with that same compiler and C++ library, natively for x86-64 and with Ubuntu's matching cross compiler for arm64.
# Everything comes from Ubuntu's archive as it was on one day (snapshot.ubuntu.com): the archive itself only keeps the
# newest compiler, which is no longer that one. To move to a later day, change both lines, then check the compiler's
# version and the checksum below, and compare the engines' G-code again.
FROM ubuntu@sha256:ac3a3d13e90c660a1cb3e89ec695533399f7378dc1ae5fbdc28eb5781d561594
ARG SNAPSHOT=20261107T100000Z
# The base image has no certificates to check the site's with, so they are fetched first, on the archive's own signature
# alone. apt checks that signature for every package.
RUN sed -i "s#^URIs: .*#URIs: https://snapshot.ubuntu.com/ubuntu/$SNAPSHOT/#" /etc/apt/sources.list.d/ubuntu.sources \
    && apt-get -o Acquire::https::Verify-Peer=false update \
    && apt-get -o Acquire::https::Verify-Peer=false install -y --no-install-recommends ca-certificates
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        build-essential gcc-13 g++-13 gcc-13-aarch64-linux-gnu g++-13-aarch64-linux-gnu \
        libc6-dev-arm64-cross binutils-aarch64-linux-gnu \
        cmake ninja-build autoconf automake libtool m4 pkg-config file patch git ca-certificates curl \
        python3 perl texinfo gettext \
        libgl-dev libglu1-mesa-dev libegl-dev libglew-dev libglfw3-dev libwxgtk3.2-dev libgtk-3-dev libdbus-1-dev \
        libavcodec-dev libavutil-dev libswscale-dev libswresample-dev libgstreamer1.0-dev libgstreamer-plugins-base1.0-dev libwebkit2gtk-4.1-dev libsecret-1-dev libudev-dev libosmesa6-dev libtiff-dev \
    && rm -rf /var/lib/apt/lists/*
# GUI headers above are only compiled against, never linked: the engine keeps the CLI's plate code (in the GUI
# sources) and traps every GUI symbol it does not need (see engine/README.md).
# wxWidgets' GTK port is compiled for arm64 against the GTK 3 headers above (the engine links no GTK: the phone has
# no display). They are architecture-independent except glib's glibconfig.h, taken from Ubuntu's arm64 package.
# OpenSSL and curl also come from Ubuntu's arm64 packages: upstream's recipe cannot cross-compile OpenSSL, and the
# engine only references them from the CLI's network code, which it never runs (traps).
RUN dpkg --add-architecture arm64 \
    && sed -i 's/^Types: deb$/Types: deb\nArchitectures: amd64/' /etc/apt/sources.list.d/ubuntu.sources \
    && printf 'Types: deb\nURIs: https://snapshot.ubuntu.com/ubuntu/%s/\nSuites: noble noble-updates noble-security\nComponents: main universe\nArchitectures: arm64\nSigned-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n' "$SNAPSHOT" > /etc/apt/sources.list.d/ports.sources \
    && apt-get update && cd /tmp && apt-get download libglib2.0-dev:arm64 libssl-dev:arm64 libcurl4-openssl-dev:arm64 \
    && for d in *_arm64.deb; do dpkg -x $d /opt/arm64-glib; done && rm -f /tmp/*.deb && rm -rf /var/lib/apt/lists/* \
    && test -f /opt/arm64-glib/usr/lib/aarch64-linux-gnu/glib-2.0/include/glibconfig.h
# Unsuffixed cross tool names for the autotools recipes (they call <prefix>-gcc).
RUN for t in gcc g++ cpp gcc-ar gcc-nm gcc-ranlib; do ln -sf /usr/bin/aarch64-linux-gnu-$t-13 /usr/bin/aarch64-linux-gnu-$t; done
RUN gcc --version | head -1 && aarch64-linux-gnu-g++-13 --version | head -1
# Headers for the arm64 compiler's plugin (engine/x86-conversions), of exactly this compiler's build. Unpacked, not
# installed: only the compiler's own files may be in its folders.
RUN cd /tmp && [ "$(dpkg-query -W -f '${Version}' g++-13-aarch64-linux-gnu)" = 13.3.0-6ubuntu2~24.04.1cross1 ] \
    && apt-get update && apt-get download gcc-13-plugin-dev-aarch64-linux-gnu libgmp-dev libmpfr-dev libmpc-dev \
    && echo "28b2d9cbb658816a6d837192cb962e3af749cfb9770befd35c91163a6b6854a0  $(ls gcc-13-plugin-dev-*.deb)" | sha256sum -c - \
    && for d in *.deb; do dpkg -x $d /opt/gcc-plugin; done \
    && rm -f *.deb && rm -rf /var/lib/apt/lists/*
# For check.sh: what this image was built from. With another day as a build argument that wouldn't be true.
COPY Dockerfile /etc/pandy-studio-Dockerfile
RUN chmod 644 /etc/pandy-studio-Dockerfile && grep -qx "ARG SNAPSHOT=$SNAPSHOT" /etc/pandy-studio-Dockerfile
