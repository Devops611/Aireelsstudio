FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg espeak fonts-dejavu-core fonts-noto-core libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt requirements-cloud.txt ./
RUN pip install --no-cache-dir -r requirements-cloud.txt
COPY . .
RUN useradd --uid 1000 --create-home studio && mkdir -p /data && chown studio:studio /data
USER studio
ENV STUDIO_STATE=/data BIND=0.0.0.0 PORT=8000 LOCAL_RENDER_WORKERS=0
EXPOSE 8000
CMD ["python", "gateway.py"]
