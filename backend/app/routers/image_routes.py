"""业务记录图片关联的三个路由（用户 2026-11-22）。

用户需求：
    「给 充电数据管理 加油数据管理 月综合统计 每条记录增加图片关联功能，
      就放在编辑页面 el-dialog is-align-center edit-record-dialog，
      打开编辑页面的时候自动显示图片，需要有更换图片功能。」

三个 router（charging / fuel / monthly）的图片关联逻辑完全一样，
所以用工厂函数生成，避免三处重复代码、也避免将来改一处漏两处。

生成的路由（以 charging 为例）：
    GET    /api/charging/{id}/image       取当前关联的图片（元信息）
    GET    /api/charging/{id}/image/file  取原图字节（预览/下载）
    POST   /api/charging/{id}/image       挂图片（body: {image_id}）—— 更换图片
    DELETE /api/charging/{id}/image       解绑（不删图片文件）

**2026-11-22 起**：图片路径不再存数据库，由「监控目录 + image_name」现场拼
（用户原话「定订单表有image_name了 不需要image_path啊」）。
所以 `/image/file` 这条路由**不需要 image_id**，靠 record_id + 业务表里的
image_name 就能定位文件 —— 这也让「删掉异常管理的坏图」不再影响订单的图片显示。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import get_db
from ..services import image_link
from .admin import require_admin


class ImageBindIn(BaseModel):
    """挂图片请求体。"""

    model_config = {"extra": "forbid"}

    image_id: int = Field(ge=1)


def make_image_routes(
    router: APIRouter,
    *,
    biz: str,
    id_param: str,
    path: str = "/{record_id}/image",
    id_field: str,
    model,
) -> None:
    """给某个 router 注册三个图片关联路由。

    Args:
        router: 目标 APIRouter（已带 prefix）
        biz: 业务类型（charge_order / fuel_order / monthly_report）
        id_param: 路径参数名（FastAPI 需要与路径里的 `{xxx}` 一致）
        path: 路径模板
        id_field: 业务模型的 id 属性名（一般就是 "id"）
        model: 业务模型类，用于校验记录存在
    """
    label = image_link.BIZ_LABELS.get(biz, "记录")

    # FastAPI 的路径参数名必须与 `{...}` 同名，所以这里统一用 record_id，
    # 由 id_field 去模型上取值。
    @router.get(
        path,
        summary=f"取{label}关联的图片",
        name=f"get_{biz}_image",
        dependencies=[Depends(require_admin)],
    )
    def _get_image(record_id: int, db: Session = Depends(get_db)):
        record = db.get(model, record_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"{label}不存在")
        image = image_link.linked_image(db, biz, getattr(record, id_field))
        return {"image": image_link.image_payload(image)}

    @router.get(
        path + "/file",
        summary=f"读取{label}关联的原图",
        name=f"get_{biz}_image_file",
        dependencies=[Depends(require_admin)],
    )
    def _get_image_file(record_id: int, db: Session = Depends(get_db)):
        """按「监控目录 + 业务表的 image_name」读原图（用户 2026-11-22）。

        为什么不走 `/api/ocr/images/{image_id}/file`：
          那条路由依赖 image_records 表。现在业务表自带 image_name，
          路径可以现场拼出来，不需要图片表，也不会因为删掉异常管理的
          坏图而让订单的图片打不开。
        """
        from ..services import image_store

        record = db.get(model, record_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"{label}不存在")

        name = getattr(record, "image_name", None)
        if not name:
            raise HTTPException(status_code=404, detail=f"{label}没有关联图片")

        path_obj = image_link.resolve_path(db, biz, name)
        if path_obj is None or not path_obj.is_file():
            raise HTTPException(
                status_code=404,
                detail=f"图片文件不存在：{name}",
            )
        return FileResponse(
            path_obj,
            media_type=image_store.mime_of(path_obj),
            headers={"Cache-Control": "no-cache"},
        )

    @router.post(
        path,
        summary=f"给{label}挂图片（更换图片）",
        name=f"bind_{biz}_image",
        dependencies=[Depends(require_admin)],
    )
    def _bind_image(
        record_id: int, payload: ImageBindIn, db: Session = Depends(get_db)
    ):
        record = db.get(model, record_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"{label}不存在")
        try:
            image = image_link.bind_image(
                db, biz, getattr(record, id_field), payload.image_id
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        db.commit()
        return {"ok": True, "image": image_link.image_payload(image)}

    @router.delete(
        path,
        summary=f"解除{label}的图片关联（不删图片）",
        name=f"unbind_{biz}_image",
        dependencies=[Depends(require_admin)],
    )
    def _unbind_image(record_id: int, db: Session = Depends(get_db)):
        record = db.get(model, record_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"{label}不存在")
        n = image_link.unbind_image(db, biz, getattr(record, id_field))
        db.commit()
        return {"ok": True, "unbound": n}

    @router.delete(
        path + "/purge",
        summary=f"解除{label}的图片关联并删除 NAS 上的原图文件",
        name=f"purge_{biz}_image",
        dependencies=[Depends(require_admin)],
    )
    def _purge_image(record_id: int, db: Session = Depends(get_db)):
        """解绑 + 删文件（用户 2026-11-26）。

        用户原话：「垃圾桶（清除图片）修改为 解绑+删除NAS图片」

        执行顺序（**必须先解绑再查引用**，否则查到的"引用"就是这条记录自己）：
          1. 记下当前 image_name / image_hash
          2. 解绑（清空业务表两列）
          3. 查这个 hash 还有没有**别的**记录引用
             · 有 → 只解绑，不删文件，返回原因（保护其它记录的凭证）
             · 没有 → 删 NAS 文件 + 删 image_records 记录 + 清 OCR 缓存
          4. 一起 commit

        安全边界：
          · 只删「监控目录 / originals 里由系统管理的文件」，
            不碰用户自己放进来的其它文件；
          · 文件删不掉（权限/占用）时只解绑，不报错，但如实返回。
        """
        from .. import config
        from ..models import ImageRecord
        from ..services import image_store, ocr_cache

        record = db.get(model, record_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"{label}不存在")

        name = getattr(record, "image_name", None)
        digest = getattr(record, "image_hash", None)
        if not name:
            raise HTTPException(status_code=400, detail=f"{label}没有关联图片")

        # ① 解绑（先做，这样下面查引用时不会算上自己）
        image_link.unbind_image(db, biz, getattr(record, id_field))
        db.flush()

        # ② 还有别的记录在用这张图吗？
        others = image_link.records_referencing(db, name, digest)
        if others:
            db.commit()
            names = "、".join(f"{lbl}#{rid}" for lbl, rid in others)
            return {
                "ok": True,
                "unbound": 1,
                "file_deleted": False,
                "reason": f"这张图还被其它记录引用（{names}），只解绑未删文件",
            }

        # ③ 删 NAS 文件
        img = None
        if digest:
            img = db.execute(
                select(ImageRecord).where(ImageRecord.file_hash == digest)
            ).scalars().first()

        removed: list[str] = []
        target = None
        if img is not None:
            target = image_store.resolve_image_path(img, config.DATA_DIR)
        if target is None:
            # image_records 里没有（或路径解析失败）→ 用「监控目录 + 文件名」拼
            target = image_link.resolve_path(db, biz, name)

        if target is not None and target.is_file():
            try:
                target.chmod(0o644)   # 上传的原件是只读的，先解除
            except OSError:
                pass
            try:
                target.unlink()
                removed.append(str(target))
            except OSError:
                pass

        # ④ 清 image_records + OCR 缓存
        if img is not None:
            ocr_cache.delete(db, img.file_name)
            db.flush()
            db.delete(img)
        ocr_cache.delete(db, name)
        db.commit()

        if removed:
            msg = "已解除关联并删除 NAS 上的原图文件"
        elif target is None:
            msg = "已解除关联；未找到对应的图片文件（可能已被手动删除）"
        else:
            msg = "已解除关联；文件删除失败（可能被占用或无权限），文件仍在 NAS 上"
        return {
            "ok": True,
            "unbound": 1,
            "file_deleted": bool(removed),
            "removed_files": removed,
            "message": msg,
        }


__all__ = ["make_image_routes", "ImageBindIn"]
