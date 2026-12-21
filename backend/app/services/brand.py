"""页面品牌设置：标题与左侧图标。

标题和图标存在数据库 `app_settings` 里，由数据管理页修改，改完立即生效。
图标支持三种来源：
  * preset：内置的一组 emoji / 图标字符，零依赖；
  * upload：用户上传的图片，存到 `/data/uploads/`，与数据库一起持久化；
  * none  ：只显示文字标题。
"""

from __future__ import annotations

import base64
import re
import secrets
from urllib.parse import quote
from pathlib import Path

from sqlalchemy.orm import Session

from .. import config
from ..version import APP_NAME
from . import settings_store
from .image_store import apply_mtime

KEY_TITLE = "brand.title"
KEY_ICON_KIND = "brand.icon_kind"  # preset | upload | none
KEY_ICON_VALUE = "brand.icon_value"  # preset 时为字符；upload 时为文件名

DEFAULT_TITLE = APP_NAME
# 已保存的旧默认标题统一映射到当前项目名。
_OLD_DEFAULT_TITLES = {"车辆能耗与成本面板", "车辆能耗与费用面板"}
DEFAULT_ICON_KIND = "preset"
DEFAULT_ICON_VALUE = "⚡"

TITLE_MAX_LEN = 24

# 内置图标：都是单字符，天然支持深浅色（用文字颜色渲染）
# 注意 "⚡\ufe0e"：U+FE0E 是「文字表现选择符」，强制把闪电渲染成单色字形，
# 这样它才会跟随 CSS 的 color（白色）；不加时系统会用彩色 emoji 图样。
PRESET_ICONS = [
    {"key": "⚡", "label": "闪电"},
    {"key": "🔋", "label": "电池"},
    {"key": "🚗", "label": "汽车"},
    {"key": "🔌", "label": "插头"},
    {"key": "⛽", "label": "油枪"},
    {"key": "📊", "label": "图表"},
    {"key": "🌱", "label": "绿色"},
]

# ---------------------------------------------------------------------------
# 品牌 LOGO 预设图片（用户 2026-12-14）
# ---------------------------------------------------------------------------
#
# ⚠⚠ 用户原话：
#   「把 BYD车辆能耗与费用面板2.0\ICO 下面的这些图标添加为
#     后台 系统设置 页面品牌设置 预设图标
#     海洋.png / 腾势.png / 方程豹.png / BYD.png / 王朝.png / 仰望.png」
#
# 为什么用**后端静态目录**而不是前端打包进 bundle：
#   · 这些是 256×256 的位图，打进 JS/CSS 会让 bundle 体积无谓增大
#   · 后端目录可以直接被 `/api/admin/brand/preset-icon/{key}` 按需返回，
#     浏览器只有在真的显示时才下载
#   · 未来加/换图标只需丢文件进目录，不用重新构建前端
#
# ⚠ 用的是 128px 压缩版（源图 256px，页面只显示 40px，2x 屏 80px 足够）：
#   6 张源图各 256 KB，合计 1.5 MB；压到 128px 后合计 **66 KB**。
#   只放压缩版，原图留在工作区 `ICO/` 里作为素材备份。
PRESET_IMAGE_DIR = config.APP_ROOT / "brand_presets"

#: key → (展示名, 文件名)。
#:
#: key 用拼音/英文小写，因为它会被写进数据库 `brand.icon_value`
#: （`preset:byd` 这种形式），必须稳定、可读、不含空格与中文标点。
PRESET_IMAGES = [
    {"key": "byd", "label": "BYD", "file": "byd.png"},
    {"key": "dynasty", "label": "王朝", "file": "dynasty.png"},
    {"key": "ocean", "label": "海洋", "file": "ocean.png"},
    {"key": "denza", "label": "腾势", "file": "denza.png"},
    {"key": "fangchengbao", "label": "方程豹", "file": "fangchengbao.png"},
    {"key": "yangwang", "label": "仰望", "file": "yangwang.png"},
]

