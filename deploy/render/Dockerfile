FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
# A31 canonical exact-pin dependency install set: requirements-platform.lock
# (validated against requirements.txt/requirements-dev.txt by tests/test_dependency_declaration.py;
# policy: docs/agent-team/a31-dependency-reconciliation.md).
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=10000 ATLASIQ_DATA_DIR=/var/data/atlasiq
WORKDIR /app
COPY requirements-platform.lock /app/requirements-platform.lock
RUN pip install --no-cache-dir -r /app/requirements-platform.lock \
    && groupadd --gid 10001 atlasiq \
    && useradd --uid 10001 --gid 10001 --no-create-home atlasiq \
    && mkdir -p /var/data/atlasiq \
    && chown 10001:10001 /var/data/atlasiq
COPY --chown=10001:10001 corridor_lifeline/ /app/corridor_lifeline/
COPY --chown=10001:10001 config/locations.json /app/config/locations.json
# cloud_server bootstraps only the mounted app directory and drops UID/GID to
# 10001 before creating MiningService, opening the listener or starting workers.
USER root
EXPOSE 10000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','10000')+'/api/health',timeout=3).read()"
CMD ["python", "-m", "corridor_lifeline.cloud_server"]
