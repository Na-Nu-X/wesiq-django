FROM node:22-bookworm-slim AS frontend-build

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY . .
RUN npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    gettext \
    binutils \
    libproj-dev \
    gdal-bin \
    libgdal-dev \
    libgeos-dev \
    ffmpeg \
    file \
    && ldconfig \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/

RUN pip install --no-cache-dir --upgrade pip
RUN pip install --no-cache-dir -r requirements.txt

COPY . /app/

COPY --from=frontend-build /app/static/css/ /app/static/css/
COPY --from=frontend-build /app/app/static/app/css/ /app/app/static/app/css/

COPY --from=frontend-build /app/static/ts/dist/ /app/static/ts/dist/
COPY --from=frontend-build /app/app/static/app/ts/dist/ /app/app/static/app/ts/dist/