# An optional BuildKit context provides Linux wheels on restricted networks.
FROM scratch AS wheelhouse

FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 fonts-liberation \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 research \
    && useradd --uid 10001 --gid research --create-home research \
    && install -d -o research -g research /data/sqlite /data/chroma /data/resources /data/docling-cache

# Resolve CPU wheels for the local embedding model without a GPU runtime.
ARG OFFLINE=false
RUN --mount=from=wheelhouse,target=/wheels \
    PIP_NO_INDEX=$OFFLINE python -m pip install --no-cache-dir --timeout 120 \
    --find-links=/wheels uv==0.13.14
COPY requirements.txt ./
RUN --mount=from=wheelhouse,target=/wheels --mount=type=cache,target=/root/.cache/uv \
    UV_OFFLINE=$OFFLINE UV_HTTP_TIMEOUT=120 uv pip install --system \
    --find-links=/wheels --torch-backend=cpu -r requirements.txt \
    && python -m pip check

COPY . .
USER research
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