#: `icon_value` 里表示「预设图片」的前缀。
#:
#: 为什么加前缀而不是直接存 `byd.png`：
#:   · 裸文件名会与**上传**的图片混淆（上传也是存文件名）
#:   · 前缀让 `read_settings` / `icon_file` 一眼分清来源，
#:     避免预设图被当成上传图去 `logo/` 里找（找不到 → 破图）
PRESET_IMAGE_PREFIX = "preset:"

#: key 的合法字符集（写进 URL 与数据库，必须收紧）
_PRESET_KEY_RE = re.compile(r"^[a-z0-9_-]{1,24}$")

#: 上传图标的子目录（用户 2026-12-14）。
#:
#: ⚠⚠ 用户原话：
#:   「上传的图标 .../data/uploads/brand-icon-xxx.png，在 NAS 里还有，
#:     但我切换其他图标再切换回来就看不到了，会造成残留。
#:     修改在 /data/uploads 下面创建一个 LOGO 文件夹，上传的图标全在这里，
#:     下次选择图标方式 上传图片 的时候自动显示 LOGO 文件夹已经有的图标。」
#:
#: 为什么要子目录：
#:   · uploads/ 根下还有别的业务文件，图标混在里面难以列举
#:   · 单独一个文件夹，列举/清理都干净
# ⚠ 2026-12-14（用户）：「文件夹 LOGO 改成小写」
#   群晖 NAS 的文件系统虽然大小写不敏感，但小写更符合习惯（与 uploads、backups、logs 一致）。
LOGO_SUBDIR = "logo"


def _logo_dir() -> Path:
    """图标存放目录：`{UPLOAD_DIR}/LOGO`。不自动创建，调用方负责。"""
    return config.UPLOAD_DIR / LOGO_SUBDIR


# ---------------------------------------------------------------------------
# 预设图片（2026-12-14）：key ↔ 文件
# ---------------------------------------------------------------------------


def preset_image_by_key(key: str) -> tuple[Path, str] | None:
    """按 key 取预设图片文件（`preset:byd` → `brand_presets/byd.png`）。

    Returns:
        `(path, mime)`；key 非法或文件不存在时返回 None。
    """
    if not key or not _PRESET_KEY_RE.match(key):
        return None
    for item in PRESET_IMAGES:
        if item["key"] == key:
            path = PRESET_IMAGE_DIR / item["file"]
            if path.is_file():
                return path, "image/png"
            return None
    return None


def parse_preset_image(value: str | None) -> str | None:
    """`preset:byd` → `byd`；不是预设图前缀时返回 None。"""
    if not value or not value.startswith(PRESET_IMAGE_PREFIX):
        return None
    key = value[len(PRESET_IMAGE_PREFIX) :]
    return key if _PRESET_KEY_RE.match(key) else None


def preset_icon_url(value: str | None) -> str | None:
    """预设图标的访问 URL（带版本号，换图后不会被浏览器缓存）。

    ⚠ 与上传图标同一个思路：URL 里带上**文件修改时间**，
      换掉 `byd.png` 后前端无需清缓存就能看到新图。
    """
    key = parse_preset_image(value)
    if key is None:
        return None
    found = preset_image_by_key(key)
    if found is None:
        return None
    path, _ = found
    try:
        version = int(path.stat().st_mtime)
    except OSError:
        version = 0
    return f"/api/admin/brand/preset-icon/{key}?v={version}"


ALLOWED_IMAGE_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
}


class BrandError(RuntimeError):
    """品牌设置相关的可预期错误。"""


def _get(session: Session, key: str) -> str | None:
    return settings_store.get(session, key)


def _set(session: Session, key: str, value: str | None) -> None:
    settings_store.set(session, key, value)


