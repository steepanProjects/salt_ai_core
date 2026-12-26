FROM ghcr.io/home-assistant/base:3.24

# Same pattern as the existing salt_serial_bridge app on this device:
# Alpine base image + apk python3 + virtualenv. Keeps the image small and
# avoids glibc-only wheels on the Intel Atom box.

RUN apk add --no-cache python3

RUN python3 -m venv /opt/venv

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

COPY requirements.txt /requirements.txt

RUN pip install --no-cache-dir -r /requirements.txt

WORKDIR /app

COPY app /app/app
COPY frontend /app/frontend

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8099", "--workers", "1", "--log-level", "info"]
