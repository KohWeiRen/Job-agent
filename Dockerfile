# The app image: Python 3.12 + the locked dependencies + the lang_agent package.
# One image runs both the bot and the monitor; compose.yml picks the command for each.
# Builds on x86 and on 64-bit ARM: the base image has both.

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app

# UV_COMPILE_BYTECODE: precompile .py files so the first start is faster.
# UV_LINK_MODE=copy: avoids a warning, since the uv cache and /app are on different filesystems.
# PYTHONUNBUFFERED: print() shows up in `docker compose logs` straight away, not in batches.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Singapore

# 1) Dependencies only. These files change rarely, so Docker reuses this slow layer
#    on most rebuilds, and only the quick step below runs again when the code changes.
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

# 2) The app itself (README.md is needed because pyproject.toml names it as the readme).
COPY README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

# Run as an ordinary user, not root. uid 1000 is the first user on most Linux machines, so files it
# writes into the mounted evidence/ and resumes/ folders belong to you on the host.
RUN useradd --uid 1000 --create-home app && mkdir -p evidence resumes && chown app:app evidence resumes
USER app

# Put the virtual environment's programs (job-agent) on the PATH.
ENV PATH="/app/.venv/bin:$PATH"

CMD ["job-agent", "bot"]
