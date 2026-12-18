FROM pytorch/pytorch:2.14.0-cuda13.0-cudnn9-runtime@sha256:9c99fafa01edfaa3d16da8c209b38b5970bb6fd6e72725ef60efc901489f70c6

COPY requirements.txt /opt/mistral5-nano/requirements.txt
RUN python -m pip install --break-system-packages --no-cache-dir \
    -r /opt/mistral5-nano/requirements.txt

COPY serve.py tools.py kv.py streaming.py vision.py dma.py fast_ops.py \
    decode_window.py expert_lru.py mixed_prefill.py stable_index.py /opt/mistral5-nano/
ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "/opt/mistral5-nano/serve.py"]
