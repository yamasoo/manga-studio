"""最小的分層 PSD 寫出器（純 Pillow＋標準函式庫）：RGB、8 位元、點陣圖層，Photoshop／Krita／GIMP 都能開。

每個圖層是一張 RGBA 圖（只存它實際佔的範圍），通道資料用 PackBits（RLE）壓縮；
另外存一張合成好的整頁圖，看圖軟體與縮圖會用到它。文字圖層是點陣圖，不是可編輯的文字。
"""
import re
import struct

_RUN = re.compile(rb"(.)\1{2,}", re.S)


def _packbits_row(row):
    """PackBits 壓縮一列。連續 3 個以上相同位元組用「重複」區塊，其他用「原樣」區塊（每塊最多 128）。"""
    out = bytearray()

    def literal(chunk):
        for i in range(0, len(chunk), 128):
            part = chunk[i:i + 128]
            out.append(len(part) - 1)
            out.extend(part)

    pos = 0
    for m in _RUN.finditer(row):
        if m.start() > pos:
            literal(row[pos:m.start()])
        n = m.end() - m.start()
        b = row[m.start()]
        while n > 0:
            k = min(n, 128)
            if k < 2:            # 剩下 1 個就當原樣
                out.append(0)
                out.append(b)
            else:
                out.append(257 - k)
                out.append(b)
            n -= k
        pos = m.end()
    if pos < len(row):
        literal(row[pos:])
    return bytes(out)


def _rle_channel(data, width, height):
    """回傳 (逐列長度表, 壓縮資料)。"""
    counts, chunks = [], []
    for y in range(height):
        packed = _packbits_row(data[y * width:(y + 1) * width])
        counts.append(len(packed))
        chunks.append(packed)
    return struct.pack(">%dH" % height, *counts), b"".join(chunks)


def _pascal_name(name):
    raw = name.encode("ascii", "replace")[:255]
    data = bytes([len(raw)]) + raw
    return data + b"\0" * ((4 - len(data) % 4) % 4)


def _unicode_name_block(name):
    text = name.encode("utf-16-be")
    body = struct.pack(">I", len(name)) + text
    body += b"\0" * ((4 - len(body) % 4) % 4)
    return b"8BIMluni" + struct.pack(">I", len(body)) + body


def write_psd(fh, composite, layers):
    """composite：整頁 RGB 圖（PIL）。layers：由下到上的
    [{"name", "image": RGBA PIL 圖, "left", "top", "visible"}]。寫進二進位檔案物件 fh。"""
    width, height = composite.size
    # 檔頭
    fh.write(b"8BPS" + struct.pack(">H6xHIIHH", 1, 3, height, width, 8, 3))
    fh.write(struct.pack(">I", 0))          # 色彩模式資料
    fh.write(struct.pack(">I", 0))          # 影像資源

    records, channel_data = [], []
    for layer in layers:
        img = layer["image"].convert("RGBA")
        lw, lh = img.size
        left, top = int(layer.get("left", 0)), int(layer.get("top", 0))
        r, g, b, a = img.split()
        chans = []
        for cid, band in ((-1, a), (0, r), (1, g), (2, b)):
            counts, packed = _rle_channel(band.tobytes(), lw, lh)
            blob = struct.pack(">H", 1) + counts + packed
            chans.append((cid, blob))
        name = str(layer.get("name") or "圖層")
        flags = 0 if layer.get("visible", True) else 2
        extra = struct.pack(">II", 0, 0) + _pascal_name(name) + _unicode_name_block(name)
        rec = struct.pack(">iiiiH", top, left, top + lh, left + lw, len(chans))
        rec += b"".join(struct.pack(">hI", cid, len(blob)) for cid, blob in chans)
        rec += b"8BIMnorm" + struct.pack(">BBBB", 255, 0, flags, 0)
        rec += struct.pack(">I", len(extra)) + extra
        records.append(rec)
        channel_data.append(b"".join(blob for _cid, blob in chans))

    layer_info = struct.pack(">h", len(layers)) + b"".join(records) + b"".join(channel_data)
    if len(layer_info) % 2:
        layer_info += b"\0"
    section = struct.pack(">I", len(layer_info)) + layer_info + struct.pack(">I", 0)   # 最後是全域遮罩（空）
    fh.write(struct.pack(">I", len(section)))
    fh.write(section)

    # 合成圖（RLE，依 R、G、B 通道順序，先寫全部列長度表）
    comp = composite.convert("RGB")
    tables, datas = [], []
    for band in comp.split():
        counts, packed = _rle_channel(band.tobytes(), width, height)
        tables.append(counts)
        datas.append(packed)
    fh.write(struct.pack(">H", 1))
    fh.write(b"".join(tables))
    fh.write(b"".join(datas))
