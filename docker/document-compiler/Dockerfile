FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/tmp/home \
    TMPDIR=/tmp/work \
    TEXMFHOME=/tmp/texmf \
    TEXMFCONFIG=/tmp/texmf-config \
    TEXMFVAR=/tmp/texmf-var \
    PYTHONPATH=/app

WORKDIR /app

# Only the packages used by the four bundled templates are installed.
# The versioned Debian packages provide article/report, geometry, graphics,
# booktabs/array, Times/Helvetica fonts, and IEEEtran. No docs or recommendations.
# TeX package maintainer scripts generate formats during installation and use
# TMPDIR/TEXMF* from the environment above, so these paths must exist first.
RUN install -d /tmp/work /tmp/home /tmp/texmf /tmp/texmf-config /tmp/texmf-var \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
      texlive-latex-base=2022.20230122-3 \
      texlive-latex-recommended=2022.20230122-3 \
      texlive-fonts-recommended=2022.20230122-3 \
      texlive-publishers=2022.20230122-4 \
      lmodern=2.005-1 \
    && rm -rf /var/lib/apt/lists/* /usr/share/doc/* /usr/share/man/* \
    && groupadd --gid 10002 compiler \
    && useradd --uid 10002 --gid compiler --no-create-home --shell /usr/sbin/nologin compiler \
    && chown -R compiler:compiler /tmp/work /tmp/home /tmp/texmf /tmp/texmf-config /tmp/texmf-var

COPY docker/document-compiler/requirements.txt /tmp/compiler-requirements.txt
RUN python -m pip install --no-cache-dir -r /tmp/compiler-requirements.txt \
    && rm -f /tmp/compiler-requirements.txt \
    && python -m pip check

COPY document_generation/ /app/document_generation/
COPY docker/document-compiler/service.py /app/compiler_service.py

USER 10002:10002
EXPOSE 8080
CMD ["python", "/app/compiler_service.py"]
