# -*- coding: utf-8 -*-
"""从电子书文件里直接提取元数据与封面。

三条通道，按可靠性依次尝试：
1. calibre 的 ebook-meta —— 一个成熟的电子书工具，支持 epub/pdf/mobi/azw3/azw 等格式，
   元数据字段和封面都读得比较准，装了 calibre 就用它。
2. 原生解析 —— epub 直接读 zip 里的 OPF（dc:title/dc:creator/... 与 cover-image），
   PDF 用 pypdf 读文档信息字典 + 取首页内嵌图当封面。没装 calibre 也能跑。
3. 都没有内嵌信息时，交给 meta.py 的文件名解析兜底，不算失败。
"""
import hashlib
import html
import os
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from datetime import datetime
from xml.etree import ElementTree as ET

from . import config, db

# 进度（单进程内可见，供前端轮询）
STATE = {
    "running": False, "total": 0, "done": 0, "ok": 0, "failed": 0,
    "started_at": None, "finished_at": None, "message": "", "recent": [],
}
_LOCK = threading.Lock()


# ------------------------------------------------------------------ 工具
def _clean(s):
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", str(s))
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def _year(s):
    m = re.search(r"(1[5-9]\d{2}|20\d{2})", str(s or ""))
    return int(m.group(1)) if m else None


def _save_cover(book_id, data, ext="jpg"):
    """把封面字节落盘到 data/covers，返回相对 data 目录的路径。"""
    if not data or len(data) < 512:
        return None
    ext = (ext or "jpg").lower().lstrip(".")
    if ext in ("jpeg", "jpe"):
        ext = "jpg"
    if ext not in ("jpg", "png", "gif", "webp", "bmp"):
        ext = "jpg"
    d = config.covers_dir()
    for old in os.listdir(d):
        if old.startswith(f"{book_id}."):
            try:
                os.remove(os.path.join(d, old))
            except OSError:
                pass
    path = os.path.join(d, f"{book_id}.{ext}")
    with open(path, "wb") as f:
        f.write(data)
    return os.path.relpath(path, config.DATA_DIR)


def _img_ext_from_bytes(data):
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"GIF8":
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return "jpg"


# ------------------------------------------------------------------ EPUB
def _local(tag):
    return tag.rsplit("}", 1)[-1]


def read_epub(path):
    """读 EPUB 的 OPF 与封面，返回统一结构；失败返回 None。"""
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            opf_path = None
            if "META-INF/container.xml" in names:
                root = ET.fromstring(z.read("META-INF/container.xml"))
                for el in root.iter():
                    if _local(el.tag) == "rootfile" and el.get("full-path"):
                        opf_path = el.get("full-path")
                        break
            if not opf_path:
                cands = [n for n in names if n.lower().endswith(".opf")]
                opf_path = cands[0] if cands else None
            if not opf_path:
                return None
            opf = ET.fromstring(z.read(opf_path))
            base = os.path.dirname(opf_path)

            def vals(name):
                out = []
                for el in opf.iter():
                    if _local(el.tag) == name and (el.text or "").strip():
                        out.append(el.text.strip())
                return out

            def attr(el, key):
                for k, v in el.attrib.items():
                    if _local(k) == key:
                        return v
                return None

            titles = vals("title")
            creators = vals("creator")
            subjects = [s for s in vals("subject")]
            data = {
                "title": titles[0] if titles else "",
                "authors": creators,
                "publisher": (vals("publisher") or [""])[0],
                "pub_year": _year((vals("date") or [""])[0]),
                "language": (vals("language") or [""])[0],
                "summary": _clean((vals("description") or [""])[0])[:600],
                "isbn": next((re.sub(r"[^0-9Xx]", "", i) for i in vals("identifier")
                              if re.search(r"\d{9,13}", i)), ""),
                "series": "",
                "tags": [s for s in subjects if s][:8],
                "meta_source": "EPUB 内嵌",
                "cover": None,
                "cover_ext": "jpg",
            }

            # 封面：EPUB2 用 <meta name="cover" content="id">，EPUB3 用 properties="cover-image"
            cover_href = None
            cover_id = None
            for el in opf.iter():
                if _local(el.tag) == "meta" and (attr(el, "name") or "") == "cover":
                    cover_id = attr(el, "content")
            items = []
            for el in opf.iter():
                if _local(el.tag) == "item" and attr(el, "href"):
                    items.append({"id": attr(el, "id"), "href": attr(el, "href"),
                                  "props": attr(el, "properties") or "",
                                  "type": attr(el, "media-type") or ""})
            if cover_id:
                cover_href = next((i["href"] for i in items if i["id"] == cover_id), None)
            if not cover_href:
                cover_href = next((i["href"] for i in items
                                   if "cover-image" in i["props"]), None)
            if not cover_href:
                cover_href = next((i["href"] for i in items
                                   if i["type"].startswith("image/")
                                   and re.search(r"cover", i["href"], re.I)), None)
            if cover_href:
                from urllib.parse import unquote
                target = os.path.normpath(os.path.join(base, unquote(cover_href))).replace("\\", "/")
                if target in names:
                    raw = z.read(target)
                    data["cover"] = raw
                    data["cover_ext"] = _img_ext_from_bytes(raw)
            return data
    except (OSError, zipfile.BadZipFile, ET.ParseError, KeyError):
        return None


