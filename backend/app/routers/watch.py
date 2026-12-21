"""数据源目录监控接口。

后台监控 APP 月报、充电订单、加油机照片三个目录，自动识别入库，异常进入通知。
目录路径与轮询间隔在后台系统设置里维护。

接口一览
--------
    GET  /api/watch/status              运行状态 + 三个目录体检结果（后台）
    GET  /api/watch/settings            目录路径与开关配置（后台）
    PUT  /api/watch/settings            保存路径 / 开关 / 轮询间隔（后台）
    POST /api/watch/check               保存前试检一个目录能不能用（后台）
    POST /api/watch/scan                立即扫描一次（不等下一轮，后台）
    POST /api/watch/pick-dir            列出某个父目录下的子目录，方便挑选路径（后台）

设计取舍
--------
* 目录路径**不自动创建**：填错了就报「目录不存在」，绝不 mkdir，
  否则一堆错误路径下会凭空多出空目录，用户更难看出问题。
* `PUT /settings` 保存后立即重启监控线程，不用重启容器。
* `POST /scan` 是同步的：一次最多处理 `MAX_PER_ROUND` 张图，
  扫描结果直接返回，用户可以马上知道「刚才那张图怎么没入库」。
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..config import DATA_DIR
from ..deps import get_db
from ..services import audit_log, paddle_engine, paddle_installer, watch_service, watch_settings
from .admin import require_admin

router = APIRouter(prefix="/api/watch", tags=["数据源目录监控"])


# ---------------------------------------------------------------------------
# 请求模型
# ---------------------------------------------------------------------------


class WatchItemUpdate(BaseModel):
    """单个监控项的可改项。

    ⚠ **不再包含 path**（用户 2026-11-17 要求删除修改路径功能）：
        路径由 docker-compose.yml 的挂载固定，后台改它没有意义 ——
        改了只是改一个字符串，挂载不会跟着变，反而制造"看着改了其实没用"的假象。
        用 `extra="forbid"` 让传 path 直接 422，避免前端旧版本静默无效。
    """

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(description="charge / monthly / fuel")
    enabled: bool | None = None


class WatchSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = Field(default=None, description="全局开关")
    skip_existing: bool | None = Field(
        default=None,
        description="忽略首次接入时目录里已存在的文件（默认开启）",
    )
    interval_minutes: int | None = Field(
        default=None,
        ge=watch_service.MIN_INTERVAL_MIN,
        le=watch_service.MAX_INTERVAL_MIN,
        description="轮询间隔（分钟，最低 1 分钟 = 60 秒）",
    )
    items: list[WatchItemUpdate] = Field(default_factory=list)


class CheckPayload(BaseModel):
    """（已停用）历史上用于"试检任意路径"。

    保留类定义是因为外部脚本/测试可能还引用它；
    接口本身已改为不接收路径（用户 2026-11-17 删除改路径功能）。
    """

    model_config = ConfigDict(extra="forbid")

    kind: str
    path: str = Field(default="", max_length=500)


# ---------------------------------------------------------------------------
# 状态与配置
# ---------------------------------------------------------------------------


@router.get(
    "/status",
    summary="目录监控运行状态与三个目录的体检结果（管理后台）",
    dependencies=[Depends(require_admin)],
)
def watch_status(db: Session = Depends(get_db)):
    return watch_service.status(db)


@router.get(
    "/settings",
    summary="目录监控配置（管理后台）",
    dependencies=[Depends(require_admin)],
)
def get_settings(db: Session = Depends(get_db)):
    data = watch_settings.read_settings(db)
    return {
        **data,
        "interval_minutes": watch_service.get_interval_minutes(db),
        "interval_range": {
            "min": watch_service.MIN_INTERVAL_MIN,
            "max": watch_service.MAX_INTERVAL_MIN,
            "unit": "minute",
        },
        "kinds": [
            {"kind": kind, "label": watch_settings.LABEL_BY_KIND[kind]}
            for kind in watch_settings.KINDS
        ],
        "duplicate_paths": watch_settings.duplicate_paths(db),
        # 说明文字放在后端：前端只负责展示，口径改一次就够
        "notes": [
            "目录决定业务类型，不需要也不允许系统去猜图片属于哪一类。",
            # ⚠ 2026-12-13（用户）：原文「不删除你的原图」是错的 ——
        #   编辑订单页的「删除图片」会真删 NAS 原图。
        #   这里只描述扫描行为。
        "扫描时只读不写：不复制、不移动、不改名。"
        "（在订单编辑页手动「删除图片」会删除对应原图，那是你主动操作）",
            "同一张图片（内容相同）不会被重复入账，换个文件名放进来也不会。",
            "文件写入完成后才会处理（默认静置 20 秒），正在拷贝的照片会等下一轮。",
            "识别或校验不通过时不会写库，而是进「OCR 异常管理」等人工核对。",
            "目录不存在或没有读取权限会在「通知与异常」里提醒（仅后台可见）。",
        ],
    }


@router.put(
    "/settings",
    summary="保存目录监控配置（立即生效，管理后台）",
    dependencies=[Depends(require_admin)],
)
def update_settings(payload: WatchSettingsUpdate, db: Session = Depends(get_db)):
    """保存开关 / 轮询间隔，然后按新配置重启监控线程。

    ⚠ **不再支持修改路径**（用户 2026-11-17 要求）：
        路径由 docker-compose.yml 的挂载固定，改了也不会真的生效，
        只会造成"界面上看着改了、实际还在读旧目录"的假象。
        要换目录 → 改 `.env` 里的 `WATCH_*_DIR` 后重启容器。
    """
    unknown = [item.kind for item in payload.items if item.kind not in watch_settings.KINDS]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"未知的监控类型：{'、'.join(unknown)}；只能是 "
                   + " / ".join(watch_settings.KINDS),
        )

    # 改之前的值（用于审计日志记录 old→new）
    before_interval = watch_service.get_interval_minutes(db)
    before_global = watch_settings.get_global_enabled(db)
    before_skip = watch_settings.get_skip_existing(db)
    before_kinds = {kind: watch_settings.get_enabled(db, kind) for kind in watch_settings.KINDS}

    for item in payload.items:
        # 加油机照片：识别引擎没装时不允许启用（用户 2026-11-15 的要求）
        #
        # 为什么必须在后端拦：通用引擎读七段数码管只有 4/21，
        # 启用后每张照片注定转人工，等于把队列刷满噪音。
        # 前端已禁用开关，这里再兜一层，防止直接调接口绕过。
        if item.kind == "fuel" and item.enabled:
            if not paddle_engine.available(DATA_DIR):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "「加油机照片」需要先安装 PaddleOCR 识别引擎（当前用通用引擎识别不了"
                        "加油机数码管，照片会全部转人工）。请在同一张卡片里点「下载依赖」，"
                        "安装完成后再启用。"
                    ),
                )
        watch_settings.set_kind(db, item.kind, enabled=item.enabled)

    if payload.enabled is not None:
        watch_settings.set_global_enabled(db, payload.enabled)
    if payload.skip_existing is not None:
        watch_settings.set_skip_existing(db, payload.skip_existing)
    if payload.interval_minutes is not None:
        watch_service.set_interval_minutes(db, payload.interval_minutes)
    db.commit()

    # 审计日志（2026-12-18 用户）：保存设置本身也要有记录，并写出 old→new 的值。
    # 之前只靠 watch_service 打「已停止/已启动」，看不出到底改了什么。
    after_interval = watch_service.get_interval_minutes(db)
    after_global = watch_settings.get_global_enabled(db)
    after_skip = watch_settings.get_skip_existing(db)
    after_kinds = {kind: watch_settings.get_enabled(db, kind) for kind in watch_settings.KINDS}
    changes: list[str] = []
    if before_interval != after_interval:
        changes.append(f"轮询间隔 {before_interval} → {after_interval} 分钟")
    if before_global != after_global:
        changes.append(f"总开关 {'开' if before_global else '关'} → {'开' if after_global else '关'}")
    if before_skip != after_skip:
        changes.append(f"忽略已有文件 {'开' if before_skip else '关'} → {'开' if after_skip else '关'}")
    for kind in watch_settings.KINDS:
        if before_kinds.get(kind) != after_kinds.get(kind):
            label = watch_settings.LABEL_BY_KIND.get(kind, kind)
            changes.append(
                f"{label}开关 {'开' if before_kinds.get(kind) else '关'} → "
                f"{'开' if after_kinds.get(kind) else '关'}"
            )
    if changes:
        audit_log.log_change("目录监控设置已修改：%s", "；".join(changes))
    else:
        audit_log.log_change("目录监控设置已保存（无变化）")

    # 路径/开关改完必须立即生效：重启后台线程（容器不用重启）
    service = watch_service.get_service()
    service.restart(db)

    data = watch_settings.read_settings(db)
    duplicates = watch_settings.duplicate_paths(db)
    return {
        **data,
        "interval_minutes": watch_service.get_interval_minutes(db),
        "duplicate_paths": duplicates,
        "running": service.running,
        "message": (
            "已保存，监控线程已按新配置重启"
            if service.running
            else "已保存（全局开关关闭时监控线程不启动）"
        ),
    }


@router.post(
    "/reset-baseline",
    summary="清除「忽略已存在文件」的基线，让目录里的旧图重新纳入处理（管理后台）",
    dependencies=[Depends(require_admin)],
)
def reset_baseline(
    kind: str | None = Query(None, description="只重置某一类：charge / monthly / fuel"),
    db: Session = Depends(get_db),
):
    """把基线清掉，下一轮扫描就会把目录里**所有**图片当成新文件处理。

    什么时候用：先接入监控、后想补录历史；或者把一大批旧图拷进目录但保留了原 mtime，
    被"忽略已存在"跳过了。

    ⚠ 会产生大量待处理项（含"疑似重复"通知），确认后再点。
    """
    if kind and kind not in watch_settings.KINDS:
        raise HTTPException(
            status_code=422,
            detail=f"未知的监控类型：{kind}；只能是 " + " / ".join(watch_settings.KINDS),
        )
    watch_settings.clear_baseline(db, kind)
    db.commit()
    return {
        "ok": True,
        "cleared": [kind] if kind else list(watch_settings.KINDS),
        "message": (
            "基线已清除，下一轮扫描会把目录里已有的图片全部重新处理一遍"
        ),
        "skip_existing": watch_settings.get_skip_existing(db),
    }


@router.post(
    "/check",
    summary="重新检查当前三个监控目录是否可用（管理后台）",
    dependencies=[Depends(require_admin)],
)
def check_directory(
    kind: str | None = Query(None, description="只查某一类：charge / monthly / fuel"),
    db: Session = Depends(get_db),
):
    """重新体检目录（不创建目录、不写任何文件）。

    ⚠ 路径不可指定（用户 2026-11-17 要求删除改路径功能）：
        只检查**当前挂载**的那三个目录，用于"我怀疑挂载有问题"时手动重查。
        状态接口本来就会返回体检结果，这个接口是给"立即刷新"按钮用的。

    典型用途：NAS 上改了目录权限后，不用等下一轮，点一下就知道能不能读。
    """
    if kind and kind not in watch_settings.KINDS:
        raise HTTPException(
            status_code=422,
            detail=f"未知的监控类型：{kind}；只能是 " + " / ".join(watch_settings.KINDS),
        )
    kinds = (kind,) if kind else watch_settings.KINDS
    items = []
    for item in kinds:
        path = watch_settings.get_path(db, item)
        items.append(watch_settings.check_dir(item, path).as_dict())
    return {"items": items, "ok": all(i["ok"] for i in items)}


# ---------------------------------------------------------------------------
# 立即扫描
# ---------------------------------------------------------------------------


@router.post(
    "/scan",
    summary="立即扫描一次数据源目录（不等下一轮，管理后台）",
    dependencies=[Depends(require_admin)],
)
def scan_now(db: Session = Depends(get_db)):
    """同步扫描一轮，返回每个目录发现了什么、处理结果如何。

    为什么要有这个按钮：轮询间隔默认 30 秒，用户改完路径或刚同步一张图，
    需要一个「我现在就想看结果」的入口（排障时尤其需要）。
    """
    if not watch_settings.get_global_enabled(db):
        raise HTTPException(
            status_code=409,
            detail="目录监控总开关未开启。请先在「系统设置 → 数据源目录监控」里启用。",
        )
    # 走 service.run_once：它带扫描互斥锁，避免和后台线程同时处理同一张图
    service = watch_service.get_service()
    outcomes = service.run_once()
    if not outcomes and service.last_error == "上一轮扫描还没结束（正在处理图片），本次跳过":
        raise HTTPException(
            status_code=409,
            detail="上一轮扫描还没结束（正在处理图片），请稍后再点一次。",
        )
    return {
        "ok": True,
        "items": outcomes,
        "discovered": sum(o["discovered"] for o in outcomes),
        "processed": sum(o["processed"] for o in outcomes),
        "written": sum(o["written"] for o in outcomes),
        "skipped": sum(o["skipped"] for o in outcomes),
        "failed": sum(o["failed"] for o in outcomes),
    }


# ---------------------------------------------------------------------------
# 目录浏览 —— 已删除（用户 2026-11-17）
# ---------------------------------------------------------------------------
#
# 原本 `/api/watch/browse` 是给"在页面上挑路径"用的。
# 既然后台不再允许修改路径（路径由 compose 挂载固定），
# 挑路径这个能力也就没有存在意义了 —— 留着只会让人以为"能选但不能保存"。
#
# 要换目录请编辑 `.env` 里的 WATCH_*_DIR 后重启容器。


@router.post(
    "/retry/{image_id}",
    summary="强制重新识别并入库某张图片（管理后台）",
    dependencies=[Depends(require_admin)],
)
def retry_image(image_id: int, db: Session = Depends(get_db)):
    """忽略「等人工处理」的拦截，重新跑一遍这张图。

    什么时候用：升级 OCR 引擎后（例如 RapidOCR → PaddleOCR），
    存量照片本来是「识别不全」转人工的，可以在这里重跑一次，
    不用先把通知一条条处理掉。

    ⚠ 幂等仍然生效：已入库的图会返回 already_done，不会重复写业务表。
    """
    from ..models import ImageRecord

    record = db.get(ImageRecord, image_id)
    if record is None:
        raise HTTPException(status_code=404, detail="图片记录不存在")

    outcome = watch_service.retry_file(db, record)
    return {"ok": True, "image_id": image_id, **outcome}


@router.post(
    "/retry-pending",
    summary="强制重跑所有「等人工处理」的图片（管理后台）",
    dependencies=[Depends(require_admin)],
)
def retry_pending(kind: str | None = Query(None, description="只重跑某一类：charge / monthly / fuel")):
    """批量重跑等待人工的图片（典型场景：换识别引擎之后）。"""
    if kind and kind not in watch_settings.KINDS:
        raise HTTPException(
            status_code=422,
            detail=f"未知的监控类型：{kind}；只能是 " + " / ".join(watch_settings.KINDS),
        )
    return watch_service.retry_waiting(kind)


# ---------------------------------------------------------------------------
# 可选依赖：PaddleOCR 引擎（用户 2026-11-15 要求做成可选功能）
# ---------------------------------------------------------------------------
#
# 加油机照片用通用引擎读不准（RapidOCR 实测 4/21），PaddleOCR 能到 20/21，
# 但依赖 324 MB + 模型 133 MB，所以**默认不装**：
# 用户在「数据源目录监控 → 加油机照片」卡片里自己点下载。


@router.get(
    "/engine",
    summary="OCR 引擎状态（含可选依赖的安装进度，管理后台）",
    dependencies=[Depends(require_admin)],
)
def engine_status():
    """返回：当前用哪个引擎、可选引擎装没装、正在装的话进度多少。"""
    return paddle_installer.status()


@router.post(
    "/engine/install",
    summary="下载并安装 PaddleOCR 依赖与模型（后台任务，管理后台）",
    dependencies=[Depends(require_admin)],
)
def install_engine():
    """启动后台安装线程，立即返回当前进度；前端轮询 `/engine` 看百分比。

    为什么是后台任务而不是同步等待：324 MB + 133 MB 要下几分钟，
    同步会卡住请求、还会被反向代理超时掐断。
    """
    result = paddle_installer.install_async()
    if not result.get("started"):
        raise HTTPException(status_code=409, detail=result.get("message") or "安装任务已在运行")
    return result


@router.post(
    "/engine/uninstall",
    summary="卸载 PaddleOCR 依赖与模型（释放空间，管理后台）",
    dependencies=[Depends(require_admin)],
)
def uninstall_engine():
    """删掉下载的依赖与模型（业务数据不受影响）。

    用户可能只是想腾空间，或者装坏了要重装。
    正在跑安装任务时不允许卸载（会互相踩文件）。
    """
    import shutil

    if paddle_installer.current_state().running:
        raise HTTPException(status_code=409, detail="安装任务正在运行，请等它结束")
    root = paddle_installer.install_root()
    removed = False
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
        removed = True
    paddle_engine.reset_for_tests()
    paddle_installer.reset_state()
    return {
        "ok": True,
        "removed": removed,
        "message": "已卸载 PaddleOCR 依赖与模型（加油机照片将退回通用引擎）" if removed
                   else "本来就没有安装",
        **paddle_installer.status(),
    }


__all__ = ["router"]
