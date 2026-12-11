FROM python:3.11-slim

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RESUME_RETRIES=20

WORKDIR /app

# Install RL service dependencies
COPY backend/rl/pyproject.toml /app/backend/rl/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --retries 10 fastapi uvicorn pydantic numpy prometheus-client pyyaml

# Install tuteur library (for LinUCB policy, optional)
COPY src/ /app/src/
COPY pyproject.toml /app/pyproject.toml
RUN pip install --no-deps -e /app

# Copy RL service source
COPY backend/rl/ /app/backend/rl/
COPY models/ /app/models/

ENV PYTHONPATH=/app

CMD ["python", "-m", "uvicorn", "backend.rl.main:app", "--host", "0.0.0.0", "--port", "8001"]