# ------------------------------------------------------------------ PDF
def read_pdf(path):
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    try:
        reader = PdfReader(path)
        info = {}
        try:
            info = reader.metadata or {}
        except Exception:  # 部分 PDF 的 xmp 元数据会抛异常
            info = {}
        title = (info.get("/Title") or "").strip()
        author = (info.get("/Author") or "").strip()
        data = {
            "title": title,
            "authors": [a.strip() for a in re.split(r"[;、,，]", author) if a.strip()][:5],
            "publisher": (info.get("/Publisher") or "").strip(),
            "pub_year": _year(info.get("/CreationDate") or info.get("/ModDate") or ""),
            "language": "",
            "summary": _clean(info.get("/Subject") or "")[:600],
            "isbn": "",
            "series": "",
            "tags": [],
            "meta_source": "PDF 文档属性",
            "cover": None,
            "cover_ext": "jpg",
        }
        # 首页内嵌图通常就是书封，挑面积最大的一张
        best, best_area = None, 0
        try:
            for page in reader.pages[:2]:
                for img in getattr(page, "images", []):
                    try:
                        pil = img.image
                        area = (pil.width or 0) * (pil.height or 0)
                        if area > best_area:
                            best, best_area = pil, area
                    except Exception:
                        continue
        except Exception:
            best = None
        if best is not None and best_area > 20000:
            import io
            buf = io.BytesIO()
            best.convert("RGB").save(buf, format="JPEG", quality=88)
            data["cover"] = buf.getvalue()
            data["cover_ext"] = "jpg"
        return data
    except Exception:
        return None


# ------------------------------------------------------------------ calibre
def _parse_meta_stdout(text):
    out = {}
    for line in (text or "").splitlines():
        m = re.match(r"^([A-Za-z][A-Za-z ()/&.-]{1,24}?)\s*:\s*(.+)$", line)
        if m:
            out[m.group(1).strip().lower()] = m.group(2).strip()
    return out


