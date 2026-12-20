FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src ./src
USER 10001
CMD ["celery", "-A", "src.tasks:app", "worker", "--loglevel=INFO", "--concurrency=2"]
