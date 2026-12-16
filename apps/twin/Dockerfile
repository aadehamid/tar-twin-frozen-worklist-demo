FROM node:22-slim AS frontend-build
WORKDIR /ui
COPY apps/twin/frontend/package.json ./
RUN npm install --no-audit --no-fund
COPY apps/twin/frontend/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:python3.12-bookworm
WORKDIR /app
COPY apps/twin/backend/pyproject.toml /app/apps/twin/backend/pyproject.toml
COPY apps/twin/backend/twin /app/apps/twin/backend/twin
COPY apps/impactweb/backend/impactweb/__init__.py apps/impactweb/backend/impactweb/filter.py /app/apps/impactweb/backend/impactweb/
COPY --from=frontend-build /backend/twin/frontend /app/apps/twin/backend/twin/frontend
COPY data/scenario /app/data/scenario
COPY data/upstream /app/data/upstream
COPY docs/walkthrough.html docs/workbook.html /app/docs/
COPY specs /app/specs
RUN uv pip install --system --no-cache fastapi "opentelemetry-api<1.46" "uvicorn[standard]" pydantic neo4j pydexpi==2.1.0 lxml pyshacl networkx rdflib httpx rapidfuzz
RUN set -eux; \
    curl -sSfL https://relatedb.ai/install.sh -o /tmp/relate-install.sh; \
    bash /tmp/relate-install.sh; \
    rm -f /tmp/relate-install.sh; \
    install -m 0755 /root/.local/bin/relate /usr/local/bin/relate; \
    rm -f /root/.local/bin/relate; \
    relate --version
ENV PYTHONPATH=/app/apps/twin/backend
ENV SCENARIO_DIR=/app/data/scenario
ENV SHAPES_PATH=/app/specs/shapes.ttl
EXPOSE 8000
CMD ["uvicorn", "twin.asgi:app", "--host", "0.0.0.0", "--port", "8000"]
