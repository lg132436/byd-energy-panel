"""独立管理后台的接口：入口配置、登录鉴权、系统设置、页面品牌。

前后台分离的约定：

* 前台（`/`）只调用只读接口，永远不需要令牌；
* 后台（默认 `/admin`）先登录拿令牌，之后所有管理操作都带
  `X-Admin-Token` 请求头。下载 / 原图也必须带该头，不接受 URL 中的令牌。

`require_admin` 是唯一的守卫入口，新增 / 编辑 / 删除 / 备份恢复 / 系统设置
全部复用它 —— 不能只靠前端隐藏按钮来做权限控制。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..deps import get_db
from ..services import admin_auth, admin_path, brand, notes, update_check
from ..version import APP_VERSION

router = APIRouter(prefix="/api/admin", tags=["管理后台"])


def require_admin(
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    db: Session = Depends(get_db),
) -> None:
    """受保护接口的依赖：校验后台登录令牌。

    只接受请求头，避免管理令牌进入访问日志、浏览器历史或 Referer。
    """
    if not admin_auth.configured(db):
        raise HTTPException(status_code=403, detail="后台管理入口未启用（未配置管理密码）")
    if not admin_auth.verify(x_admin_token):
        raise HTTPException(status_code=401, detail="需要先登录管理后台")


# --------------------------------------------------------------------------
# 入口配置（公开：后台页面启动时读取）
# --------------------------------------------------------------------------


#: 图标缓存策略（2026-12-14）。
#:
#: ⚠⚠ 用户：「已有图标 保存设置 刷新 只更新 side-logo
#:   强制刷新 才更新 favicon。」
#:
#: 根因之一：响应完全**没有 Cache-Control**，
#:   浏览器会按默认启发式缓存（Chrome 对 favicon 尤其顽固）。
#:
#: 现在明确告诉浏览器：**每次都重新取**。
#: 注意应用层已经用 `?v=时间戳` 做缓存破坏，这里是双保险。
_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}


@router.get("/config", summary="后台入口配置（当前路径、品牌、是否已启用密码）")
def config_info(
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    db: Session = Depends(get_db),
):
    current = admin_path.get_path(db)
    result = {
        "version": APP_VERSION,
        "enabled": admin_auth.configured(db),
        "min_password_len": admin_auth.MIN_PASSWORD_LEN,
        "brand": brand.read_settings(db),
        "path_hint": admin_path.MESSAGE_HINT,
        "reserved_paths": sorted(admin_path.RESERVED),
    }
    # 自定义后台路径不作为鉴权边界，但也不应主动告诉匿名访客。
    # 只有持有效管理员令牌时才返回当前路径；前端在登录前从当前 URL 推导 base。
    if admin_auth.verify(x_admin_token):
        result.update({"admin_path": current, "url": f"/{current}"})
    return result


@router.get(
    "/update-check",
    summary="检查 GitHub 最新 Release 是否有新版本",
    dependencies=[Depends(require_admin)],
)
def check_update():
    """系统设置「检查更新」按钮调用；只提示，不自动安装/重启。"""
    return update_check.check_for_update()


# --------------------------------------------------------------------------
# 登录 / 登出 / 状态
# --------------------------------------------------------------------------


class LoginPayload(BaseModel):
    # min_length 设为 0：空密码交给 admin_auth 判定并返回统一的 401 文案，
    # 而不是被 Pydantic 提前拦成 422，前端就不用区分两套错误。
    password: str = Field(default="", max_length=admin_auth.MAX_PASSWORD_LEN)


@router.get("/status", summary="后台登录状态（是否启用、当前是否已登录）")
def status(
    request: Request,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    db: Session = Depends(get_db),
):
    result = admin_auth.status(db, x_admin_token)
    # 不给匿名状态接口提供锁定倒计时/令牌 TTL 等可用于探测的细节。
    result.pop("locked_seconds", None)
    result.pop("token_ttl", None)
    return result


@router.post("/login", summary="管理员登录")
def login(payload: LoginPayload, request: Request, db: Session = Depends(get_db)):
    result = admin_auth.login(
        db, payload.password, client_key=admin_auth.client_key(request),
    )
    if not result["ok"]:
        raise HTTPException(
            status_code=401,
            detail=result["message"],
            headers={"X-Retry-After": str(result["retry_after"])} if result["retry_after"] else None,
        )
    return {"token": result["token"], "message": result["message"], "expires_in": admin_auth.TOKEN_TTL}


@router.post("/logout", summary="安全退出")
def logout(x_admin_token: str | None = Header(default=None, alias="X-Admin-Token")):
    admin_auth.logout(x_admin_token)
    return {"ok": True}


# --------------------------------------------------------------------------
# 管理员安全设置
# --------------------------------------------------------------------------


class PasswordPayload(BaseModel):
    old_password: str = Field(default="", max_length=admin_auth.MAX_PASSWORD_LEN)
    new_password: str = Field(default="", max_length=admin_auth.MAX_PASSWORD_LEN)


@router.put("/password", summary="修改管理员密码", dependencies=[Depends(require_admin)])
def update_password(payload: PasswordPayload, db: Session = Depends(get_db)):
    try:
        message = admin_auth.change_password(db, payload.old_password, payload.new_password)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "message": message}


# --------------------------------------------------------------------------
# 后台访问路径
# --------------------------------------------------------------------------


class PathPayload(BaseModel):
    admin_path: str = Field(default="", max_length=64)


@router.get("/path", summary="读取后台访问路径", dependencies=[Depends(require_admin)])
def get_path(db: Session = Depends(get_db)):
    current = admin_path.get_path(db)
    return {
        "admin_path": current,
        "url": f"/{current}",
        "hint": admin_path.MESSAGE_HINT,
        "reserved_paths": sorted(admin_path.RESERVED),
    }


@router.put("/path", summary="修改后台访问路径（立即生效）", dependencies=[Depends(require_admin)])
def update_path(payload: PathPayload, db: Session = Depends(get_db)):
    try:
        result = admin_path.set_path(db, payload.admin_path)
    except admin_path.AdminPathError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return {**result, "message": "后台访问路径已更新，旧地址立即失效"}


@router.post("/path/reset", summary="恢复默认后台访问路径", dependencies=[Depends(require_admin)])
def reset_path(db: Session = Depends(get_db)):
    result = admin_path.reset_path(db)
    db.commit()
    return {**result, "message": "已恢复默认后台访问路径"}


# --------------------------------------------------------------------------
# 品牌设置（标题 / 图标）
# --------------------------------------------------------------------------


class BrandUpdate(BaseModel):
    title: str | None = None
    icon_kind: str | None = None
    icon_value: str | None = None


@router.get("/brand", summary="读取页面标题与图标设置（公开，供登录页与前台头部使用）")
def get_brand(db: Session = Depends(get_db)):
    return brand.read_settings(db)


@router.put("/brand", summary="修改页面标题与图标", dependencies=[Depends(require_admin)])
def update_brand(payload: BrandUpdate, db: Session = Depends(get_db)):
    try:
        result = brand.update_settings(
            db,
            title=payload.title,
            icon_kind=payload.icon_kind,
            icon_value=payload.icon_value,
        )
        db.commit()
        return result
    except brand.BrandError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/brand/icon", summary="上传自定义图标", dependencies=[Depends(require_admin)])
async def upload_icon(
    request: Request,
    name: str | None = None,
    db: Session = Depends(get_db),
):
    """上传图标。

    ⚠ 2026-12-14（用户）：新增可选的 `name` 参数（原始文件名）。
      传了就用它存盘（如 `方程豹.png`），
      同时自动生成压缩版 `方程豹_m.png`，两个文件都保留。
    """
    data = await request.body()
    content_type = request.headers.get("content-type")
    # ⚠ 2026-12-14（用户）：上传后不要改图片的修改时间。
    #   前端把 File.lastModified（毫秒）放进 `x-file-mtime`，这里转成秒。
    mtime = None
    raw_mtime = request.headers.get("x-file-mtime")
    if raw_mtime:
        try:
            ms = float(raw_mtime)
            mtime = ms / 1000.0 if ms > 1e11 else ms
        except (TypeError, ValueError):
            mtime = None
    try:
        result = brand.save_icon_upload(
            db, data, content_type, original_name=name, mtime=mtime
        )
        db.commit()
        return result
    except brand.BrandError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/brand/icon", summary="恢复默认图标", dependencies=[Depends(require_admin)])
def reset_icon(db: Session = Depends(get_db)):
    result = brand.reset_settings(db)
    db.commit()
    return result


@router.delete(
    "/brand/icons/{name}",
    summary="删除 LOGO/ 里的一个图标",
    dependencies=[Depends(require_admin)],
)
def delete_uploaded_icon(name: str, db: Session = Depends(get_db)):
    """删除「已有图标」列表里的一张。

    ⚠ 2026-12-14（用户）：「「已有图标」列表直接点选
      也没有考虑到删除图标的问题？」

    删的是当前启用的图标时，会自动回退到预设闪电。
    """
    try:
        result = brand.delete_uploaded_icon(db, name)
        db.commit()
        return result
    except brand.BrandError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/brand/icon", summary="读取图标文件（公开）")
def get_brand_icon(name: str | None = None, db: Session = Depends(get_db)):
    """读取图标文件。

    ⚠⚠ 2026-12-14（用户）：「下次选择图标方式 上传图片 的时候
      自动显示 LOGO 文件夹已经有的图标。」

    所以加了可选的 `name` 参数：
      · 不传 → 返回当前启用的图标（原行为）
      · 传了 → 返回 LOGO/ 里那个文件（用于列表预览）

    ⚠ 安全：`name` 只允许纯文件名，拒绝路径穿越。
    """
    if name:
        found = brand.icon_file_by_name(name)
        if found is None:
            raise HTTPException(status_code=404, detail="图标不存在")
        path, mime = found
        return FileResponse(path, media_type=mime, headers=_NO_CACHE_HEADERS)

    found = brand.icon_file(db)
    if found is None:
        raise HTTPException(status_code=404, detail="当前没有自定义图标")
    path, mime = found
    return FileResponse(path, media_type=mime, headers=_NO_CACHE_HEADERS)


@router.get("/brand/preset-icon/{key}", summary="预设品牌图标文件（公开）")
def get_preset_icon(key: str):
    """返回 `backend/app/brand_presets/` 里的预设 LOGO。

    ⚠⚠ 2026-12-14（用户）：「把 ICO 下面的这些图标添加为
      后台 系统设置 页面品牌设置 预设图标」。

    公开只读：这些是产品内置素材，不含任何业务数据，
      登录页（未登录状态）也要显示品牌图标，所以不加鉴权。

    ⚠ 只认 `PRESET_IMAGES` 里登记的 key，不拼接路径 —— 天然挡掉 `../` 穿越。
    """
    found = brand.preset_image_by_key(key)
    if found is None:
        raise HTTPException(status_code=404, detail="预设图标不存在")
    path, mime = found
    return FileResponse(path, media_type=mime, headers=_NO_CACHE_HEADERS)


@router.get("/brand/favicon", summary="站点图标（favicon）", include_in_schema=False)
def favicon(db: Session = Depends(get_db)):
    found = brand.icon_file(db)
    if found is not None:
        path, mime = found
        return FileResponse(path, media_type=mime, headers=_NO_CACHE_HEADERS)
    # 没有自定义图标时返回一个内联 SVG 闪电
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        '<rect width="32" height="32" rx="8" fill="#1d4ed8"/>'
        '<path d="M18 4 8 18h6l-2 10 12-15h-7z" fill="#fff"/></svg>'
    )
    return Response(content=svg, media_type="image/svg+xml", headers=_NO_CACHE_HEADERS)


# --------------------------------------------------------------------------
# 统计总览「数据口径与注意事项」文案
# --------------------------------------------------------------------------


class NotesUpdate(BaseModel):
    title: str | None = None
    subtitle: str | None = None
    body: str | None = None


@router.get("/notes", summary="统计总览·数据口径与注意事项（公开，前台读取）")
def get_notes(db: Session = Depends(get_db)):
    return notes.read_notes(db)


@router.put("/notes", summary="修改数据口径说明", dependencies=[Depends(require_admin)])
def update_notes(payload: NotesUpdate, db: Session = Depends(get_db)):
    try:
        result = notes.update_notes(
            db,
            title=payload.title,
            subtitle=payload.subtitle,
            body=payload.body,
        )
        db.commit()
        return result
    except notes.NotesError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/notes", summary="恢复默认口径说明", dependencies=[Depends(require_admin)])
def reset_notes(db: Session = Depends(get_db)):
    result = notes.reset_notes(db)
    db.commit()
    return result
