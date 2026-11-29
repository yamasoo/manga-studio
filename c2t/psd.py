"""最小的分層 PSD 寫出器（只依賴 Pillow 與 NumPy，不需額外套件）。

產出 8-bit RGB 的 PSD：每個圖層有自己的位置、透明度與 Unicode 名稱，圖層與合成圖都用
PackBits（RLE）壓縮，Photoshop、Krita、GIMP、Clip Studio 都能開。
"""
import struct
from io import BytesIO

from PIL import Image


def _packbits_row(row):
    """PackBits 壓縮一列（bytes-like）。連續 3 個以上相同值才用重複段，其餘放進字面段。"""
    n = len(row)
    out = bytearray()
    i = 0
    lit_start = 0
    while i < n:
        j = i + 1
        v = row[i]
        while j < n and row[j] == v and j - i < 128:
            j += 1
        run = j - i
        if run >= 3:
            while lit_start < i:  # 先把前面累積的字面段寫出
                k = min(128, i - lit_start)
                out.append(k - 1)
                out += row[lit_start:lit_start + k]
                lit_start += k
            out.append(257 - run)  # 等同 -(run-1) 的位元組
            out.append(v)
            i = j
            lit_start = i
        else:
            i = j
    while lit_start < n:
        k = min(128, n - lit_start)
        out.append(k - 1)
        out += row[lit_start:lit_start + k]
        lit_start += k
    return bytes(out)


def _rle_channel(arr2d):
    """回傳 (每列長度表 bytes, 壓縮資料 bytes)。全同值的列直接用快速路徑。"""
    counts = []
    chunks = []
    width = arr2d.shape[1]
    for row in arr2d:
        if width and (row == row[0]).all():
            enc = bytearray()
            left = width
            v = int(row[0])
            while left > 0:
                k = min(128, left)
                if k >= 2:
                    enc += bytes((257 - k, v))
                else:
                    enc += bytes((0, v))
                left -= k
            enc = bytes(enc)
        else:
            enc = _packbits_row(row.tobytes())
        counts.append(len(enc))
        chunks.append(enc)
    return struct.pack(">%dH" % len(counts), *counts), b"".join(chunks)


def _pascal_name(name):
    raw = name.encode("ascii", "replace")[:255]
    data = bytes((len(raw),)) + raw
    pad = (-len(data)) % 4
    return data + b"\0" * pad


def _unicode_block(name):
    text = name[:255]
    body = struct.pack(">I", len(text)) + text.encode("utf-16-be")
    if len(body) % 4:
        body += b"\0" * ((-len(body)) % 4)
    return b"8BIM" + b"luni" + struct.pack(">I", len(body)) + body


def layer_from_diff(base_rgb, rendered_rgb, np):
    """把「渲染後」與「底圖」不同的像素抽成 RGBA 圖層（相同處全透明）。回傳 (RGBA ndarray, bbox) 或 None。"""
    a = np.asarray(base_rgb, dtype=np.uint8)
    b = np.asarray(rendered_rgb, dtype=np.uint8)
    diff = (a != b).any(axis=2)
    if not diff.any():
        return None
    ys, xs = np.nonzero(diff)
    top, bottom, left, right = int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
    crop = b[top:bottom, left:right]
    alpha = (diff[top:bottom, left:right] * 255).astype(np.uint8)
    rgba = np.dstack([crop, alpha])
    return rgba, (top, left, bottom, right)


def write_psd(size, layers, composite):
    """寫出 PSD bytes。

    size: (寬, 高)
    layers: 由下而上的 [{"name": str, "rgba": HxWx4 uint8 ndarray, "top": int, "left": int, "visible": bool}]
    composite: 合成後的 PIL Image（RGB），給不讀圖層的看圖程式用
    """
    import numpy as np

    width, height = size
    out = BytesIO()
    out.write(b"8BPS" + struct.pack(">H", 1) + b"\0" * 6)
    out.write(struct.pack(">HIIHH", 3, height, width, 8, 3))  # 3 通道、8 bit、RGB
    out.write(struct.pack(">I", 0))  # color mode data
    out.write(struct.pack(">I", 0))  # image resources

    records = BytesIO()
    channel_data = BytesIO()
    for layer in layers:
        rgba = np.ascontiguousarray(layer["rgba"], dtype=np.uint8)
        h, w = rgba.shape[:2]
        top, left = int(layer.get("top", 0)), int(layer.get("left", 0))
        chans = []
        for cid, idx in ((-1, 3), (0, 0), (1, 1), (2, 2)):
            counts, data = _rle_channel(rgba[:, :, idx])
            blob = struct.pack(">H", 1) + counts + data
            chans.append((cid, blob))
        records.write(struct.pack(">iiii", top, left, top + h, left + w))
        records.write(struct.pack(">H", len(chans)))
        for cid, blob in chans:
            records.write(struct.pack(">hI", cid, len(blob)))
        flags = 0 if layer.get("visible", True) else 2
        records.write(b"8BIM" + b"norm" + struct.pack(">BBBB", 255, 0, flags, 0))
        name = str(layer.get("name") or "圖層")
        extra = struct.pack(">I", 0) + struct.pack(">I", 0) + _pascal_name(name) + _unicode_block(name)
        records.write(struct.pack(">I", len(extra)) + extra)
        for _cid, blob in chans:
            channel_data.write(blob)

    layer_info = struct.pack(">h", len(layers)) + records.getvalue() + channel_data.getvalue()
    if len(layer_info) % 4:
        layer_info += b"\0" * ((-len(layer_info)) % 4)
    lmi = struct.pack(">I", len(layer_info)) + layer_info + struct.pack(">I", 0)
    out.write(struct.pack(">I", len(lmi)) + lmi)

    comp = np.asarray(composite.convert("RGB"), dtype=np.uint8)
    all_counts, all_data = [], []
    for c in range(3):
        counts, data = _rle_channel(comp[:, :, c])
        all_counts.append(counts)
        all_data.append(data)
    out.write(struct.pack(">H", 1) + b"".join(all_counts) + b"".join(all_data))
    return out.getvalue()


def image_to_layer(img, name, *, visible=True):
    import numpy as np

    rgba = np.asarray(img.convert("RGBA"), dtype=np.uint8)
    return {"name": name, "rgba": rgba, "top": 0, "left": 0, "visible": visible}


def open_rgb(path):
    with Image.open(path) as im:
        im.load()
        return im.convert("RGB")
