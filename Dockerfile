FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src ./src
ARG WITH_CLIP=0
RUN if [ "$WITH_CLIP" = 1 ]; then pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu && pip install --no-cache-dir "transformers>=4.46,<5" "torch>=2.6"; fi
ENV HF_HOME=/tmp/huggingface
USER 10001
CMD ["celery", "-A", "src.tasks:app", "worker", "--loglevel=INFO", "--concurrency=2"]
