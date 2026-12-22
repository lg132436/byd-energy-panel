"""FastAPI 应用入口：注册路由、托管前端构建产物、首次启动初始化数据库。"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
# ⚠ 2026-12-14：health 要返回容器本地时间（TZ 决定）
from datetime import datetime

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import config, database
from .body_limit import BodyLimitMiddleware
from .version import APP_NAME, APP_VERSION
from .models import MonthlyReport
from .deps import get_db
from .routers import (
    admin,
    ai,
    charging,
    datamgmt,
    exports,
    fuel,
    monthly,
    notifications,
    ocr,
    stats,
    transactions,
    watch,
)
from .services import admin_auth, admin_path

logger = logging.getLogger("byd-energy-panel")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)


def ensure_database() -> None:
    """初始化数据库：建表、建视图；不自动导入任何数据。"""
    database.init_db()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    config.ensure_dirs()
    # 运行日志写滚动文件（data/logs/byd-energy-panel.log），后台「日志」页可查看；
    # 日志文件不可用时只影响日志页，不能阻断服务启动。
    from .services import runtime_logs

    runtime_logs.setup_file_logging()
    ensure_database()
    # 兼容旧备份文件名，统一使用 byd-energy-panel 前缀
    from .services import backup_service

    backup_service.migrate_legacy_backup_names()
    # 首次启动：把环境变量里的密码转成哈希存进数据库，之后以数据库为准
    with database.session_scope() as session:
        bootstrap_message = admin_auth.ensure_bootstrap(session)
        current_admin_path = admin_path.get_path(session)
    if bootstrap_message:
        logger.info(bootstrap_message)
    else:
        logger.info("后台管理密码已存在，跳过环境变量初始化")
    logger.info("管理后台入口：/%s", current_admin_path)

    # 兜底：如果某月的月度汇总已经存在、但「月度待结算」提醒还挂着
    # （比如直接改库、恢复备份、或早期版本留下的），启动时统一归档一次。
    from .services import notify as notify_service

    with database.session_scope() as session:
        auto_resolved = notify_service.reconcile_month_pending(session)
    if auto_resolved:
        logger.info("已自动归档 %s 条「月度待结算」提醒（对应月份已有月度汇总）", auto_resolved)

    # ⚠ 2026-11-30（用户）：移除「首次启动导入内置识别规则」
    #
    # 这里原来是：
    #     from .services import layout_rules
    #     added = layout_rules.ensure_builtin_rules(session)
    #
    # 原有识别规则表不再被任何代码读取，
    # 启动时往那张表塞种子数据没有意义，还会误导人以为规则仍生效。

    # 清理早期版本可能残留的临时恢复文件，避免 data/ 里出现无人管理的副本
    from .services import backup_service

    removed = backup_service.cleanup_orphan_temp_files()
    if removed:
        logger.info("已清理临时文件：%s", ", ".join(removed))

    # ⚠ 2026-11-30（用户：「做成启动时候自检，有异常就发通知」）
    #
    # 月报汇总值 vs 明细表 一致性自检。
    #
    # 为什么需要：删除明细后如果没触发月报重算，月报会留着旧汇总值
    # （实测踩过：明细 0 条、月报却有充电量，哨兵耗电变成 -312）。
    # 这类问题**不会报错**，页面照常显示，只有主动核对才会发现。
    #
    # 放在启动时：不占用户操作时间、每次重启天然覆盖、
    # 不需要额外的定时任务基础设施。
    #
    # ⚠ 只报告不自动修（自动改会抹掉人工对月报的手工修正）。
    # ⚠ 内部吞掉所有异常 —— 自检失败绝不能让服务起不来。
    from .services import monthly_recalc, startup_check

    # ⚠⚠ 2026-12-14（用户）：启动时**补建缺失的月报行**。
    #
    #   场景：某月只有明细、还没上传 APP 图片（如 2026-12）。
    #   这种月份在旧逻辑下**永远不会有月报行** ——
    #   因为建行只发生在「解析 APP 图片」那一条路径上。
    #   于是统计总揽的月份下拉里看不到该月，KPI 也算不出来。
    #
    #   现在：启动时扫一遍明细月份，缺哪个补哪个，并重算全部。
    #   只补「有明细」的月份 —— 空月不建行，不制造噪音。
    #   ⚠ 内部吞异常：补建失败不能阻断启动。
    try:
        with database.session_scope() as session:
            before = session.execute(
                select(func.count()).select_from(MonthlyReport)
            ).scalar_one()
            monthly_recalc.recalc_all(session)
            after = session.execute(
                select(func.count()).select_from(MonthlyReport)
            ).scalar_one()
        if after > before:
            logger.info("月报补建：新增 %s 行（该月有明细但无 APP 图片）", after - before)
    except Exception as exc:  # noqa: BLE001 - 补建失败不该阻塞启动
        logger.exception("月报补建失败，已跳过：%s", exc)

    with database.session_scope() as session:
        check_result = startup_check.run_startup_check(session)

    if check_result.get("checked") and check_result.get("problems"):
        logger.warning(
            "月报一致性自检：%s 个月份与明细不符（新增 %s 条通知）",
            check_result["problems"], check_result.get("notified", 0),
        )
    elif check_result.get("checked"):
        logger.info("月报一致性自检：全部一致")

    # 数据源目录监控（三个目录的轮询线程）
    #
    # 只在「总开关已开 + 至少配了一个目录」时启动：
    # 没配目录就起线程，每轮都会去报「目录未配置」，纯噪音。
    from .services import watch_service, watch_settings

    with database.session_scope() as session:
        watch_enabled = watch_settings.get_global_enabled(session)
        configured = [
            kind for kind in watch_settings.KINDS
            if watch_settings.get_path(session, kind).strip()
        ]
        watch_interval_min = watch_service.get_interval_minutes(session)

    if watch_enabled and configured:
        started = watch_service.get_service().start()
        logger.info(
            "数据源目录监控已启动（每 %s 分钟轮询一次；已配置目录：%s）%s",
            watch_interval_min,
            "、".join(watch_settings.LABEL_BY_KIND[k] for k in configured),
            "" if started else "（线程已在运行）",
        )
    elif watch_enabled:
        logger.info("目录监控总开关已开，但还没有配置任何目录，暂不启动监控线程")
    else:
        logger.info("目录监控总开关未开启，本次启动不监控数据源目录")

    # 自动备份调度（用户 2026-12-18 要求）
    from .services import auto_backup

    with database.session_scope() as session:
        auto_settings = auto_backup.get_settings(session)
    auto_backup.get_service().start_if_enabled()
    if auto_settings["enabled"]:
        logger.info(
            "自动备份已开启（每 %s 小时一次，保留最近 %s 份自动备份）%s",
            auto_settings["interval_hours"],
            auto_settings["keep"],
            "，调度线程运行中" if auto_backup.get_service().running else "，调度线程未运行",
        )
    else:
        logger.info("自动备份未开启（后台「数据管理 → 数据库备份与恢复」里可开启）")

    logger.info("服务启动完成，数据库：%s", config.DB_PATH)
    yield

    # 关停顺序：先停后台线程（自动备份 / 监控），避免它们在下游引擎 dispose 之后还在用连接
    auto_backup.get_service().stop()
    watch_service.get_service().stop()
    database.reset_global_engine()
    logger.info("服务已停止")
    runtime_logs.shutdown_file_logging()


API_ROUTERS = [
    stats.router,
    # 管理入口（登录 / 品牌设置）必须在 datamgmt 之前注册
    admin.router,
    # 导出路由必须注册在带 /{id} 路径参数的路由之前，
    # 否则 /api/fuel/export.csv 会被 /api/fuel/{fuel_id} 抢先匹配。
    exports.router,
    charging.router,
    fuel.router,
    monthly.router,
    transactions.router,
    notifications.router,
    # OCR 异常管理与识别特征
    ocr.router,
    # 数据源目录监控（接口都需要后台登录）
    watch.router,
    # 2.0：AI 解析配置 + 流水线预览
    ai.router,
    datamgmt.router,
]


def create_app() -> FastAPI:
    docs_enabled = not config.is_production()
    app = FastAPI(
        title=APP_NAME,
        description="车辆充电、加油与月度能耗数据的统计、管理与异常处理",
        version=APP_VERSION,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    # 开发阶段前端跑在 Vite 的 5173 端口，允许本地调试；生产由本服务托管静态资源
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(BodyLimitMiddleware)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        """统一安全响应头；反向代理只负责 TLS 与转发，不依赖其额外配置。

        该应用应经 HTTPS 对外提供服务。HSTS 只在浏览器通过可信 HTTPS 收到时
        生效，内网 HTTP 健康检查照常工作。不要在 CSP 中加自动升级请求，
        否则内网纯 HTTP 直连会被改写到不存在的 HTTPS 端口。
        """
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        )
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        # 开发模式的 Swagger/ReDoc 使用 CDN 资源，不属于生产站点。
        if docs_enabled and request.url.path in ("/docs", "/redoc"):
            return response
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    # 后台操作审计（用户 2026-12-18）：所有成功的写请求都记一条日志。
    # 只读的 POST（预览 / 检查 / 测试连通性）不记，避免刷屏。
    _AUDIT_SKIP_PATHS = frozenset({
        "/api/ai/test",
        "/api/ai/preview",
        "/api/ai/preview-image",
        "/api/ocr/test-recognize",
        "/api/watch/check",
    })

    @app.middleware("http")
    async def audit_write_operations(request: Request, call_next):
        response = await call_next(request)
        try:
            path = request.url.path
            is_write = request.method in {"POST", "PUT", "PATCH", "DELETE"}
            is_inspect = path.startswith("/api/data/backups/") and path.endswith("/inspect")
            if (
                is_write
                and path.startswith("/api/")
                and path not in _AUDIT_SKIP_PATHS
                and not is_inspect
                and 200 <= response.status_code < 400
            ):
                route = request.scope.get("route")
                summary = getattr(route, "summary", None) or getattr(route, "name", None) or path
                from .services import audit_log

                audit_log.log_operation(summary, request.method, path, response.status_code)
        except Exception:  # noqa: BLE001 - 写审计日志失败不能影响业务响应
            logger.exception("写后台操作审计日志失败（不影响请求）")
        return response

    for router in API_ROUTERS:
        app.include_router(router)

    @app.get("/api/health", tags=["系统"], summary="健康检查")
    def health():
        db_ok = config.DB_PATH.exists()
        # ⚠⚠ 2026-12-14（用户）：「当前月份按照容器 TZ= 算。」
        #
        #   容器内 TZ=Asia/Shanghai（Dockerfile ENV），这里返回的是**容器本地时间**，
        #   不是 UTC。前端用它判断「当前月份」，避免浏览器时区不同导致差一天。
        now = datetime.now()
        return {
            "status": "ok" if db_ok else "degraded",
            "database_exists": db_ok,
            "version": app.version,
            # 容器本地时间（TZ 决定），格式 YYYY-MM-DD HH:MM:SS
            "server_time": now.strftime("%Y-%m-%d %H:%M:%S"),
            # 当前月份 key（YYYY-MM），前端直接用
            "server_month": now.strftime("%Y-%m"),
        }

    _mount_frontend(app)
    return app


def _mount_frontend(app: FastAPI) -> None:
    """托管前端构建产物；未构建时给出明确提示而不是 404。

    前后台是同一份构建里的两个 HTML 入口：
      * `index.html` —— 前台，走 hash 路由，路径永远落到它；
      * `admin.html` —— 独立管理后台，只在当前后台路径（默认 `/admin`）下返回。

    后台路径存在数据库里、可以随时在后台改，所以这里**不能**把 `/admin`
    写死成路由参数，必须在兜底路由里按请求实时判断。
    """
    static_dir = config.STATIC_DIR
    assets_dir = static_dir / "assets"
    index_file = static_dir / "index.html"
    admin_file = static_dir / "admin.html"

    # 前端壳（index.html / admin.html）不缓存。
    # 为什么：这两个文件里写死了带 hash 的资源路径，一旦被浏览器缓存，
    # 手机端可能缓存旧资源——改了布局后需要避免继续使用旧静态文件。
    shell_headers = {
        "Cache-Control": "no-store, must-revalidate",
        # 配合 no-store 双保险：某些代理/旧浏览器对 no-store 处理不严，
        # 明确不要缓存副本。
        "Pragma": "no-cache",
        "Expires": "0",
    }

    if assets_dir.exists():
        # ⚠ 2026-12-01（用户要求「加上 Cache-Control: no-cache」）：
        #
        # 原来直接用 `app.mount("/assets", StaticFiles(...))`，响应**没有任何
        # Cache-Control** —— 浏览器会按 Last-Modified 做启发式缓存
        # （通常是文件年龄的 10%）。表现为：
        #   部署后刷新，HTML 是新的，但某个 chunk 还是旧的，
        #   于是页面报「找不到模块」或者界面没变化。
        #
        # 现在的策略：
        #   · `no-cache` = **允许缓存，但每次必须先向服务器验证**。
        #     文件没变时服务端回 304（几乎零开销），变了立刻拿新的。
        #   · 不用 `no-store`：资源体积大（element/echarts 上 MB），
        #     每次都全量下载太浪费。
        #
        # 子类而不是改 mount：mount 不接受 headers 参数。
        class _NoCacheStatic(StaticFiles):
            async def get_response(self, path, scope):
                resp = await super().get_response(path, scope)
                resp.headers["Cache-Control"] = "no-cache"
                return resp

        app.mount("/assets", _NoCacheStatic(directory=assets_dir), name="assets")

    @app.get("/", include_in_schema=False)
    def root():
        if index_file.exists():
            return FileResponse(index_file, headers=shell_headers)
        return HTMLResponse(_fallback_page(), status_code=200, headers=shell_headers)

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str, request: Request, db: Session = Depends(get_db)):
        # API 路径绝不回退到前端
        if full_path.startswith("api/"):
            return JSONResponse({"detail": "接口不存在"}, status_code=404)

        # 生产模式禁用 OpenAPI 后，兜底路由也必须返回真正的 404，而不是 SPA HTML。
        if config.is_production() and full_path.strip("/") in {
            "docs", "docs/oauth2-redirect", "redoc", "openapi.json",
        }:
            return JSONResponse({"detail": "Not Found"}, status_code=404)

        # 管理后台入口（含子路由）。路径每次请求都从数据库读，改完立即生效。
        if admin_path.is_admin_url(full_path, db):
            if admin_file.exists():
                return FileResponse(admin_file, headers=shell_headers)
            return HTMLResponse(_fallback_page(admin=True), status_code=200, headers=shell_headers)

        # 不把构建产物中的 admin.html 当作固定匿名别名直出。
        # 后台壳只能经当前自定义入口（含子路由）返回，避免“隐藏路径”被绕过。
        if full_path.strip("/").lower() == "admin.html":
            return JSONResponse({"detail": "Not Found"}, status_code=404)

        candidate = (static_dir / full_path).resolve()
        if (
            full_path
            and static_dir.resolve() in candidate.parents
            and candidate.is_file()
        ):
            return FileResponse(candidate)
        if index_file.exists():
            return FileResponse(index_file, headers=shell_headers)
        return HTMLResponse(_fallback_page(), status_code=200, headers=shell_headers)


def _fallback_page(admin: bool = False) -> str:
    title = "管理后台" if admin else APP_NAME
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>{title}</title>
<style>body{{font-family:system-ui,"Microsoft YaHei",sans-serif;background:#151a20;color:#e8eef5;
display:flex;align-items:center;justify-content:center;height:100vh;margin:0}}
.box{{max-width:640px;padding:32px;border:1px solid #2b3541;border-radius:12px;background:#1c232b}}
code{{background:#222b34;padding:2px 6px;border-radius:4px}}</style></head>
<body><div class="box"><h1>{title}</h1>
<p>{config.SPA_FALLBACK_HINT}</p>
<p>接口文档：<a style="color:#38bdf8" href="/docs">/docs</a>　健康检查：<a style="color:#38bdf8" href="/api/health">/api/health</a></p>
<p>构建前端：<code>cd frontend &amp;&amp; pnpm install &amp;&amp; pnpm build</code></p></div></body></html>"""


app = create_app()