def read_settings(session: Session) -> dict:
    """读取当前品牌设置。"""
    title = _get(session, KEY_TITLE) or DEFAULT_TITLE
    if title in _OLD_DEFAULT_TITLES:
        title = DEFAULT_TITLE
    kind = _get(session, KEY_ICON_KIND) or DEFAULT_ICON_KIND
    value = _get(session, KEY_ICON_VALUE) or DEFAULT_ICON_VALUE

    # ⚠⚠ 2026-12-14（用户）：「点保存设置后 favicon 直接变了，
    #   侧边栏没变（F5 后才变）。」
    #
    #   根因：icon_url **不包含文件名**，只带 `?v=修改时间`。
    #   切换到另一张图时，若两个文件正好同一秒生成（测试数据就是），
    #   URL 字符串一模一样 → 浏览器从缓存取旧图 → 侧边栏不变。
    #
    #   修法：把**文件名也写进 URL**，并且只传名字不传路径。
    #   这样换图就是不同的 URL，浏览器必须重新取。
    icon_url = None
    # ⚠⚠ 2026-12-14：预设图片（`preset:byd`）**优先**判断。
    #
    #   顺序不能反：如果先走 upload 分支，`icon_kind` 恰好是 "upload" 时
    #   会把 `preset:byd` 当成上传文件名，生成
    #       /api/admin/brand/icon?name=preset%3Abyd&v=0
    #   —— 一个永远 404 的 URL（`:` 不是合法文件名），
    #   界面上就是破图。（这个 bug 是被
    #   test_brand_switching_to_upload_from_preset_image_keeps_choice 抓出来的。）
    if icon_url is None:
        icon_url = preset_icon_url(value)

    if icon_url is None and kind == "upload" and value:
        icon_url = f"/api/admin/brand/icon?name={quote(value)}&v={_file_version(value)}"

    return {
        "title": title,
        "icon_kind": kind,
        "icon_value": value,
        "icon_url": icon_url,
        "presets": PRESET_ICONS,
        # ⚠ 2026-12-14（用户）：品牌 LOGO 预设图（BYD / 王朝 / 海洋 / 腾势 / 方程豹 / 仰望）
        #   每项带 `url`，前端直接 `<img>` 渲染缩略图。
        "preset_images": [
            {
                "key": item["key"],
                "label": item["label"],
                # 保存到数据库时用的值（`preset:byd`）
                "value": f"{PRESET_IMAGE_PREFIX}{item['key']}",
                "url": preset_icon_url(f"{PRESET_IMAGE_PREFIX}{item['key']}"),
            }
            for item in PRESET_IMAGES
        ],
        # ⚠ 2026-12-14（用户）：列出 LOGO/ 里已有的图标，
        #   供「上传图片」模式下直接选用，不必重复上传。
        "uploaded_icons": list_uploaded_icons(),
        "default_title": DEFAULT_TITLE,
    }


def list_uploaded_icons() -> list[dict]:
    """列出 logo/ 里**已压缩**的图标（按修改时间倒序，最新的在前）。

    ⚠⚠ 2026-12-14（用户）：「已有图标 不要显示原图了啊。
      也不要写数据库记录文件名什么的复杂操作。
      只显示后面带 _m 的图片。且删除时候原图和 _m 一起删除。」

    原图（`BYD.png`）与压缩版（`BYD_m.png`）在列表里长得一模一样，
    用户分不清。只列压缩版就够了 —— 实际也只用它。

    Returns:
        `[{"name": 真实文件名, "label": 展示名, "url": ..., "mtime": ...}]`
        目录不存在或没文件时返回空列表。
    """
    logo_dir = _logo_dir()
    if not logo_dir.is_dir():
        return []

    suffixes = set(ALLOWED_IMAGE_TYPES.values())
    items: list[dict] = []
    try:
        for f in logo_dir.iterdir():
            if not f.is_file() or f.suffix.lower() not in suffixes:
                continue
            # 只列压缩版（后缀以 _m 结尾）
            if not f.stem.endswith(COMPRESSED_SUFFIX):
                continue
            try:
                mtime = int(f.stat().st_mtime)
            except OSError:
                mtime = 0
            # 展示名去掉 _m 后缀：`BYD_m.png` → `BYD`
            display = f.stem[: -len(COMPRESSED_SUFFIX)] or f.stem
            items.append(
                {
                    # ⚠ name 是真实文件名（带 _m），保存时用它定位
                    "name": f.name,
                    "label": display,
                    "url": f"/api/admin/brand/icon?name={quote(f.name)}&v={mtime}",
                    "mtime": mtime,
                }
            )
    except OSError:
        return []

    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items
