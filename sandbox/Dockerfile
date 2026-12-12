# Minimal, network-less runner image used for every test execution.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
RUN pip install "pytest>=7.4" "coverage>=7.4" \
 && useradd --uid 65534 --no-create-home --shell /usr/sbin/nologin runner 2>/dev/null || true
WORKDIR /work
USER 65534:65534
