# Stage 1: Build Angular Frontend
FROM node:22-alpine AS frontend-builder
WORKDIR /app/ui
# Copy frontend deps
COPY elmo-ui-mat/package*.json ./
RUN npm ci
# Copy source and build
COPY elmo-ui-mat/ .
# Adjust output path if your regular build uses a different subfolder
RUN npm run build -- --configuration production

# Stage 2: Python Backend & Final Image
FROM python:3.11-slim
WORKDIR /app

# Install Backend Deps
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy Backend Code
COPY backend/ .

# Copy Compiled Frontend from Stage 1
# Note: Angular 17+ often builds to dist/project-name/browser.
# Adjust 'elmo-ui-mat/browser' if your version builds straight to dist/elmo-ui-mat.
COPY --from=frontend-builder /app/ui/dist/elmo-ui-mat/browser ./ui

# SQLite database on a volume, so users/clusters survive container restarts
ENV ELMO_DB_PATH=/data/elmo.db
VOLUME /data

# Expose port (internal container port)
EXPOSE 8000

# Run FastAPI (HTTPS with ELMO_SSL_CERTFILE / ELMO_SSL_KEYFILE, see serve.py)
CMD ["python", "serve.py"]