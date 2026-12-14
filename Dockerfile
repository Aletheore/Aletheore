# Aletheore MCP server image, used by Glama (glama.ai) to build, start and inspect the server.
# Build context: the repository root. The server speaks MCP over stdio.
FROM python:3.12-slim-bookworm

# Git is used for ownership, history and change evidence.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/aletheore
COPY src/pyproject.toml src/README.md src/LICENSE ./
COPY src/aletheore ./aletheore
RUN pip install --no-cache-dir .

RUN useradd --create-home --uid 10001 aletheore \
 && mkdir -p /workspace \
 && chown aletheore:aletheore /workspace
USER 10001:10001
WORKDIR /workspace

# No file watcher in a container; mount a repository at /workspace to query it.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ALETHEORE_MCP_WATCH=0

# The server talks over stdio and opens no port, so the health check confirms the
# installed package still imports rather than probing a live endpoint.
HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import aletheore"]

ENTRYPOINT ["aletheore", "mcp"]
CMD ["/workspace"]
