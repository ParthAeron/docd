FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    ripgrep \
    && rm -rf /var/lib/apt/lists/*

# System-wide safe.directory so non-root user works on bind-mounted host repos
RUN git config --system --add safe.directory '*' \
    && useradd -m -u 10001 -s /bin/bash docd

WORKDIR /app
COPY pyproject.toml README.md* ./
COPY docd ./docd
RUN pip install --no-cache-dir -e .

USER docd
WORKDIR /workspace
ENTRYPOINT ["docd"]
