"""数据管理接口：概览、备份、下载、恢复。

整组接口都挂在数据管理鉴权之后 —— 页面可能公网分享，备份下载与恢复
是破坏性操作，不能匿名访问。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from .. import config
from ..deps import get_db
from .admin import require_admin
from ..services import admin_auth, audit_log, auto_backup, backup_service, runtime_logs
from ..services.backup_service import BackupError
from ..services.runtime_logs import LogFileError

router = APIRouter(prefix="/api/data", tags=["数据管理"], dependencies=[Depends(require_admin)])


def _require_current_admin_password(db: Session, password: str | None) -> None:
    """恢复数据库前重新验证当前管理员口令，避免仅凭短期令牌改掉持久化凭据。"""
    if not password or not admin_auth.password_matches(db, password):
        raise HTTPException(status_code=403, detail="管理员密码验证失败")


class AutoBackupSettingsUpdate(BaseModel):
    """自动备份设置（2026-12-18 用户要求）。"""

    model_config = ConfigDict(extra="forbid")

    enabled: bool
    interval_hours: int = Field(
        ..., ge=auto_backup.MIN_INTERVAL_HOURS, le=auto_backup.MAX_INTERVAL_HOURS,
        description="间隔小时（1–720）",
    )
    keep: int = Field(
        ..., ge=auto_backup.MIN_KEEP, le=auto_backup.MAX_KEEP,
        description="保留最近多少个自动备份（1–50）",
    )


@router.get("/overview", summary="数据概览（记录数、未处理通知、最近更新、库大小、图片数）")
def overview():
    return backup_service.database_overview()


@router.get("/orphan-images", summary="孤儿图片列表（没被任何记录引用的图）")
def orphan_images():
    """孤儿图片（用户 2026-11-26）。

    用户原话：
        「再加一个admin-stat显示孤儿图片数量，点开后显示图片列表，
          显示文件名 上传时间 等。可以直接显示原图，用el-image-viewer__wrapper展示。」

    孤儿 = 在 image_records 里，但 hash 没被任何业务记录引用。
    典型来源：同一订单先后传了两张不同的图，订单只认最后一张；
    以及上传后取消编辑留下的图。

    ⚠ 2026-12-03：每条带 `file_exists` ——
      文件已丢失的记录点「原图」会 404（用户报「孤儿图片 ID7 显示占位符加载失败」），
      前端据此区分展示。见 `backup_service.list_orphan_images()` 的说明。
    """
    return {"items": backup_service.list_orphan_images()}


@router.delete(
    "/orphan-images/missing",
    summary="清理「文件已丢失」的孤儿图片记录",
    dependencies=[Depends(require_admin)],
)
def purge_missing_orphans():
    """删除文件已不存在的孤儿图片记录（用户 2026-12-03）。

    用户原话：
        「孤儿图片 ID7 点原图 显示占位符加载失败。
          说明实际已没这个图片了，但是提醒还在。」

    这类记录已经完全无用：文件没了、原图打不开、也没法重新识别。
    留着只会让列表里永远挂着一个打不开的破图。

    ⚠ 只删「文件确实不存在」且「hash 没被任何业务记录引用」的。
      有业务记录引用的即使文件丢了也不删 —— 那是数据完整性问题，
      该报警让人去恢复图片，不是静默删记录。
    """
    return backup_service.purge_missing_image_records()


@router.get("/backups", summary="备份列表")
def backups():
    return {"items": backup_service.list_backups()}


@router.post("/backup", summary="立即备份数据库")
def create_backup():
    try:
        return backup_service.create_backup(note="手动备份")
    except BackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/auto-backup", summary="自动备份设置与运行状态")
def auto_backup_status(db: Session = Depends(get_db)):
    return auto_backup.get_status(db)


@router.put("/auto-backup", summary="保存自动备份设置（立即生效）")
def update_auto_backup(payload: AutoBackupSettingsUpdate, db: Session = Depends(get_db)):
    auto_backup.save_settings(
        db, enabled=payload.enabled, interval_hours=payload.interval_hours, keep=payload.keep
    )
    db.commit()
    # 配置改完立即生效：启用则重启线程（首次到期会很快执行一次），关闭则停止线程
    auto_backup.get_service().restart()
    # 降低了保留份数时立即按新口径清理旧的自动备份（只动 auto-backup-*.db）
    removed = auto_backup.prune_auto_backups(payload.keep)
    audit_log.log_change(
        "自动备份设置已保存：%s，间隔 %s 小时，保留 %s 份%s",
        "启用" if payload.enabled else "关闭",
        payload.interval_hours,
        payload.keep,
        f"，已清理旧自动备份 {len(removed)} 份" if removed else "",
    )
    return {**auto_backup.get_status(db), "removed": removed}


@router.post("/auto-backup/run", summary="立即执行一次自动备份（含按保留份数清理）")
def run_auto_backup_now():
    result = auto_backup.get_service().run_once(reason="manual")
    if not result.get("ok"):
        raise HTTPException(
            status_code=409 if result.get("busy") else 400,
            detail=result.get("error") or "自动备份失败",
        )
    return result


@router.get("/backups/{name}/download", summary="下载备份文件")
def download_backup(name: str):
    try:
        path = backup_service.resolve_backup(name)
    except BackupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=path.name,
    )


@router.post("/backups/{name}/inspect", summary="检查备份文件是否可用")
def inspect_backup(name: str):
    try:
        path = backup_service.resolve_backup(name)
        return backup_service.inspect_database(path)
    except BackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/backups/{name}", summary="删除备份文件")
def delete_backup(name: str):
    try:
        return backup_service.delete_backup(name)
    except BackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/restore/{name}", summary="用备份恢复数据库（恢复前自动备份当前库）")
def restore_backup(
    name: str,
    x_admin_password: str = Header(default="", alias="X-Admin-Password"),
    db: Session = Depends(get_db),
):
    _require_current_admin_password(db, x_admin_password)
    try:
        return backup_service.restore_backup(name)
    except BackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/restore", summary="上传数据库文件并恢复（请求体为原始二进制）")
async def restore_upload(
    request: Request,
    x_admin_password: str = Header(default="", alias="X-Admin-Password"),
    db: Session = Depends(get_db),
):
    # 先在读文件到内存之前完成口令复核。
    _require_current_admin_password(db, x_admin_password)
    data = await request.body()
    try:
        return backup_service.restore_from_bytes(data)
    except BackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/logs", summary="查看日志文件列表")
def logs():
    """返回 data/logs 下的应用运行日志文件（含 last modified），给后台日志页。"""
    return {
        "items": runtime_logs.list_log_files(),
        "directory": str(config.LOG_DIR),
        "file_name": runtime_logs.LOG_FILE_NAME,
    }


@router.get("/logs/content", summary="读取日志文件末尾内容（后台日志页）")
def log_content(
    name: str = Query(..., description="日志文件名（只能是 data/logs 下的文件）"),
    lines: int = Query(
        runtime_logs.DEFAULT_TAIL_LINES, ge=1, le=runtime_logs.MAX_TAIL_LINES,
        description="读取末尾多少行",
    ),
):
    try:
        return runtime_logs.read_log_tail(name, max_lines=lines)
    except LogFileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