def _file_version(name: str) -> str:
    """用文件修改时间做版本号，避免浏览器缓存旧图标。"""
    # ⚠ 2026-12-14：图标已移到 LOGO 子目录
    for base in (_logo_dir(), config.UPLOAD_DIR):
        path = base / name
        try:
            return str(int(path.stat().st_mtime))
        except OSError:
            continue
    return "0"


def update_settings(
    session: Session,
    *,
    title: str | None = None,
    icon_kind: str | None = None,
    icon_value: str | None = None,
) -> dict:
    """更新标题与图标（预设或关闭）。"""
    if title is not None:
        cleaned = title.strip()
        if not cleaned:
            raise BrandError("标题不能为空")
        if len(cleaned) > TITLE_MAX_LEN:
            raise BrandError(f"标题最长 {TITLE_MAX_LEN} 个字符")
        _set(session, KEY_TITLE, cleaned)

    # ⚠⚠ 2026-12-14（用户）：「切换已有图标功能失效。
    #   选中一个 点保存设置 不生效」
    #
    #   根因：原来“先处理 icon_kind，再处理 icon_value”，
    #   而处理 icon_kind == "upload" 时会检查**库里当前的** icon_value：
    #
    #       current = _get(session, KEY_ICON_VALUE)   # 还是旧值 ⚡
    #       if not current.endswith((".png", ...)):
    #           _set(KEY_ICON_VALUE, DEFAULT_ICON_VALUE)   # → ⚡
    #           _set(KEY_ICON_KIND, "preset")              # → 强制回退
    #
    #   于是传进来的 icon_value="BYD_m.png" 被覆盖，永远存不进去。
    #
    #   修法：**先处理 icon_value**（用户选的文件名），**后处理 icon_kind**。
    if icon_value is not None:
        cleaned = icon_value.strip()
        if not cleaned:
            raise BrandError("图标不能为空")

        # ⚠⚠ 2026-12-14（用户）：新增「预设图片」（BYD / 王朝 / 海洋 / 腾势 / 方程豹 / 仰望）。
        #
        #   值形如 `preset:byd`，**必须先判断**，否则会掉进下面的
        #   「上传文件名」分支，去 logo/ 目录找一个叫 `preset:byd` 的文件 → 报错。
        preset_key = parse_preset_image(cleaned)
        if preset_key is not None:
            if preset_image_by_key(preset_key) is None:
                raise BrandError(f"预设图标不存在：{preset_key}")
            _set(session, KEY_ICON_VALUE, cleaned)
        else:
            # 判断是“预设字符”还是“上传文件名”
            is_file = cleaned.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".svg"))

            if is_file:
                # 上传文件名：文件必须真的存在
                logo_dir = _logo_dir()
                if not (logo_dir / cleaned).is_file() and not (config.UPLOAD_DIR / cleaned).is_file():
                    raise BrandError(f"图标文件不存在：{cleaned}")
                _set(session, KEY_ICON_VALUE, cleaned)
            else:
                # 预设字符：限长 4
                if len(cleaned) > 4:
                    raise BrandError("预设图标最多 4 个字符，图片请用上传")
                _set(session, KEY_ICON_VALUE, cleaned)

    if icon_kind is not None:
        if icon_kind not in {"preset", "upload", "none"}:
            raise BrandError("图标类型只能是 preset / upload / none")
        _set(session, KEY_ICON_KIND, icon_kind)
        if icon_kind == "upload":
            # 切到上传模式：当前值必须是有效图片文件
            #
            # ⚠ 2026-12-14：预设图片（`preset:byd`）也是图片，但**不属于上传**。
            #   它不该满足这里的条件 —— 否则用户在「预设图标」里选好 BYD，
            #   再点一下「上传图片」会被莫名其妙回退成闪电。
            current = _get(session, KEY_ICON_VALUE) or ""
            is_preset_image = parse_preset_image(current) is not None
            if not is_preset_image and not current.lower().endswith(
                (".png", ".jpg", ".jpeg", ".webp", ".svg")
            ):
                _set(session, KEY_ICON_VALUE, DEFAULT_ICON_VALUE)
                _set(session, KEY_ICON_KIND, "preset")

    session.flush()
    return read_settings(session)


