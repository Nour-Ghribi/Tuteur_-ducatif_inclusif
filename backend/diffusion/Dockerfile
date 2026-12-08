# Diffusion service: PyTorch + CUDA runtime, diffusers pipeline served by FastAPI.
# GPU: Docker Desktop (WSL 2 backend) with an NVIDIA driver on the host; see README.md.
FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/models

WORKDIR /app

# Keep the image's CUDA build of torch (pip would otherwise pull the latest one, without this
# CUDA); transformers 5 (and late 4.x) switch themselves off below torch 2.6.
RUN python -c "import torch; print('torch==' + torch.__version__.split('+')[0])" > /tmp/constraints.txt \
    && pip install --no-cache-dir -c /tmp/constraints.txt \
        "fastapi>=0.115" "uvicorn>=0.30" "pydantic>=2.7,<3" "pillow>=10" \
        "diffusers>=0.31,<0.33" "transformers>=4.45,<4.50" "accelerate>=1.0" "safetensors>=0.4"

COPY backend/diffusion/ /app/backend/diffusion/

ENV PYTHONPATH=/app
EXPOSE 8002

CMD ["python", "-m", "uvicorn", "backend.diffusion.main:app", "--host", "0.0.0.0", "--port", "8002"]
