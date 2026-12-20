# Candidate local worker image. Build/start requires a Docker runtime; not deployed.
# A31 canonical exact-pin dependency install set: requirements-platform.lock
# (validated against requirements.txt/requirements-dev.txt by tests/test_dependency_declaration.py;
# policy: docs/agent-team/a31-dependency-reconciliation.md).
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ATLASIQ_DATA_DIR=/data
WORKDIR /app
COPY requirements-platform.lock /app/requirements-platform.lock
RUN pip install --no-cache-dir -r /app/requirements-platform.lock
RUN groupadd --gid 10001 atlasiq && useradd --uid 10001 --gid 10001 --no-create-home atlasiq && mkdir /data && chown atlasiq:atlasiq /data
COPY --chown=atlasiq:atlasiq corridor_lifeline/ /app/corridor_lifeline/
USER 10001:10001
HEALTHCHECK --interval=15s --timeout=3s --start-period=15s CMD python -c "import json,datetime; p=json.load(open('/data/workflow-worker-status.json')); assert p['status']=='running'; assert (datetime.datetime.now(datetime.timezone.utc)-datetime.datetime.fromisoformat(p['checked_at'])).total_seconds()<30"
CMD ["python", "-m", "corridor_lifeline.workflow_worker", "--data-dir", "/data", "--interval", "1"]
