# 电子书看板（中图法分类）镜像
# 构建：docker build -f docker/Dockerfile -t ebook-board:latest .
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data \
    FRONTEND_DIR=/app/frontend

WORKDIR /app

# 系统依赖：calibre（格式转换 / 元数据写回）、中文字体（生成占位封面用）
# 不需要转换能力可删掉 calibre，其余功能不受影响（镜像能小几百 MB）
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      calibre \
      fonts-noto-cjk \
 && rm -rf /var/lib/apt/lists/*

# Python 依赖
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

# 程序
COPY backend/app /app/backend/app
COPY frontend /app/frontend
COPY scripts /app/scripts

# 说明：calibre 5.x 与 pip 版 lxml 的 libxml2 版本冲突，由应用在启动 calibre 子进程时
# 自动注入 PYTHONPATH=/usr/lib/python3/dist-packages 解决（见 backend/app/config.py:calibre_env）。
# 在容器里手工执行 ebook-convert 调试时，命令前加上同样的 PYTHONPATH 即可。

# 数据目录（索引库、书库配置、封面、转换产物）持久化到宿主机
VOLUME ["/data"]

# 容器内统一用 8080，宿主机端口在 docker-compose.yml 里映射
EXPOSE 8080

WORKDIR /app/backend
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
