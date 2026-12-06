# trades-ai: always-on paper/live trading bot.
# The bot is a loop, not a job, so this image runs `trades-ai run` (run_forever)
# and never exits on its own.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=UTC

WORKDIR /app

# Dependencies first, so a source edit does not reinstall the world.
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .

# Config is baked in; secrets come from the environment (fly secrets).
COPY config ./config

# The journal lives on the mounted volume, not in the image layer. If this
# default is used without a volume, the stop book dies on every redeploy.
ENV JOURNAL_PATH=/data/journal.sqlite
RUN mkdir -p /data /app/logs

# Journal file is a SQLite database: keep it on the volume.
VOLUME ["/data"]

# One cycle, then exit. Used by `fly machine run` for a manual check.
# The service itself uses the long-running entrypoint below.
CMD ["trades-ai", "run"]
