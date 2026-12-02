"""OpenAI 相容 LLM／VLM 客戶端（純標準函式庫＋Pillow）：支援本機 llama.cpp 與任何外部 OpenAI 標準 API。"""
import base64
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from io import BytesIO

from PIL import Image

from . import settings

RETRY_STATUS = (408, 409, 425, 429, 500, 502, 503, 504)


class VLMError(Exception):
    def __init__(self, message, status=None, retryable=False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


def find_provider(cfg, provider_id=None):
    provs = [p for p in (cfg.get("providers") or []) if isinstance(p, dict)]
    if not provs:
        raise VLMError("config.json 沒有設定任何 providers")
    wanted = provider_id or cfg.get("default_provider") or provs[0].get("id")
    for p in provs:
        if p.get("id") == wanted:
            return p
    raise VLMError("找不到 provider「%s」" % wanted)


def is_local_url(url):
    host = urllib.parse.urlparse(url).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local")


def _opener(url):
    if is_local_url(url):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def is_local_ocr(prov):
    return str(prov.get("type") or "").strip().lower() == "local_ocr"


def _encode_image_bytes(image_path, max_edge=1600, jpeg_quality=88):
    """將圖片依 max_edge 縮放並轉成 JPEG bytes。"""
    with Image.open(image_path) as img:
        img.load()
        if img.mode != "RGB":
            img = img.convert("RGB")
        w, h = img.size
        longest = max(w, h)
        if max_edge and longest > max_edge:
            scale = float(max_edge) / float(longest)
            img = img.resize((max(1, int(round(w * scale))), max(1, int(round(h * scale)))), Image.Resampling.LANCZOS)
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=int(jpeg_quality), optimize=True)
        return buf.getvalue(), "image/jpeg"


def _encode_image(image_path, max_edge=1600, jpeg_quality=88):
    """將圖片依 max_edge 縮放並轉成 JPEG base64，減少 token 與傳輸體積。"""
    raw, mime = _encode_image_bytes(image_path, max_edge=max_edge, jpeg_quality=jpeg_quality)
    return base64.b64encode(raw).decode("ascii"), mime


def _http_error(err):
    try:
        detail = err.read().decode("utf-8", "replace")[:600]
    except Exception:
        detail = str(err)
    return VLMError("HTTP %d：%s" % (err.code, detail), status=err.code, retryable=err.code in RETRY_STATUS)


def _parse_json(text):
    t = (text or "").strip()
    t = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", t).strip()
    try:
        return json.loads(t)
    except ValueError:
        pass
    for op, cl in (("{", "}"), ("[", "]")):
        a, b = t.find(op), t.rfind(cl)
        if a >= 0 and b > a:
            try:
                return json.loads(t[a : b + 1])
            except ValueError:
                continue
    raise VLMError("模型回傳的不是有效 JSON（開頭：%s）" % t[:80].replace("\n", " "))


def _call_openai_vl(prov, system_prompt, user_prompt, b64_img, mime, key, timeout=180):
    base = str(prov.get("base_url") or "").rstrip("/")
    url = base + "/chat/completions"
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({
        "role": "user",
        "content": [
            {"type": "text", "text": user_prompt},
            {"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (mime, b64_img)}},
        ],
    })
    body = {
        "model": prov.get("model") or "default",
        "messages": messages,
        "max_tokens": int(prov.get("max_output") or 4096),
        "temperature": float(prov.get("temperature", 0.2)),
    }
    if prov.get("json_mode", True):
        body["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=headers, method="POST")
    try:
        with _opener(url).open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raise _http_error(err)
    except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as err:
        raise VLMError("連不上 %s：%s" % (url, getattr(err, "reason", err)), retryable=True)
    choices = data.get("choices") or []
    text = ((choices[0].get("message") or {}).get("content") or "") if choices else ""
    if not text.strip():
        raise VLMError("VLM 沒有回傳內容")
    return text


def chat_text(prov, system_prompt, user_prompt, *, root=None, timeout=180, retries=2, should_stop=None, force_json=False):
    """純文字 OpenAI 相容 Chat Completions（用於本機 llama.cpp 與外部 OpenAI 標準 API 翻譯）。"""
    key = settings.resolve_api_key(prov, root=root)
    if prov.get("key_env") and not key and not is_local_url(prov.get("base_url") or ""):
        raise VLMError("缺少金鑰：請設定環境變數 %s 或於設定頁存入系統金鑰庫" % prov["key_env"])
    base = str(prov.get("base_url") or "http://127.0.0.1:8080/v1").rstrip("/")
    url = base + "/chat/completions"
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_prompt})
    body = {
        "model": prov.get("model") or "default",
        "messages": messages,
        "max_tokens": int(prov.get("max_output") or 4096),
        "temperature": float(prov.get("temperature", 0.2)),
    }
    if force_json and prov.get("json_mode", True):
        body["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key

    attempt = 0
    while True:
        if should_stop and should_stop():
            raise VLMError("已取消")
        req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=headers, method="POST")
        try:
            with _opener(url).open(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices") or []
            text = ((choices[0].get("message") or {}).get("content") or "") if choices else ""
            if not text.strip():
                raise VLMError("模型沒有回傳內容")
            return text.strip()
        except urllib.error.HTTPError as err:
            verr = _http_error(err)
            if not verr.retryable or attempt >= retries:
                raise verr
        except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as err:
            if attempt >= retries:
                raise VLMError("連不上 %s：%s" % (url, getattr(err, "reason", err)), retryable=True)
        attempt += 1
        time.sleep(min(10.0, 2.0 * attempt))


def chat_json(prov, system_prompt, user_prompt, *, root=None, timeout=180, retries=2, should_stop=None):
    raw = chat_text(prov, system_prompt, user_prompt, root=root, timeout=timeout, retries=retries, should_stop=should_stop, force_json=True)
    return _parse_json(raw)


def vision_json(prov, image_path, system_prompt, user_prompt, *, root=None, max_edge=1600, jpeg_quality=88,
                timeout=180, retries=2, should_stop=None):
    """送一張漫畫頁到 OpenAI 相容多模態 VLM 並解析回傳的 JSON。"""
    key = settings.resolve_api_key(prov, root=root)
    if prov.get("key_env") and not key and not is_local_url(prov.get("base_url") or ""):
        raise VLMError("缺少金鑰：請設定環境變數 %s 或於設定頁存入系統金鑰庫" % prov["key_env"])
    b64_img, mime = _encode_image(image_path, max_edge=max_edge, jpeg_quality=jpeg_quality)
    attempt = 0
    while True:
        if should_stop and should_stop():
            raise VLMError("已取消")
        try:
            raw = _call_openai_vl(prov, system_prompt, user_prompt, b64_img, mime, key, timeout=timeout)
            return _parse_json(raw)
        except VLMError as err:
            if not err.retryable or attempt >= retries:
                raise
            attempt += 1
            time.sleep(min(10.0, 2.0 * attempt))


def list_models(prov, root=None, timeout=15):
    key = settings.resolve_api_key(prov, root=root)
    base = str(prov.get("base_url") or "").rstrip("/")
    url = base + "/models"
    headers = {}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, headers=headers)
    try:
        with _opener(url).open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raise _http_error(err)
    except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as err:
        raise VLMError("連不上 %s：%s" % (url, getattr(err, "reason", err)))
    return [m.get("id") or m.get("name") for m in (data.get("data") or data.get("models") or []) if isinstance(m, dict)]