def read_calibre(path, cal=None):
    cal = cal or config.find_calibre()
    if not cal.get("ok") or not cal.get("meta"):
        return None
    tmpdir = tempfile.mkdtemp(prefix="ebmeta-")
    cov = os.path.join(tmpdir, "cover.jpg")
    try:
        p = subprocess.run([cal["meta"], path, "--get-cover", cov],
                           capture_output=True, text=True, timeout=90,
                           env=config.calibre_env())
        fields = _parse_meta_stdout(p.stdout or "")
        if not fields:
            return None
        authors_raw = fields.get("author(s)") or fields.get("authors") or ""
        tags_raw = fields.get("tags") or ""
        ident = fields.get("identifiers") or ""
        isbn = ""
        m = re.search(r"isbn:?\s*([0-9Xx\-]{9,20})", ident)
        if m:
            isbn = re.sub(r"[^0-9Xx]", "", m.group(1))
        cover = None
        if os.path.exists(cov) and os.path.getsize(cov) > 512:
            with open(cov, "rb") as f:
                cover = f.read()
        return {
            "title": fields.get("title") or "",
            "authors": [a.strip() for a in re.split(r"\s*&\s*|\s*;\s*", authors_raw) if a.strip()][:6],
            "publisher": fields.get("publisher") or "",
            "pub_year": _year(fields.get("published") or ""),
            "language": (fields.get("languages") or "").split(",")[0].strip(),
            "summary": _clean(fields.get("comments") or "")[:600],
            "isbn": isbn,
            "series": fields.get("series") or "",
            "tags": [t.strip() for t in re.split(r"[,，、]", tags_raw) if t.strip()][:8],
            "meta_source": "calibre 读取",
            "cover": cover,
            "cover_ext": _img_ext_from_bytes(cover) if cover else "jpg",
        }
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# ------------------------------------------------------------------ 汇总
def read_any(path):
    """按扩展名挑通道，返回 (数据 dict 或 None, 用到的通道名)。"""
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    cal = config.find_calibre()
    if cal.get("ok"):
        got = read_calibre(path, cal)
        if got and (got.get("title") or got.get("authors") or got.get("cover")):
            return got, "calibre"
    if ext == "epub":
        got = read_epub(path)
        if got:
            return got, "epub"
    if ext == "pdf":
        got = read_pdf(path)
        if got:
            return got, "pdf"
    return None, "none"


def best_file(conn, book_id):
    """取这本书最该拿来解析的文件（优先 epub，其次 pdf……）。"""
    fs = db.rows(conn, "SELECT * FROM files WHERE book_id=? AND status='active'", (book_id,))
    if not fs:
        return None
    order = {fmt: i for i, fmt in enumerate(config.FORMAT_PRIORITY)}
    fs.sort(key=lambda f: (order.get((f.get("format") or "").lower(), 99), -(f.get("size_bytes") or 0)))
    return fs[0]


def physical_path(conn, f):
    lib = db.one(conn, "SELECT * FROM libraries WHERE id=?", (f["library_id"],))
    if not lib:
        return None
    p = os.path.realpath(os.path.join(lib["root_path"], f["rel_path"]))
    if not p.startswith(os.path.realpath(lib["root_path"])):
        return None
    return p if os.path.exists(p) else None


def _merge(current, data, force):
    """把提取结果合并成待写字段；force=False 时只填空位，不覆盖已有值。"""
    patch = {}

    def put(key, value):
        if value in (None, "", [], 0):
            return
        if force or not current.get(key):
            patch[key] = value

    put("title", data.get("title"))
    authors = data.get("authors") or []
    if authors and (force or not (current.get("authors_text") or "").strip()):
        patch["authors_text"] = "、".join(dict.fromkeys(authors))
    put("publisher", data.get("publisher"))
    put("pub_year", data.get("pub_year"))
    put("isbn", data.get("isbn"))
    put("summary", data.get("summary"))
    put("series", data.get("series"))
    if data.get("language"):
        patch["language"] = data["language"]
    return patch


