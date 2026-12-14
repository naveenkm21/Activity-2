FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

# CPU-only torch keeps the image small; sentence-transformers is optional (INSTALL_ML=false -> hashing embeddings)
ARG INSTALL_ML=true
COPY requirements.txt requirements-ml.txt ./
RUN pip install -r requirements.txt \
 && if [ "$INSTALL_ML" = "true" ]; then \
      pip install torch --index-url https://download.pytorch.org/whl/cpu && pip install -r requirements-ml.txt; \
    fi

COPY . .
RUN useradd --create-home --uid 10001 app && mkdir -p /app/data && chown -R app /app
USER app

ENV DATA_DIR=/app/data HF_HOME=/app/data/hf
EXPOSE 8000
# Apply migrations, then serve. Render/other hosts can override the port with $PORT.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
