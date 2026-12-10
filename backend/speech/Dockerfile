# Speech service: Kokoro (text to speech) + Whisper (word timings) served by FastAPI.
# Same PyTorch + CUDA base image as the diffusion service: the layers are shared.
FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/models

# espeak-ng: phonemes for French, Spanish, Italian, Portuguese; libsndfile: MP3 encoding
RUN apt-get update \
    && apt-get install -y --no-install-recommends espeak-ng libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Keep the image's CUDA build of torch: Kokoro must not pull another one.
# transformers 5 (and late 4.x) switch themselves off below torch 2.6.
RUN python -c "import torch; print('torch==' + torch.__version__.split('+')[0])" > /tmp/constraints.txt \
    && pip install --no-cache-dir -c /tmp/constraints.txt \
        "fastapi>=0.115" "uvicorn>=0.30" "pydantic>=2.7,<3" \
        "kokoro>=0.9.4" "transformers>=4.45,<4.50" "soundfile>=0.12" "numpy<3" \
    && python -m spacy download en_core_web_sm

COPY backend/speech/ /app/backend/speech/

ENV PYTHONPATH=/app
EXPOSE 8003

CMD ["python", "-m", "uvicorn", "backend.speech.main:app", "--host", "0.0.0.0", "--port", "8003"]
