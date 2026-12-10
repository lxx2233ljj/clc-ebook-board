# -*- coding: utf-8 -*-
"""元数据：本地种子 → 文件名解析 → 在线数据源（可选）。"""
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime

from . import config

_seed_cache = None


def _seed():
    global _seed_cache
    if _seed_cache is None:
        _seed_cache = config.load_seed()
    return _seed_cache


def parse_filename(stem):
    """从文件名解析书名与作者，支持常见命名风格。"""
    s = (stem or "").strip()
    authors = []
    title = s
    m = re.match(r"^\[(.+?)\]\s*(.+)$", s)
    if m:
        authors = [m.group(1).strip()]
        title = m.group(2)
    else:
        m = re.match(r"^(.+?)\s*[-—–]\s*(.+)$", s)
        if m:
            title = m.group(1)
            authors = [x.strip() for x in re.split(r"[、,，]", m.group(2)) if x.strip()]
    title = title.strip().strip("《》").strip()
    return title or s, authors


def cover_color(title):
    import hashlib
    h = int(hashlib.md5((title or "").encode("utf-8")).hexdigest()[:6], 16)
    return f"hsl({h % 360}, 55%, 42%)"


def resolve(lib_key, filename, stem):
    """扫描阶段使用：种子元数据优先，其次文件名解析。不联网。"""
    seed = _seed().get(f"{lib_key}::{filename}")
    if seed:
        return {
            "title": seed.get("title") or stem,
            "authors": seed.get("authors") or [],
            "publisher": seed.get("publisher") or "",
            "pub_year": seed.get("pub_year"),
            "tags": seed.get("tags") or [],
            "summary": seed.get("summary") or "",
            "language": seed.get("language") or "zh",
            "isbn": seed.get("isbn") or "",
            "meta_status": "seed",
            "meta_source": "本地种子数据",
        }
    title, authors = parse_filename(stem)
    return {
        "title": title,
        "authors": authors,
        "publisher": "",
        "pub_year": None,
        "tags": [],
        "summary": "",
        "language": "zh",
        "isbn": "",
        "meta_status": "parsed" if authors else "pending",
        "meta_source": "文件名解析" if authors else "待补全",
    }


# ------------------------------------------------------------ 在线数据源（可选）
def _http_json(url, timeout=6):
    req = urllib.request.Request(url, headers={"User-Agent": "ebook-board/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def fetch_google_books(title, author=""):
    q = title if not author else f"{title} {author}"
    url = "https://www.googleapis.com/books/v1/volumes?q=" + urllib.parse.quote(q) + "&maxResults=3"
    data = _http_json(url)
    items = data.get("items") or []
    if not items:
        return None
    info = items[0].get("volumeInfo", {})
    date = info.get("publishedDate", "")
    year = int(date[:4]) if re.match(r"^\d{4}", date or "") else None
    return {
        "title": info.get("title") or title,
        "authors": info.get("authors") or [],
        "publisher": info.get("publisher") or "",
        "pub_year": year,
        "isbn": next((i["identifier"] for i in info.get("industryIdentifiers", [])
                      if i.get("type") in ("ISBN_13", "ISBN_10")), ""),
        "summary": (info.get("description") or "")[:500],
        "language": info.get("language") or "zh",
        "source": "Google Books",
    }


def fetch_open_library(title, author=""):
    q = title if not author else f"{title} {author}"
    url = "https://openlibrary.org/search.json?q=" + urllib.parse.quote(q) + "&limit=3"
    data = _http_json(url)
    docs = data.get("docs") or []
    if not docs:
        return None
    d = docs[0]
    return {
        "title": d.get("title") or title,
        "authors": d.get("author_name") or [],
        "publisher": (d.get("publisher") or [""])[0],
        "pub_year": d.get("first_publish_year"),
        "isbn": (d.get("isbn") or [""])[0],
        "summary": "",
        "language": "zh",
        "source": "Open Library",
    }


PROVIDERS = [("Google Books", fetch_google_books), ("Open Library", fetch_open_library)]


def fetch_online(conn, book):
    """按顺序尝试在线数据源；同一本书只查一次（结果缓存）。"""
    key = f"book:{book['id']}"
    cached = conn.execute("SELECT * FROM meta_cache WHERE key=?", (key,)).fetchone()
    if cached:
        return {"ok": True, "cached": True, "source": cached["source"],
                "payload": json.loads(cached["payload"])}
    title = book.get("title") or ""
    author = (book.get("authors_text") or "").split("、")[0]
    errors = []
    for name, fn in PROVIDERS:
        try:
            res = fn(title, author)
        except Exception as e:  # 网络不可达/超时/解析失败
            errors.append(f"{name}: {type(e).__name__}")
            continue
        if res:
            conn.execute(
                "INSERT OR REPLACE INTO meta_cache(key, payload, source, fetched_at) VALUES (?,?,?,?)",
                (key, json.dumps(res, ensure_ascii=False), res["source"],
                 datetime.now().isoformat(timespec="seconds")))
            conn.commit()
            return {"ok": True, "cached": False, "source": res["source"], "payload": res}
    return {"ok": False, "errors": errors or ["无可用数据源"]}
