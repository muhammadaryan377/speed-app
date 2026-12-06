FROM node:24-bookworm-slim AS js
WORKDIR /build
COPY package*.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/opt/browsers PORT=8080 BIND=0.0.0.0 SPEED_DATA=/var/lib/speed-app
WORKDIR /app
COPY --from=js /usr/local/bin/node /usr/local/bin/node
COPY --from=js /build/node_modules ./node_modules
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -m playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/* && useradd -m speed && mkdir -p /var/lib/speed-app && chown speed:speed /var/lib/speed-app
COPY . .
USER speed
EXPOSE 8080
CMD ["python","app.py"]
