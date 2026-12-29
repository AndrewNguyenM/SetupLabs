FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY setuplabs ./setuplabs
RUN pip install --no-cache-dir ".[server]"
# One process, because the queue of analyses lives in it. Each upload holds a thread.
CMD ["gunicorn", "setuplabs.hosted:create()", "--bind", "0.0.0.0:8080", "--workers", "1", \
     "--worker-class", "gthread", "--threads", "64", "--timeout", "120", \
     "--worker-tmp-dir", "/dev/shm", "--no-control-socket"]