#: 压缩版后缀标记（用户 2026-12-14）。
#:
#: 用户原话：「保留上传的原始名称，同时服务端自动压缩生成一个，
#:   2 张图都保留。比如 上传 方程豹.png 生成 方程豹_m.png」
COMPRESSED_SUFFIX = "_m"

#: 压缩后的最大边长（px）。
#:
#: 页面上图标实际显示 32~40px，取 128px 是为了：
#:   · 高分屏（2x）下 64px 就够，128px 留一倍余量
#:   · 再大就没意义了 —— 显示区域只有 32px，多出来的像素全被丢弃
MAX_ICON_SIZE = 128


def _compress_icon(src_path: Path, dest_path: Path) -> bool:
    """把 src_path 压缩成 dest_path（缩小尺寸 + 优化编码）。

    ⚠ 只处理位图（PNG/JPEG/WebP）；SVG 是矢量，本身就小，不需要压。

    Returns:
        True = 压缩成功；False = 不支持或失败（调用方退回用原图）。
    """
    if src_path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        return False

    try:
        from PIL import Image
    except ImportError:
        return False

    try:
        with Image.open(src_path) as img:
            # 保留透明通道
            if img.mode not in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")

            # 只缩小，不放大（小图不要拉模糊）
            if max(img.width, img.height) > MAX_ICON_SIZE:
                img.thumbnail((MAX_ICON_SIZE, MAX_ICON_SIZE), Image.LANCZOS)

            save_kwargs = {}
            suffix = dest_path.suffix.lower()
            if suffix == ".png":
                save_kwargs = {"optimize": True}
            elif suffix in (".jpg", ".jpeg"):
                # JPEG 不支持透明，转 RGB 白底
                if img.mode == "RGBA":
                    bg = Image.new("RGB", img.size, (255, 255, 255))
                    bg.paste(img, mask=img.split()[-1])
                    img = bg
                save_kwargs = {"optimize": True, "quality": 90}
            elif suffix == ".webp":
                save_kwargs = {"quality": 90, "method": 6}

            img.save(dest_path, **save_kwargs)
        return True
    except Exception:  # noqa: BLE001 - 压缩失败不应阻断上传
        dest_path.unlink(missing_ok=True)
        return False


def _safe_filename(raw: str | None, suffix: str) -> str:
    """把用户上传的原始文件名洗成安全的文件名。

    保留中文 / 字母 / 数字 / 常见标点，去掉路径与危险字符。
    洗完为空或重名时退回随机名。
    """
    stem = Path(raw or "").stem.strip()
    if not stem:
        return f"brand-icon-{secrets.token_hex(6)}{suffix}"

    # 只允许安全字符：中文、字母、数字、- _ . 空格
    stem = re.sub(r"[^\w\-\u4e00-\u9fff ]+", "_", stem)
    stem = stem.strip(" ._")
    if not stem:
        return f"brand-icon-{secrets.token_hex(6)}{suffix}"
    # 限长，避免超长文件名
    stem = stem[:48]
    return f"{stem}{suffix}"


