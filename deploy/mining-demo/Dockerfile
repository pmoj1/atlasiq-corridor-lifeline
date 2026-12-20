FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
# A31 canonical exact-pin dependency install set: requirements-platform.lock
# (validated against requirements.txt/requirements-dev.txt by tests/test_dependency_declaration.py;
# policy: docs/agent-team/a31-dependency-reconciliation.md).
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ATLASIQ_DATA_DIR=/data
WORKDIR /app
COPY requirements-platform.lock /app/requirements-platform.lock
RUN pip install --no-cache-dir -r /app/requirements-platform.lock
RUN groupadd --gid 10001 atlasiq && useradd --uid 10001 --gid 10001 --no-create-home atlasiq && mkdir /data && chown atlasiq:atlasiq /data
COPY --chown=atlasiq:atlasiq corridor_lifeline/ /app/corridor_lifeline/
COPY --chown=atlasiq:atlasiq config/locations.json /app/config/locations.json
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=3).read()"
CMD ["python", "-m", "corridor_lifeline.mining_server", "--host", "0.0.0.0", "--port", "8080"]
