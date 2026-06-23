FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && \
    apt-get install -y --no-install-recommends gcc ffmpeg && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN python -m playwright install --with-deps chromium

COPY . .

RUN mkdir -p /app/Downloaded

VOLUME ["/app/Downloaded", "/app/config.yml", "/app/config"]

ENTRYPOINT ["python", "run.py"]
CMD ["-c", "config.yml"]