def save_icon_upload(
    session: Session,
    data: bytes,
    content_type: str | None,
    original_name: str | None = None,
    mtime: float | None = None,
) -> dict:
    """保存上传的图标文件并切换到 upload 模式。

    ⚠⚠ 2026-12-14（用户）：「保留上传的原始名称，同时服务端自动压缩生成一个，
      2 张图都保留。比如 上传 方程豹.png 生成 方程豹_m.png」

    所以现在每次上传会得到**两个文件**：
        方程豹.png      ← 原图（用户上传的一模一样）
        方程豹_m.png    ← 压缩版（≤128px + 优化，实际使用的就是它）

    为什么保留两份：
      · 原图保留下来，以后想换更大的显示尺寸还有料
      · 实际用压缩版，带来看得出区别的加速
    """
    if not data:
        raise BrandError("上传内容为空")
    if len(data) > config.brand_icon_max_bytes():
        raise BrandError(f"图标不能超过 {config.brand_icon_max_bytes() // 1024} KB")

    suffix = ALLOWED_IMAGE_TYPES.get((content_type or "").split(";")[0].strip().lower())
    if suffix is None:
        raise BrandError("图标只支持 PNG / JPEG / WebP / SVG")

    # SVG 里不允许脚本，避免上传可执行内容
    if suffix == ".svg":
        lowered = data.lower()
        if b"<script" in lowered or b"javascript:" in lowered or b"onload=" in lowered:
            raise BrandError("SVG 中不允许脚本")

    config.ensure_dirs()
    logo_dir = _logo_dir()
    logo_dir.mkdir(parents=True, exist_ok=True)

    # ① 保存原图（用用户上传的原始名称）
    raw_name = _safe_filename(original_name, suffix)
    src_path = logo_dir / raw_name
    # 重名冲突（同名上传两次）→ 加后缀
    if src_path.exists():
        stem, ext = Path(raw_name).stem, Path(raw_name).suffix
        src_path = logo_dir / f"{stem}-{secrets.token_hex(3)}{ext}"
    src_path.write_bytes(data)

    # ⚠⚠ 2026-12-14（用户）：「上传后不要动图片修改时间
    #   （根本没有修改图片，只是从其他位置移动到NAS）」
    #
    #   这里只还原**原图**（用户传上来的那一份就是他的文件，只是换了个位置）。
    #   ⚠ 压缩版 `_m` 是**服务端新生成的派生文件**，时间保持写入时刻 ——
    #     它本来就是新造出来的，不是「移动」。而且 brand 的缓存版本号
    #     （`_file_version` 用 mtime）与「已有图标」的排序都依赖它，
    #     故意不动。
    apply_mtime(src_path, mtime)

    # ② 生成压缩版（`_m` 后缀）
    compressed_name = f"{src_path.stem}{COMPRESSED_SUFFIX}{src_path.suffix}"
    dest_path = logo_dir / compressed_name
    compressed_ok = _compress_icon(src_path, dest_path)

    # 压缩失败（SVG 或图片损坏）→ 直接用原图
    name = compressed_name if compressed_ok else src_path.name

    # ⚠⚠ 2026-12-14（用户）：**不再删除旧图标**。
    #
    #   原来每次上传都 `unlink()` 掉上一张，导致：
    #     · 切换到其他图标后再想用回上一张 → 文件已被删，找不回来
    #     · 用户说「在 NAS 里还有」—— 那是因为切换到 preset 时不走这条分支，
    #       但下次再上传新图时就会把它删掉
    #
    #   现在改成：所有上传过的图标都保留在 LOGO/ 里，
    #   前端列出来供用户直接选（见 list_uploaded_icons）。

    _set(session, KEY_ICON_KIND, "upload")
    _set(session, KEY_ICON_VALUE, name)
    session.flush()
    return read_settings(session)


def reset_settings(session: Session) -> dict:
    """恢复默认标题与图标。"""
    _set(session, KEY_TITLE, DEFAULT_TITLE)
    _set(session, KEY_ICON_KIND, DEFAULT_ICON_KIND)
    _set(session, KEY_ICON_VALUE, DEFAULT_ICON_VALUE)
    session.flush()
    return read_settings(session)


def icon_file(session: Session) -> tuple[Path, str] | None:
    """读取当前启用图标的文件与 MIME 类型（含预设图片与上传图片）。

    ⚠ 2026-12-14：新增预设图片（`preset:byd`）分支。
      favicon 与侧边栏都走这里，所以预设图片必须能在这里解析出来，
      否则选了 BYD 之后 favicon 还是那个内联闪电。
    """
    kind = _get(session, KEY_ICON_KIND)
    value = _get(session, KEY_ICON_VALUE)
    if not value:
        return None

    # ① 预设图片（优先判断：`preset:xxx` 不是文件路径）
    preset_key = parse_preset_image(value)
    if preset_key is not None:
        return preset_image_by_key(preset_key)

    # ② 上传图片：只有 upload 模式才认
    if kind != "upload":
        return None
    # 只允许纯文件名，阻止路径穿越
    if "/" in value or "\\" in value or not re.fullmatch(r"[\w.\-]+", value):
        return None
    # ⚠ 2026-12-14：优先 LOGO 子目录，兼容旧位置（升级前上传的）
    path = None
    for base in (_logo_dir(), config.UPLOAD_DIR):
        candidate = base / value
        if candidate.exists():
            path = candidate
            break
    if path is None:
        return None
    mime = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
    }.get(path.suffix.lower(), "application/octet-stream")
    return path, mime


