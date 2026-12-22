# 多阶段构建：
#   1) 用 Node 构建 Vue 前端产物；
#   2) 用 Python 运行 FastAPI，并直接托管第 1 步的静态文件。
# 这样群晖上只需要跑一个容器、一个端口。

# ---------- 阶段 1：构建前端 ----------
FROM node:24-alpine AS frontend

WORKDIR /build
# 先只拷贝依赖清单，让这一层可以被缓存
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml frontend/.npmrc ./frontend/
RUN npm install --global pnpm@11.28.5 \
    && cd frontend && pnpm install --frozen-lockfile

# ⚠ 2026-12-16（用户要求优化部署流程）：
#   每次部署由 deploy_2.py 传入新的 DEPLOY_NONCE，只有「源码 COPY + vite build」
#   这一段会重建；上面的 npm 依赖层继续命中 Docker 缓存。
ARG DEPLOY_NONCE=0
COPY frontend ./frontend
# 产物直接输出到 backend/app/static（见 vite.config.js 的 outDir）
RUN echo "[deploy] nonce=$DEPLOY_NONCE" && cd frontend && pnpm build

# ---------- 阶段 2：运行后端 ----------
FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai \
    BYD_DATA_DIR=/data \
    BYD_DB_PATH=/data/byd-energy-panel.db \
    BYD_BACKUP_DIR=/data/backups \
    BYD_LOG_DIR=/data/logs

WORKDIR /app

# 时区、健康检查工具，以及 **PaddleOCR 需要的系统库**
#
# 为什么必须有 libgomp1（`实测 2026-11-18`）：
#     `paddlepaddle` 的 C++ 推理层（libpaddle.so）依赖 GCC 的 OpenMP 运行时
#     `libgomp.so.1`。这个库**不在 wheel 里**，pip 装不下来，必须由镜像提供。
#     最初只装了 tzdata/curl，结果用户在后台点了 4 分钟下载、350 MB 依赖全部装好，
#     `import paddle` 却报 `ImportError: libgomp.so.1: cannot open shared object file`
#     —— 一个字节都不差地白装了。
#
#     同类问题还会发生在 `libstdc++`（paddle 用较新的 C++ 运行时），
#     slim 基础镜像里默认版本偏老，也一并显式装上。
#
#     ⚠ 这里装的是**运行时**（libgomp1），不是编译器（gcc），约 0.3 MB，
#       不会明显撑大镜像。
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tzdata \
        curl \
        libgomp1 \
        libstdc++6 \
        util-linux \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime \
    && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/* \
    && ldconfig \
    && python -c "import ctypes; ctypes.CDLL('libgomp.so.1'); print('libgomp ok')" \
    && command -v setpriv >/dev/null && echo "setpriv ok"

COPY requirements.txt requirements-ocr.txt ./
# 两段安装 OCR 依赖（顺序不能反，原因见两个 requirements 文件里的注释）：
#   1. 先装 opencv-python-headless 等常规依赖（不需要 X11 库）
#   2. 再用 --no-deps 装 rapidocr 本体，避免它把完整版 opencv 装回来
RUN python -m pip install --upgrade pip==26.2.1 \
    && pip install -r requirements.txt \
    && pip install --no-deps -r requirements-ocr.txt \
    && python -c "import cv2, onnxruntime; print('opencv', cv2.__version__, '| onnxruntime', onnxruntime.__version__)"

# 后端代码
COPY backend ./backend
# 前端构建产物
COPY --from=frontend /build/backend/app/static ./backend/app/static

# 数据目录（实际内容由 compose 挂载到宿主）
RUN mkdir -p /data/backups /data/logs /data/uploads

# 入口脚本：自动对齐挂载目录属主后降权运行，宿主机无需任何 chown/chmod
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

# ⚠ 不写死 USER：容器以 root 启动，由 entrypoint 探测属主后降权。
#   原因：宿主机挂载目录的属主是 NAS 登录用户（如 1026:100），
#   固定 uid 会 Permission denied。详见 docker-entrypoint.sh 开头说明。

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=5s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--app-dir", "/app/backend"]
