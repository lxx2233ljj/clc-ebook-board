# 电子书看板（中图法分类）镜像
# 构建：docker build -f docker/Dockerfile -t ebook-board:latest .
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data \
    FRONTEND_DIR=/app/frontend

WORKDIR /app

# 依赖
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

# 程序
COPY backend/app /app/backend/app
COPY frontend /app/frontend
COPY scripts /app/scripts

# 数据目录（索引库、书库配置）持久化到宿主机
VOLUME ["/data"]

# 容器内统一用 8080，宿主机端口在 docker-compose.yml 里映射
EXPOSE 8080

WORKDIR /app/backend
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
