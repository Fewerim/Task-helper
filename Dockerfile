FROM python:3.12-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY scripts/ scripts/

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