def extract_one(conn, book_id, force=False, want_cover=True):
    """解析单本书，写回数据库和封面文件。返回结果字典。"""
    book = db.one(conn, "SELECT * FROM books WHERE id=?", (book_id,))
    if not book:
        return {"ok": False, "error": "图书不存在"}
    f = best_file(conn, book["id"])
    if not f:
        return {"ok": False, "error": "没有可读文件"}
    path = physical_path(conn, f)
    if not path:
        return {"ok": False, "error": "物理文件不存在"}

    data, via = read_any(path)
    now = datetime.now().isoformat(timespec="seconds")
    result = {"book_id": book["id"], "channel": via}

    if not data:
        conn.execute("UPDATE books SET meta_checked_at=? WHERE id=?", (now, book["id"]))
        conn.commit()
        return {"ok": False, "error": "没有可读的内嵌元数据", "book_id": book["id"],
                "channel": via}

    patch = _merge(book, data, force)
    sets, params = [], []
    for k, v in patch.items():
        sets.append(f"{k}=?")
        params.append(v)
    # 封面：已有实图且不强制时跳过
    cover_rel = None
    if want_cover and data.get("cover"):
        if force or not book.get("has_cover"):
            cover_rel = _save_cover(book["id"], data["cover"], data.get("cover_ext"))
            if cover_rel:
                sets.append("cover_path=?")
                params.append(cover_rel)
                sets.append("cover_source=?")
                params.append(data.get("meta_source") or via)
                sets.append("has_cover=1")
    if sets:
        sets.append("meta_status=?")
        params.append("embedded")
        sets.append("meta_source=?")
        params.append(data.get("meta_source") or via)
        sets.append("updated_at=?")
        params.append(now)
        params.append(book["id"])
        conn.execute(f"UPDATE books SET {', '.join(sets)} WHERE id=?", params)
    else:
        conn.execute("UPDATE books SET meta_checked_at=?, meta_source=COALESCE(NULLIF(meta_source,''),?)"
                     " WHERE id=?", (now, data.get("meta_source") or via, book["id"]))

    # 主题词当作标签补进去（不覆盖已有的手工标签）
    tags = data.get("tags") or []
    if tags:
        have = {r["name"] for r in db.rows(
            conn, "SELECT t.name FROM tags t JOIN book_tags bt ON bt.tag_id=t.id"
                  " WHERE bt.book_id=?", (book["id"],))}
        for t in tags:
            t = t.strip()[:40]
            if not t or t in have:
                continue
            conn.execute("INSERT OR IGNORE INTO tags(name, color, type) VALUES (?,?,?)",
                         (t, "#7cb9a8", "embedded"))
            tid = db.one(conn, "SELECT id FROM tags WHERE name=?", (t,))["id"]
            conn.execute("INSERT OR IGNORE INTO book_tags(book_id, tag_id) VALUES (?,?)",
                         (book["id"], tid))
    conn.commit()

    result.update({"ok": True, "fields": sorted(patch.keys()),
                   "cover": bool(cover_rel), "source": data.get("meta_source")})
    return result


# ------------------------------------------------------------------ 批量/异步
def _candidates(conn, library_id=None, only_missing=True, ids=None):
    sql = ("SELECT b.id FROM books b WHERE b.status='active'")
    params = []
    if ids:
        sql = "SELECT b.id FROM books b WHERE b.id IN (%s)" % ",".join("?" * len(ids))
        params = list(ids)
    else:
        if library_id:
            sql += " AND b.library_id=?"
            params.append(library_id)
        if only_missing:
            sql += " AND (b.meta_status IN ('pending','parsed') OR IFNULL(b.has_cover,0)=0)"
        sql += " ORDER BY b.id"
    return [r["id"] for r in db.rows(conn, sql, params)]


def start_auto(ids=None, library_id=None, only_missing=True, force=False, want_cover=True):
    """后台线程批量提取，立即返回候选数量。"""
    probe = db.get_conn()
    try:
        targets = _candidates(probe, library_id, only_missing, ids)
    finally:
        probe.close()
    if not targets:
        return {"ok": True, "queued": 0, "message": "没有需要补全的书"}
    with _LOCK:
        if STATE["running"]:
            return {"ok": False, "queued": 0, "message": "已有提取任务在执行"}
        STATE.update({"running": True, "total": len(targets), "done": 0, "ok": 0,
                      "failed": 0, "started_at": datetime.now().isoformat(timespec="seconds"),
                      "finished_at": None, "message": "正在解析电子书内嵌信息", "recent": []})
    t = threading.Thread(target=_worker, args=(targets, force, want_cover), daemon=True)
    t.start()
    return {"ok": True, "queued": len(targets)}


def _worker(targets, force, want_cover):
    conn = db.get_conn()
    try:
        for bid in targets:
            try:
                res = extract_one(conn, bid, force=force, want_cover=want_cover)
            except Exception as e:  # 单本失败不影响整批
                res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            with _LOCK:
                STATE["done"] += 1
                if res.get("ok"):
                    STATE["ok"] += 1
                else:
                    STATE["failed"] += 1
                STATE["recent"] = ([{"book_id": bid, "ok": bool(res.get("ok")),
                                     "note": res.get("error") or res.get("source") or ""}]
                                   + STATE["recent"])[:8]
    finally:
        conn.close()
        with _LOCK:
            STATE["running"] = False
            STATE["message"] = "提取完成"
            STATE["finished_at"] = datetime.now().isoformat(timespec="seconds")


def status():
    with _LOCK:
        return dict(STATE)


def fingerprint_bytes(data):
    return hashlib.md5(data or b"").hexdigest()
