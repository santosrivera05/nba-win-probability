# Hosted backend (Railway). Data lives on a volume mounted at /data; the first start copies the repo's data/ and
# site/data there.
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt requirements-server.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-server.txt
COPY . .
ENV DATA_DIR=/data TZ=America/New_York PYTHONUNBUFFERED=1
CMD ["sh", "-c", "uvicorn server.app:app --host 0.0.0.0 --port ${PORT:-8000}"]
