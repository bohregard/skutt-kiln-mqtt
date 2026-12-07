# HA contract tests: the Home Assistant test harness and the MQTT library of HA.
FROM python:3.14-slim
COPY tests/ha/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -q -r /tmp/requirements.txt
