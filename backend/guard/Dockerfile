# Guard service: Qwen3Guard-Gen-0.6B on CPU (no GPU needed), served by FastAPI.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/models

WORKDIR /app

# CPU build of torch (about 200 MB instead of 3 GB); Qwen3 needs transformers >= 4.51
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch \
    && pip install --no-cache-dir \
        "fastapi>=0.115" "uvicorn>=0.30" "pydantic>=2.7,<3" "transformers>=4.51" "accelerate>=1.0"

COPY backend/guard/ /app/backend/guard/

ENV PYTHONPATH=/app
EXPOSE 8004

CMD ["python", "-m", "uvicorn", "backend.guard.main:app", "--host", "0.0.0.0", "--port", "8004"]
