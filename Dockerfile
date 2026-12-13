FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/home/netpulse

WORKDIR /app
RUN groupadd --system --gid 10001 netpulse \
    && useradd --system --uid 10001 --gid netpulse --create-home netpulse
COPY requirements.txt ./
RUN python -m pip install --requirement requirements.txt
COPY netpulse/ ./netpulse/

USER 10001:10001
EXPOSE 8000 8501
CMD ["python", "-m", "uvicorn", "netpulse.api:app", "--host", "0.0.0.0", "--port", "8000"]
