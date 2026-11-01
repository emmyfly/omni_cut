#!/bin/bash
set -e

# OmniCut Local Infrastructure Services (PostgreSQL, Redis, MinIO)
echo "Starting OmniCut infrastructure containers..."

# 1. PostgreSQL 16
if [ ! "$(docker ps -q -f name=omnicut-postgres)" ]; then
    if [ "$(docker ps -aq -f status=exited -f name=omnicut-postgres)" ]; then
        docker start omnicut-postgres
    else
        docker run -d \
            --name omnicut-postgres \
            -e POSTGRES_USER=postgres \
            -e POSTGRES_PASSWORD=postgres \
            -e POSTGRES_DB=omnicut \
            -p 5432:5432 \
            postgres:16-alpine
    fi
fi

# 2. Redis 7
if [ ! "$(docker ps -q -f name=omnicut-redis)" ]; then
    if [ "$(docker ps -aq -f status=exited -f name=omnicut-redis)" ]; then
        docker start omnicut-redis
    else
        docker run -d \
            --name omnicut-redis \
            -p 6379:6379 \
            redis:7-alpine
    fi
fi

# 3. MinIO (S3 compatible)
if [ ! "$(docker ps -q -f name=omnicut-minio)" ]; then
    if [ "$(docker ps -aq -f status=exited -f name=omnicut-minio)" ]; then
        docker start omnicut-minio
    else
        docker run -d \
            --name omnicut-minio \
            -e MINIO_ROOT_USER=minioadmin \
            -e MINIO_ROOT_PASSWORD=minioadmin \
            -p 9000:9000 \
            -p 9001:9001 \
            minio/minio server /data --console-address ":9001"
    fi
fi

echo "Services started successfully."
docker ps --filter "name=omnicut"

