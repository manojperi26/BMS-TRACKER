# BookMyShow 24/7 Ticket Availability Monitor
# Uses Python 3.12 slim + Playwright Chromium for reliable JS rendering when needed.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    TZ=Asia/Kolkata

WORKDIR /app

# Install minimal system dependencies & timezone data
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

# Install Playwright Chromium & required shared libraries
# (On low-RAM VMs, swap space is recommended — see README.md)
ARG INSTALL_PLAYWRIGHT=true
RUN if [ "$INSTALL_PLAYWRIGHT" = "true" ]; then \
        playwright install --with-deps chromium; \
    fi

# Copy application source
COPY backend ./backend
COPY frontend ./frontend

# Create persistent data directory and non-root runtime user
RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /app/data /ms-playwright \
    && chown -R appuser:appuser /app /ms-playwright

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