def delete_uploaded_icon(session: Session, name: str) -> dict:
    """删除 LOGO/ 里的一个图标文件。

    ⚠⚠ 2026-12-14（用户）：
      「「已有图标」列表直接点选 也没有考虑到删除图标的问题？」

      ✅ 用户说得对。上一版只做了「选」没做「删」，
        列表会越积越多，最后满屏幕都是不用的图标。

    行为：
      · 删文件。
      · 如果删的是**当前启用的那一张** → 自动回退到「闪电」预设，
        避免界面挂着一个已不存在的图片（会显示破图）。

    ⚠ 安全：只允许纯文件名，拒绝路径穿越。
    """
    if not name or "/" in name or "\\" in name or not re.fullmatch(r"[\w.\-]+", name):
        raise BrandError("文件名不合法")

    logo_dir = _logo_dir()
    target = logo_dir / name
    if not target.is_file():
        raise BrandError("图标不存在")

    was_active = (_get(session, KEY_ICON_VALUE) or "") == name

    # ⚠⚠ 2026-12-14（用户）：「删除时候原图和 _m 一起删除。」
    #
    #   上传时会产生两个文件：`BYD.png` + `BYD_m.png`。
    #   删一个就应该两个都删，否则另一个成为孤儿文件。
    #
    #   无论传入的是带 _m 还是不带 _m 的名字，都能找到配对的那个。
    to_delete: list[Path] = [target]
    stem = target.stem
    suffix = target.suffix
    if stem.endswith(COMPRESSED_SUFFIX):
        # 传入 BYD_m.png → 顺带删 BYD.png
        orig_stem = stem[: -len(COMPRESSED_SUFFIX)]
        sibling = logo_dir / f"{orig_stem}{suffix}"
        if sibling.is_file():
            to_delete.append(sibling)
    else:
        # 传入 BYD.png → 顺带删 BYD_m.png
        sibling = logo_dir / f"{stem}{COMPRESSED_SUFFIX}{suffix}"
        if sibling.is_file():
            to_delete.append(sibling)

    removed: list[str] = []
    for path in to_delete:
        try:
            path.unlink()
            removed.append(path.name)
        except OSError as exc:
            raise BrandError(f"删除失败（{path.name}）：{exc}") from exc

    # 删的是当前图标 → 回退到预设闪电
    if was_active:
        _set(session, KEY_ICON_KIND, "preset")
        _set(session, KEY_ICON_VALUE, DEFAULT_ICON_VALUE)

    session.flush()
    result = read_settings(session)
    result["deleted"] = removed
    result["was_active"] = was_active
    return result


def icon_file_by_name(name: str) -> tuple[Path, str] | None:
    """按文件名取 LOGO/ 里的图标（用于列表预览）。

    ⚠ 2026-12-14（用户）：「下次选择图标方式 上传图片 的时候
      自动显示 LOGO 文件夹已经有的图标。」

    ⚠ 安全：只允许纯文件名，拒绝 `../` 这类路径穿越。
    """
    if not name:
        return None
    if "/" in name or "\\" in name or not re.fullmatch(r"[\w.\-]+", name):
        return None

    path = None
    for base in (_logo_dir(), config.UPLOAD_DIR):
        candidate = base / name
        if candidate.exists():
            path = candidate
            break
    if path is None:
        return None

    mime = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
    }.get(path.suffix.lower(), "application/octet-stream")
    return path, mime


def icon_data_url(session: Session) -> str | None:
    """把上传图标转成 data URL（用于写进 favicon）。"""
    found = icon_file(session)
    if found is None:
        return None
    path, mime = found
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")
