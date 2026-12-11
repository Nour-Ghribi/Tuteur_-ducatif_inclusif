FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RESUME_RETRIES=20 \
    HF_HOME=/app/data/model-cache

WORKDIR /app
ARG INSTALL_LOCAL_MODELS=false
RUN addgroup --system app && adduser --system --ingroup app app

COPY pyproject.toml README.md ./
COPY src ./src
COPY backend/agentic ./backend/agentic
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install --upgrade pip && \
    python -m pip install --retries 10 ".[mlops]" ./backend/agentic && \
    if [ "$INSTALL_LOCAL_MODELS" = "true" ]; then \
        python -m pip install --retries 10 \
            --index-url https://download.pytorch.org/whl/cpu "torch>=2.2" && \
        python -m pip install --retries 10 ".[local-models]"; \
    fi

COPY app ./app
COPY models ./models
COPY configs ./configs
COPY orchestration/shared ./orchestration/shared
RUN mkdir -p data/chroma data/images data/images_adapted data/model-cache data/app && \
    chown -R app:app /app

USER app
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
