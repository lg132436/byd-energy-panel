"""图片元信息小工具（读宽高）。

为什么单独成一个模块
====================
这个函数原来住在 `services/layout_rules.py`（识别规则体系）里，
但 2026-11-30 用户要求清理 1.0，那个模块被删了。
`routers/ocr.py` 的上传接口还要用它做「超大像素拒绝」，所以搬出来。

它和识别规则**没有任何关系** —— 只是「读图片尺寸」而已，
当初放在 layout_rules 里是历史的偶然。

为什么不依赖 Pillow
-------------------
原实现（保留至今）自己解析文件头：

  · PNG ：IHDR 固定在第 16~23 字节
  · JPEG：扫 SOFn 段（0xC0~0xCF，排除 C4/C8/CC）里的高宽

原因：镜像里不一定装 Pillow（容器内 `import PIL` 可能失败），
为「读个宽高」引入图像库不值得。失败返回 None，调用方跳过尺寸校验，
不让整个上传接口因为读不到尺寸而失败。
"""

from __future__ import annotations


def image_dimensions(path) -> tuple[int, int] | None:
    """读取图片宽高，**不依赖 Pillow**。

    Args:
        path: 图片文件路径（Path 或 str）。

    Returns:
        (width, height)；读不出来返回 None（调用方应跳过尺寸限制，
        不要因为读不到尺寸就拒绝上传）。
    """
    try:
        with open(path, "rb") as fh:
            head = fh.read(32)
            if len(head) < 24:
                return None

            # ---- PNG ----
            if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
                width = int.from_bytes(head[16:20], "big")
                height = int.from_bytes(head[20:24], "big")
                return (width, height) if width and height else None

            # ---- JPEG：逐段扫描 ----
            if head[:2] != b"\xff\xd8":
                return None
            fh.seek(2)
            while True:
                marker = fh.read(2)
                if len(marker) < 2 or marker[0] != 0xFF:
                    return None
                code = marker[1]
                # 无长度字段的独立标记
                if code in (0xD8, 0xD9) or 0xD0 <= code <= 0xD7 or code == 0x01:
                    continue
                length_bytes = fh.read(2)
                if len(length_bytes) < 2:
                    return None
                seg_len = int.from_bytes(length_bytes, "big")
                if seg_len < 2:
                    return None
                # SOF0~SOF15（排除 DHT=0xC4、JPG=0xC8、DAC=0xCC）
                if 0xC0 <= code <= 0xCF and code not in (0xC4, 0xC8, 0xCC):
                    payload = fh.read(5)
                    if len(payload) < 5:
                        return None
                    height = int.from_bytes(payload[1:3], "big")
                    width = int.from_bytes(payload[3:5], "big")
                    return (width, height) if width and height else None
                fh.seek(seg_len - 2, 1)
    except OSError:
        return None
    return None


__all__ = ["image_dimensions"]
