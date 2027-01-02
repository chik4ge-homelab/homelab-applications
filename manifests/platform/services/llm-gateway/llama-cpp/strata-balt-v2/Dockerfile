FROM nvidia/cuda:13.2.0-runtime-ubuntu24.04@sha256:7fada70c5ed1b85cb3c15b53f51300fdacff1c31466a20e4f2b29ad952fd63a2
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PATH=/opt/venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates curl unzip && rm -rf /var/lib/apt/lists/*
RUN set -eux; mkdir -p /runtime/engine /runtime/serve; cd /tmp; \
    curl -fL --retry 5 -o base.zip https://github.com/hiruhiru2005/sync-strata/releases/download/v0.3.0/engine-0.3.0-linux.zip; \
    echo 'f6b997110019a7a34db77d61a884a27e87de8ead164cef840e4746aec4c1b3e2  base.zip' | sha256sum -c -; \
    curl -fL --retry 5 -o cuda.zip https://github.com/hiruhiru2005/sync-strata/releases/download/v0.3.0/engine-cuda13-m5n-0.3.0-linux.zip; \
    echo 'd7f1db43d826a0b81bf2a8ac013190802459f2fc8571b627d728799d5c64c57d  cuda.zip' | sha256sum -c -; \
    unzip -q base.zip 'serve/*' -d /runtime; unzip -qj cuda.zip 'bin/*' -d /runtime/engine; \
    chmod +x /runtime/engine/strata /runtime/engine/strata-device /runtime/engine/strata-vision; \
    python3 -m venv /opt/venv; /opt/venv/bin/pip install --no-cache-dir -r /runtime/serve/requirements.txt; \
    rm base.zip cuda.zip
ENTRYPOINT ["/opt/venv/bin/python","-s","/runtime/serve/serve/server.py"]
