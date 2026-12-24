ARG OSS_CAD_SUITE_URL=https://github.com/YosysHQ/oss-cad-suite-build/releases/download/2026-12-24/oss-cad-suite-linux-x64-20261224.tgz
ARG USE_OSS_CAD_SUITE=1
ARG VERILATOR_VERSION=5.032

FROM debian:bookworm-slim AS verilator-build
ARG VERILATOR_VERSION
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    autoconf flex bison g++ make python3 perl libfl-dev help2man git curl ca-certificates tar gzip \
    && curl -fsSL "https://github.com/verilator/verilator/archive/refs/tags/v${VERILATOR_VERSION}.tar.gz" -o /tmp/verilator.tgz \
    && tar -xzf /tmp/verilator.tgz -C /tmp \
    && cd "/tmp/verilator-${VERILATOR_VERSION}" \
    && autoconf \
    && ./configure --prefix=/usr/local \
    && make -j"$(nproc)" \
    && make install \
    && rm -rf /tmp/verilator.tgz "/tmp/verilator-${VERILATOR_VERSION}" /var/lib/apt/lists/*

FROM debian:bookworm-slim AS system

# Prefer OSS CAD Suite (Yosys ≥ 0.35 + SBY + Z3) when available; fall back to apt packages.
ARG OSS_CAD_SUITE_URL
ARG USE_OSS_CAD_SUITE

RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    python3 python3-pip python3-venv python3-click perl \
    build-essential git curl ca-certificates z3 \
    && rm -rf /var/lib/apt/lists/*

# Verilator 5.032 (matches CI/local; Debian bookworm apt ships 5.006 which rejects modern SV).
COPY --from=verilator-build /usr/local/bin/verilator* /usr/local/bin/
COPY --from=verilator-build /usr/local/share/verilator /usr/local/share/verilator

RUN if [ "$USE_OSS_CAD_SUITE" = "1" ]; then \
      mkdir -p /opt && \
      curl -L --fail -o /tmp/oss-cad-suite.tgz "$OSS_CAD_SUITE_URL" && \
      tar -xzf /tmp/oss-cad-suite.tgz -C /opt && \
      rm /tmp/oss-cad-suite.tgz && \
      for tool in yosys yosys-abc yosys-smtbmc sby eqy z3 bitwuzla; do \
        [ -x "/opt/oss-cad-suite/bin/$tool" ] && ln -sf "/opt/oss-cad-suite/bin/$tool" "/usr/local/bin/$tool" || true; \
      done; \
    else \
      apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends yosys z3 && \
      git clone --depth 1 https://github.com/YosysHQ/sby.git /tmp/sby && \
      cd /tmp/sby && make install && rm -rf /tmp/sby && \
      sed -i '1s|.*|#!/usr/bin/python3|' /usr/local/bin/sby && \
      rm -rf /var/lib/apt/lists/*; \
    fi

ENV PATH="${PATH}:/opt/oss-cad-suite/bin"

FROM system AS app
WORKDIR /app

# Python deps — Community Edition (public PyPI; no Emergent account required)
COPY requirements-oss.txt /app/
RUN pip3 install --break-system-packages --no-cache-dir -r /app/requirements-oss.txt

# App code
COPY . /app/

# Non-root execution (`uid 10001`): keeps `g++`/`make` usable for Verilator C++ builds
# in `/tmp` while ensuring container fallback (`sandbox: "none"`) never runs as uid 0.
RUN groupadd --gid 10001 chipsutra \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin chipsutra \
    && mkdir -p /app/storage \
    && chown -R chipsutra:chipsutra /app/storage

VOLUME /app/storage

USER chipsutra:chipsutra
ENV PYTHONUNBUFFERED=1
EXPOSE 8001
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8001"]
