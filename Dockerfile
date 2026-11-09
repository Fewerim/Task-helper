FROM python:3.12-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 XDG_CACHE_HOME=/tmp/cache
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpango-1.0-0 libpangoft2-1.0-0 fonts-noto-core fontconfig \
    && fc-cache -f && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY scripts/ scripts/
COPY styles/ styles/

FROM base AS test
COPY tests/ tests/
COPY testdata/ testdata/
COPY templates/ templates/
CMD ["python", "-m", "unittest", "discover", "-s", "tests", "-v"]

FROM base AS runtime
WORKDIR /work
USER 1000:1000
ENTRYPOINT ["python", "/app/scripts/task_helper.py"]
CMD ["help"]
