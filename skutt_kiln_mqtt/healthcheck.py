"""Docker HEALTHCHECK: healthy when the forwarder answers on /healthz and MQTT is connected."""
import os
import sys
import urllib.error
import urllib.request

port = os.environ.get("LISTEN_PORT") or "80"
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=4) as response:
        sys.exit(0 if response.status == 200 else 1)
except (urllib.error.URLError, OSError):
    sys.exit(1)
