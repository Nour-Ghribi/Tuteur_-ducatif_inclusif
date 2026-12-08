# Diffusion service: PyTorch + CUDA runtime, diffusers pipeline served by FastAPI.
# GPU: Docker Desktop (WSL 2 backend) with an NVIDIA driver on the host; see README.md.
FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/models

WORKDIR /app

RUN pip install --no-cache-dir \
        "fastapi>=0.115" "uvicorn>=0.30" "pydantic>=2.7,<3" "pillow>=10" \
        "diffusers>=0.31" "transformers>=4.45" "accelerate>=1.0" "safetensors>=0.4"

COPY backend/diffusion/ /app/backend/diffusion/

ENV PYTHONPATH=/app
EXPOSE 8002

CMD ["python", "-m", "uvicorn", "backend.diffusion.main:app", "--host", "0.0.0.0", "--port", "8002"]
