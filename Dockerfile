FROM python:3.12-slim
# Refresh Debian security fixes released after the upstream image build.
RUN apt-get update -o Acquire::Retries=3 && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN --mount=type=secret,id=ca,target=/etc/ssl/certs/ca-certificates.crt pip install --no-cache-dir -r requirements.txt
COPY --chown=10001:10001 recall recall
USER 10001
CMD ["uvicorn","recall.main:app","--host","0.0.0.0","--port","3000"]
