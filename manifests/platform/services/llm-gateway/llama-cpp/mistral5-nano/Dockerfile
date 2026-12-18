FROM pytorch/pytorch:2.14.1-cuda13.0-cudnn9-runtime@sha256:3c0b174a1339193a5bcc4b37d737c9f5ca3c4782a2293d3888e4271367eddf44

COPY requirements.txt /opt/mistral5-nano/requirements.txt
RUN python -m pip install --break-system-packages --no-cache-dir \
    -r /opt/mistral5-nano/requirements.txt

COPY serve.py tools.py kv.py /opt/mistral5-nano/
ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "/opt/mistral5-nano/serve.py"]
