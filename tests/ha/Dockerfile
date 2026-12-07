# HA contract tests: the Home Assistant test harness and the MQTT library of HA.
FROM python:3.14-slim
# The build context is tests/ha (the root .dockerignore excludes tests).
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -q -r /tmp/requirements.txt
