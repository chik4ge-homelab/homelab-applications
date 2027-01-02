# Native FITQ engine source is public as of Sync-Strata v0.3.1.
# Build only the Mistral 5 Nano binary; pin the release server and vision helper.
FROM nvidia/cuda:13.5.1-devel-ubuntu24.04@sha256:eb219cfc50a7073426a21de46fdd8756394ca71ed115b6a33963536ceb199971 AS build
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake git ca-certificates libatomic1 && rm -rf /var/lib/apt/lists/*
WORKDIR /src
# The 0.3.1 source distribution omits strata-ggml. The already-pinned
# AntChonk tree contains the identical third_party/ggml/VERSION.txt revision.
RUN set -eux; git init; git remote add origin https://github.com/hiruhiru2005/sync-strata-engine.git; \
    git fetch --depth 1 origin 284a0d42f8eaf7e86644b8b8217bc3abbcf1bb30; git checkout --detach FETCH_HEAD; \
    git init /tmp/ggml-source; git -C /tmp/ggml-source remote add origin https://github.com/Makdok/antchonk.git; \
    git -C /tmp/ggml-source fetch --depth 1 origin f3f4ff1e4bf4cf74cda440563f593f9d72ad0b59; \
    git -C /tmp/ggml-source checkout --detach FETCH_HEAD; \
    cmp engine/third_party/ggml/VERSION.txt /tmp/ggml-source/engine/third_party/ggml/VERSION.txt; \
    cp -a /tmp/ggml-source/engine/third_party/strata-ggml engine/third_party/strata-ggml; rm -rf /tmp/ggml-source
COPY m5n-integration.patch /tmp/m5n-integration.patch
RUN set -eux; git apply --check /tmp/m5n-integration.patch; git apply /tmp/m5n-integration.patch; \
    g++ -std=c++20 -O1 -Iengine/src/m5n engine/tests/m5n/m5n_cgroup_memory_test.cpp -o /tmp/cgroup-test; /tmp/cgroup-test; \
    g++ -std=c++20 -O1 -Iengine/src/m5n -Iengine/include engine/tests/m5n/m5n_disk_cache_test.cpp engine/src/m5n/m5n_session_file.cpp -o /tmp/disk-test; /tmp/disk-test; \
    cmake -S engine -B build -DCMAKE_BUILD_TYPE=Release -DSTRATA_ENABLE_CUDA=ON -DSTRATA_BUILD_TESTS=OFF \
      -DSTRATA_BUILD_M5N=ON -DSTRATA_PORTABLE=ON -DSTRATA_BUILD_HY4=OFF -DSTRATA_BUILD_HY4_FLASH=OFF \
      -DSTRATA_BUILD_INKLING=OFF -DSTRATA_BUILD_LING32=OFF -DSTRATA_GEOMETRY=q4_lite '-DCMAKE_CUDA_ARCHITECTURES=86;120'; \
    cmake --build build --target strata-m5n -j2; test -x build/strata-m5n

FROM nvidia/cuda:13.5.1-runtime-ubuntu24.04@sha256:3cc4d3a61405857af7a8454514808b8b7b54ff5382a0aeab99eeabe1b2512b5e
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PATH=/opt/venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates curl unzip patch && rm -rf /var/lib/apt/lists/*
RUN set -eux; mkdir -p /runtime/engine /runtime/serve; cd /tmp; \
    curl -fL --retry 5 -o base.zip https://github.com/hiruhiru2005/sync-strata/releases/download/v0.3.1/engine-0.3.1-linux.zip; \
    echo '8f59e94c349d4193733e75b518f2e6172c0675b04442937d88e180b8694875be  base.zip' | sha256sum -c -; \
    curl -fL --retry 5 -o cuda.zip https://github.com/hiruhiru2005/sync-strata/releases/download/v0.3.1/engine-cuda13-m5n-0.3.1-linux.zip; \
    echo '0e5edb360efa882e2ffe92da1c76dbab380769654e322e03268353abf672d425  cuda.zip' | sha256sum -c -; \
    unzip -q base.zip 'serve/*' -d /runtime; unzip -qj cuda.zip 'bin/*' -d /runtime/engine; \
    chmod +x /runtime/engine/strata /runtime/engine/strata-device /runtime/engine/strata-vision; \
    python3 -m venv /opt/venv; /opt/venv/bin/pip install --no-cache-dir -r /runtime/serve/requirements.txt; \
    rm base.zip cuda.zip
COPY --from=build /src/build/strata-m5n /runtime/engine/strata
COPY serve-031-tool-repair.patch /tmp/serve-031-tool-repair.patch
COPY test-parser-events.py /tmp/test-parser-events.py
RUN set -eux; patch -p1 -d /runtime/serve < /tmp/serve-031-tool-repair.patch; \
    PYTHONPATH=/runtime/serve /opt/venv/bin/python /tmp/test-parser-events.py; \
    missing="$(ldd /runtime/engine/strata | grep 'not found' | grep -v -E 'libcuda\.so|libnvidia' || true)"; test -z "$missing"; \
    rm -f /tmp/serve-031-tool-repair.patch /tmp/test-parser-events.py
ENTRYPOINT ["/opt/venv/bin/python","-s","/runtime/serve/serve/server.py"]
