FROM python:3.14-alpine

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY skutt_kiln_mqtt ./skutt_kiln_mqtt

# A user that is not root. Docker lets a process in a container use port 80 without root.
RUN adduser -D -u 1000 kiln && mkdir -p /data && chown kiln /data
USER kiln
VOLUME /data
EXPOSE 80

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD ["python", "-m", "skutt_kiln_mqtt.healthcheck"]
ENTRYPOINT ["python", "-m", "skutt_kiln_mqtt"]
