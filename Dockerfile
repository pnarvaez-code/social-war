# For Fly.io (see fly.toml and deploy/README.md) and other hostings of containers.
# Everything that has to be kept, the empires and the accounts, is in /data: it needs a volume there
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN ln -s /data/saves saves && ln -s /data/private data

EXPOSE 8080
CMD ["sh", "deploy/container.sh"]
