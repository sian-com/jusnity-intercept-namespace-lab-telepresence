FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd -r appuser && useradd -r -g appuser -s /sbin/nologin appuser

WORKDIR /app
COPY server.py .
COPY seed/ ./seed/
RUN chown -R root:root /app && chmod -R a+rX /app \
    && mkdir -p /app/data && chown appuser:appuser /app/data

USER appuser
EXPOSE 8080
CMD ["python3", "/app/server.py"]
