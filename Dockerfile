FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

ENV PIIHOLE_HOST=0.0.0.0 \
    PIIHOLE_DB_PATH=/data/piihole.db

VOLUME /data
EXPOSE 8055
CMD ["piihole", "serve"]
