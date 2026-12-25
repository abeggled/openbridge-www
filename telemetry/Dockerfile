FROM python:3.14-slim

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ping.schema.json .
COPY app/ ./app/

RUN useradd --system --uid 10001 telemetry && install -d -o telemetry /data
USER telemetry
VOLUME ["/data"]
EXPOSE 8080

# One worker: the store serializes writes itself. No access log.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log", "--no-proxy-headers"]
