# Unit tests: the forwarder's own dependencies on the Python of the image.
FROM python:3.14-slim
COPY requirements.txt requirements_test.txt /tmp/
RUN pip install --no-cache-dir -q -r /tmp/requirements_test.txt
