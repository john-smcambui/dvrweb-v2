# Etapa 1: CSS do Tailwind compilado (sem CDN: as lojas podem estar sem internet).
FROM node:20-alpine AS css
WORKDIR /f
COPY frontend /f
RUN npx --yes tailwindcss@3.4.19 -c tailwind.config.js -i input.css -o styles.css --minify

# Etapa 2: aplicação
FROM python:3.12-slim

# ffmpeg: recorte/streaming de gravações (mesmo uso do v1).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /code
COPY backend/requirements.txt /code/backend/requirements.txt
RUN pip install --no-cache-dir -r /code/backend/requirements.txt

COPY backend /code/backend
COPY frontend /code/frontend
COPY --from=css /f/styles.css /code/frontend/styles.css

# Roda sem root.
RUN useradd --system --uid 10001 --no-create-home dvrweb
USER dvrweb

WORKDIR /code/backend
ENV PYTHONPATH=/code/backend PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
