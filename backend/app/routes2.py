# -*- coding: utf-8 -*-
"""设置、书库管理、总览、批量改元数据、提取与格式转换等扩展接口。

从 main.py 拆出来的一批路由，统一挂在 api_router 上；main.py 在文件末尾
include 本模块，所以这里反向引用 main 里的公共助手不会造成循环导入。
"""
import json
import os
import threading

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import config, convert, db, extract, sync
from .db import one, rows
from .main import _conn, _lib_or_404, _sync_lock, rebuild_fts

router = APIRouter()


# ------------------------------------------------------------------ 设置
@router.get("/api/settings")
def get_settings():
    conn = _conn()
    try:
        cfg = config.load_config()
        cal = config.find_calibre()
        libs = rows(conn, "SELECT * FROM libraries ORDER BY sort_order, id")
        by_key = {lib["key"]: lib for lib in libs}
        items = []
        for entry in cfg["libraries"]:
            db_lib = by_key.get(entry.get("key")) or {}
            items.append({
                "id": db_lib.get("id"),
                "key": entry.get("key"),
                "name": entry.get("name"),
                "path": entry.get("path"),
                "display_path": entry.get("path"),
                "color": entry.get("color"),
                "sync_interval": entry.get("sync_interval"),
                "rules": entry.get("rules") or {},
                "exists": os.path.isdir(entry.get("path") or ""),
                "book_count": db_lib.get("book_count", 0),
                "last_sync_at": db_lib.get("last_sync_at"),
            })
        return {
            "app": config.load_settings(),
            "thresholds": {"auto_apply_threshold": cfg.get("auto_apply_threshold"),
                           "match_threshold": cfg.get("match_threshold")},
            "libraries": items,
            "calibre": {**cal, "available": convert.available()},
            "paths": {"data_dir": config.DATA_DIR, "config_path": config.CONFIG_PATH,
                      "settings_path": config.SETTINGS_PATH, "covers_dir": config.covers_dir(),
                      "convert_dir": config.convert_dir()},
            "convert_targets": config.CONVERT_TARGETS,
            "colors": config.LIB_COLORS,
        }
    finally:
        conn.close()


class SettingsBody(BaseModel):
    app: dict = None
    auto_apply_threshold: float = None
    match_threshold: float = None


@router.put("/api/settings")
def put_settings(body: SettingsBody):
    if body.app:
        config.save_settings(body.app)
    if body.auto_apply_threshold is not None or body.match_threshold is not None:
        cfg = config.load_config()
        if body.auto_apply_threshold is not None:
            cfg["auto_apply_threshold"] = max(0.5, min(1.0, float(body.auto_apply_threshold)))
        if body.match_threshold is not None:
            cfg["match_threshold"] = max(0.5, min(1.0, float(body.match_threshold)))
        config.save_config(cfg)
    return {"ok": True, "settings": config.load_settings()}


# ------------------------------------------------------------------ 目录浏览（选书库位置用）
@router.get("/api/fs/list")
def fs_list(path: str = None):
    """列出某个目录下的子目录，供设置页"浏览选择"书库位置。"""
    if not path:
        path = os.path.expanduser("~")
    path = os.path.normpath(os.path.abspath(os.path.expanduser(path)))
    if not os.path.exists(path):
        return {"ok": False, "path": path, "error": "目录不存在", "dirs": []}
    if not os.path.isdir(path):
        return {"ok": False, "path": path, "error": "这不是目录", "dirs": []}
    dirs = []
    try:
        with os.scandir(path) as it:
            for e in it:
                if e.name.startswith("."):
                    continue
                try:
                    if not e.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                dirs.append({"name": e.name, "path": os.path.join(path, e.name),
                             "has_books": _dir_has_books(os.path.join(path, e.name))})
    except PermissionError:
        return {"ok": False, "path": path, "error": "没有读取权限", "dirs": []}
    dirs.sort(key=lambda x: x["name"].lower())
    parent = os.path.dirname(path.rstrip("/")) or "/"
    return {"ok": True, "path": path, "parent": parent if path != "/" else None,
            "dirs": dirs[:300], "has_books": _dir_has_books(path, limit=400),
            "home": os.path.expanduser("~"), "root": "/"}


def _dir_has_books(path, limit=60):
    """浅层探测：目录里（含两层）是否已经有电子书文件，帮助用户认出书库。"""
    n = 0
    try:
        for i, (root, subdirs, files) in enumerate(os.walk(path)):
            for f in files:
                if os.path.splitext(f)[1].lower().lstrip(".") in config.BOOK_EXTS:
                    n += 1
                    if n >= limit:
                        return True
            if i > 2:
                break
    except OSError:
        return False
    return n > 0


# ------------------------------------------------------------------ 书库增删改
class LibraryBody(BaseModel):
    key: str = None
    name: str
    path: str
    color: str = None
    sync_interval: int = 15
    rules: dict = None
    create_dir: bool = False


def _norm_lib_path(p):
    p = (p or "").strip()
    if not p:
        return ""
    p = os.path.expanduser(p)
    if not os.path.isabs(p):
        p = os.path.join(config.ROOT_DIR, p)
    return os.path.normpath(p)


def _slug_key(cfg, name):
    import re as _re
    base = _re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    if not base:
        base = "lib"
    keys = {l.get("key") for l in cfg["libraries"]}
    key, i = base, 2
    while key in keys:
        key = f"{base}-{i}"
        i += 1
    return key


def _kick_sync_bg():
    """改完书库位置后，后台跑一轮同步，前端不用等。"""
    def run():
        if not _sync_lock.acquire(blocking=False):
            return
        conn = db.get_conn()
        try:
            cfg = config.load_config()
            sync.ensure_libraries(conn, cfg)
            sync.run_sync(conn, cfg, lib_ids=None, trigger="settings")
            rebuild_fts(conn)
        except Exception:
            pass
        finally:
            conn.close()
            _sync_lock.release()
    threading.Thread(target=run, daemon=True).start()


@router.post("/api/libraries")
def library_create(body: LibraryBody):
    path = _norm_lib_path(body.path)
    if not path:
        raise HTTPException(400, "请填写书库位置")
    if not os.path.isdir(path):
        if body.create_dir:
            try:
                os.makedirs(path, exist_ok=True)
            except OSError as e:
                raise HTTPException(400, f"创建目录失败：{e}")
        else:
            raise HTTPException(400, "目录不存在，可勾选「自动创建目录」")
    cfg = config.load_config()
    key = (body.key or "").strip() or _slug_key(cfg, body.name)
    if any((l.get("key") == key) for l in cfg["libraries"]):
        raise HTTPException(400, f"书库标识 {key} 已存在")
    cfg["libraries"].append({
        "key": key, "name": body.name, "path": path, "raw_path": path,
        "color": body.color or config.LIB_COLORS[len(cfg["libraries"]) % len(config.LIB_COLORS)],
        "sync_interval": body.sync_interval if body.sync_interval is not None else 15,
        "rules": body.rules or {"max_depth": 4, "loose_files_policy": "uncategorized"},
    })
    config.save_config(cfg)
    conn = _conn()
    try:
        sync.ensure_libraries(conn, config.load_config())
        lib = one(conn, "SELECT * FROM libraries WHERE key=?", (key,))
    finally:
        conn.close()
    _kick_sync_bg()
    return {"ok": True, "library": lib, "syncing": True}


@router.patch("/api/libraries/{library_id}")
def library_update(library_id: int, body: LibraryBody):
    conn = _conn()
    try:
        lib = _lib_or_404(conn, library_id)
    finally:
        conn.close()
    cfg = config.load_config()
    entry = next((l for l in cfg["libraries"] if l.get("key") == lib["key"]), None)
    if not entry:
        raise HTTPException(404, "配置文件里找不到这个书库")

    new_path = _norm_lib_path(body.path)
    path_changed = bool(new_path) and new_path != entry.get("path")
    if path_changed and not os.path.isdir(new_path):
        if body.create_dir:
            try:
                os.makedirs(new_path, exist_ok=True)
            except OSError as e:
                raise HTTPException(400, f"创建目录失败：{e}")
        else:
            raise HTTPException(400, "目录不存在，可勾选「自动创建目录」")

    entry["name"] = body.name or entry.get("name")
    if new_path:
        entry["path"] = new_path
        entry["raw_path"] = new_path
    if body.color:
        entry["color"] = body.color
    if body.sync_interval is not None:
        entry["sync_interval"] = body.sync_interval
    if body.rules is not None:
        entry["rules"] = body.rules
    config.save_config(cfg)

    conn = _conn()
    try:
        conn.execute("UPDATE libraries SET name=?, root_path=?, color=?, sync_interval=? WHERE id=?",
                     (entry["name"], entry["path"], entry.get("color") or "#7cb9a8",
                      entry.get("sync_interval") or 15, library_id))
        if path_changed:
            # 换了位置，旧路径下的分类/图书/文件记录全部失效，清掉等重新扫描
            for t in ("book_authors", "book_tags"):
                conn.execute(f"DELETE FROM {t} WHERE book_id IN"
                             " (SELECT id FROM books WHERE library_id=?)", (library_id,))
            conn.execute("DELETE FROM files WHERE library_id=?", (library_id,))
            conn.execute("DELETE FROM books WHERE library_id=?", (library_id,))
            conn.execute("DELETE FROM categories WHERE library_id=?", (library_id,))
            conn.execute("DELETE FROM change_events WHERE library_id=?", (library_id,))
            conn.execute("UPDATE libraries SET last_sync_at=NULL, book_count=0 WHERE id=?",
                         (library_id,))
        conn.commit()
    finally:
        conn.close()
    if path_changed:
        _kick_sync_bg()
    return {"ok": True, "path_changed": path_changed, "syncing": path_changed}


@router.delete("/api/libraries/{library_id}")
def library_delete(library_id: int, purge: bool = False):
    """从看板移除书库。只删数据库记录，绝不动磁盘上的书。"""
    conn = _conn()
    try:
        lib = _lib_or_404(conn, library_id)
        cfg = config.load_config()
        cfg["libraries"] = [l for l in cfg["libraries"] if l.get("key") != lib["key"]]
        config.save_config(cfg)
        for t in ("book_authors", "book_tags"):
            conn.execute(f"DELETE FROM {t} WHERE book_id IN"
                         " (SELECT id FROM books WHERE library_id=?)", (library_id,))
        conn.execute("DELETE FROM files WHERE library_id=?", (library_id,))
        conn.execute("DELETE FROM books WHERE library_id=?", (library_id,))
        conn.execute("DELETE FROM categories WHERE library_id=?", (library_id,))
        conn.execute("DELETE FROM change_events WHERE library_id=?", (library_id,))
        conn.execute("DELETE FROM sync_batches WHERE library_id=?", (library_id,))
        conn.execute("DELETE FROM convert_jobs WHERE library_id=?", (library_id,))
        conn.execute("DELETE FROM libraries WHERE id=?", (library_id,))
        conn.commit()
        rebuild_fts(conn)
        return {"ok": True, "removed": lib["name"]}
    finally:
        conn.close()


# ------------------------------------------------------------------ 跨库总览（首页）
@router.get("/api/overview")
def overview():
    conn = _conn()
    try:
        libs = rows(conn, "SELECT * FROM libraries ORDER BY sort_order, id")
        items, totals = [], {"books": 0, "files": 0, "size_bytes": 0, "dirs": 0,
                             "pending": 0, "missing": 0, "covers": 0, "meta_filled": 0,
                             "duplicates": 0}
        for lib in libs:
            lid = lib["id"]
            books_n = one(conn, "SELECT COUNT(*) c FROM books WHERE library_id=? AND status='active'",
                          (lid,))["c"]
            files_n = one(conn, "SELECT COUNT(*) c FROM files WHERE library_id=? AND status='active'",
                          (lid,))["c"]
            size = one(conn, "SELECT COALESCE(SUM(size_bytes),0) s FROM files WHERE library_id=?"
                             " AND status='active'", (lid,))["s"]
            dirs_n = one(conn, "SELECT COUNT(*) c FROM categories WHERE library_id=?"
                               " AND status='active' AND rel_path<>''", (lid,))["c"]
            pending = one(conn, "SELECT COUNT(*) c FROM change_events WHERE library_id=?"
                                " AND decision='pending'", (lid,))["c"]
            missing = one(conn, "SELECT COUNT(*) c FROM books WHERE library_id=? AND status='missing'",
                          (lid,))["c"]
            covers = one(conn, "SELECT COUNT(*) c FROM books WHERE library_id=? AND status='active'"
                               " AND IFNULL(has_cover,0)=1", (lid,))["c"]
            filled = one(conn, "SELECT COUNT(*) c FROM books WHERE library_id=? AND status='active'"
                               " AND meta_status IN ('seed','fetched','manual','embedded')",
                         (lid,))["c"]
            dup = one(conn, "SELECT COUNT(*) c FROM (SELECT quick_hash FROM files WHERE"
                            " library_id=? AND status='active' AND quick_hash IS NOT NULL"
                            " GROUP BY quick_hash HAVING COUNT(*)>1)", (lid,))["c"]
            item = {
                "id": lid, "key": lib["key"], "name": lib["name"], "path": lib["root_path"],
                "color": lib.get("color"), "books": books_n, "files": files_n,
                "size_bytes": size, "dirs": dirs_n, "pending": pending, "missing": missing,
                "covers": covers, "meta_filled": filled, "duplicates": dup,
                "meta_rate": round(filled / books_n * 100, 1) if books_n else 0,
                "cover_rate": round(covers / books_n * 100, 1) if books_n else 0,
                "last_sync_at": lib.get("last_sync_at"),
                "path_ok": os.path.isdir(lib["root_path"]),
            }
            items.append(item)
            for k in ("books", "files", "size_bytes", "dirs", "pending", "missing",
                      "covers", "meta_filled", "duplicates"):
                totals[k] += item[k]

        fmt_dist = rows(conn, "SELECT format name, COUNT(*) count, COALESCE(SUM(size_bytes),0) bytes"
                              " FROM files WHERE status='active' GROUP BY format"
                              " ORDER BY count DESC")
        meta_dist = rows(conn, "SELECT meta_status name, COUNT(*) count FROM books"
                               " WHERE status='active' GROUP BY meta_status ORDER BY count DESC")
        recent = rows(conn, "SELECT b.*, l.name lib_name FROM sync_batches b"
                            " LEFT JOIN libraries l ON l.id=b.library_id"
                            " ORDER BY b.id DESC LIMIT 6")
        for b in recent:
            try:
                b["counts"] = json.loads(b["counts"]) if b.get("counts") else {}
            except (TypeError, ValueError):
                b["counts"] = {}
        top_cats = rows(conn, "SELECT c.display_name name, c.rel_path, c.clc_code, l.name lib_name,"
                              " COUNT(b.id) count FROM categories c JOIN books b ON b.category_id=c.id"
                              " AND b.status='active' JOIN libraries l ON l.id=c.library_id"
                              " WHERE c.status='active' GROUP BY c.id ORDER BY count DESC LIMIT 8")
        cal = config.find_calibre()
        totals["meta_rate"] = round(totals["meta_filled"] / totals["books"] * 100, 1) if totals["books"] else 0
        totals["cover_rate"] = round(totals["covers"] / totals["books"] * 100, 1) if totals["books"] else 0
        return {"totals": totals, "libraries": items, "fmt_dist": fmt_dist,
                "meta_dist": meta_dist, "recent_batches": recent, "top_categories": top_cats,
                "calibre": {"ok": cal.get("ok"), "version": cal.get("version")},
                "running": extract.status()}
    finally:
        conn.close()


# ------------------------------------------------------------------ 批量改元数据
class BatchUpdateBody(BaseModel):
    ids: list
    mode: str = "overwrite"      # overwrite=覆盖填写；fill=只补空值
    title: str = None
    authors: str = None          # 「、」或「,」分隔
    publisher: str = None
    pub_year: int = None
    isbn: str = None
    summary: str = None
    language: str = None
    series: str = None
    tags_add: list = None
    tags_remove: list = None
    write_back: bool = False     # 同时用 calibre 写回文件本体


@router.post("/api/books/batch-update")
def books_batch_update(body: BatchUpdateBody):
    ids = [int(i) for i in (body.ids or [])][:2000]
    if not ids:
        raise HTTPException(400, "请先选择图书")
    fill = body.mode == "fill"
    fields = {}
    for col, val in (("publisher", body.publisher), ("isbn", body.isbn),
                     ("summary", body.summary), ("language", body.language),
                     ("series", body.series)):
        if val not in (None, ""):
            fields[col] = val
    if body.title not in (None, ""):
        fields["title"] = body.title
    if body.pub_year not in (None, 0):
        fields["pub_year"] = int(body.pub_year)
    authors = [a.strip() for a in re_split_authors(body.authors)] if body.authors else []

    conn = _conn()
    updated, wrote, failed = 0, 0, []
    try:
        for bid in ids:
            b = one(conn, "SELECT * FROM books WHERE id=?", (bid,))
            if not b:
                continue
            sets, params = [], []
            for col, val in fields.items():
                if fill and (b.get(col) not in (None, "", 0)):
                    continue
                sets.append(f"{col}=?")
                params.append(val)
            if authors and not (fill and (b.get("authors_text") or "").strip()):
                sets.append("authors_text=?")
                params.append("、".join(authors))
                conn.execute("DELETE FROM book_authors WHERE book_id=?", (bid,))
                sync._link_authors(conn, bid, authors)
            if body.tags_remove:
                for t in body.tags_remove:
                    tid = one(conn, "SELECT id FROM tags WHERE name=?", (t,))
                    if tid:
                        conn.execute("DELETE FROM book_tags WHERE book_id=? AND tag_id=?",
                                     (bid, tid["id"]))
            if body.tags_add:
                sync._link_tags(conn, bid, body.tags_add)
            if sets:
                sets.append("meta_status=?")
                params.append("manual")
                sets.append("meta_source=?")
                params.append("批量编辑")
                sets.append("updated_at=?")
                params.append(sync.iso_now())
                params.append(bid)
                conn.execute(f"UPDATE books SET {', '.join(sets)} WHERE id=?", params)
                updated += 1
            if body.write_back and (fields or authors):
                f = one(conn, "SELECT * FROM files WHERE book_id=? AND status='active'"
                              " ORDER BY is_primary DESC LIMIT 1", (bid,))
                lib = one(conn, "SELECT * FROM libraries WHERE id=?", (b["library_id"],))
                if f and lib and (f.get("format") or "").lower() in ("epub", "pdf", "mobi",
                                                                    "azw3", "docx"):
                    p = os.path.join(lib["root_path"], f["rel_path"])
                    res = convert.write_meta(p, {**fields, "authors": " & ".join(authors)})
                    if res.get("ok"):
                        wrote += 1
                    elif len(failed) < 10:
                        failed.append({"book_id": bid, "error": res.get("message")})
        conn.commit()
        sync.recount(conn)
        rebuild_fts(conn)
        cal = config.find_calibre()
        return {"ok": True, "updated": updated, "write_back": wrote, "failed": failed,
                "calibre_ok": bool(cal.get("ok"))}
    finally:
        conn.close()


def re_split_authors(text):
    import re as _re
    return [a for a in _re.split(r"[、,，;；/]+", text or "") if a.strip()]


# ------------------------------------------------------------------ 内嵌元数据/封面提取
class ExtractBody(BaseModel):
    ids: list = None
    library_id: int = None
    only_missing: bool = True
    force: bool = False
    cover: bool = True


@router.post("/api/extract")
def extract_start(body: ExtractBody):
    res = extract.start_auto(ids=body.ids, library_id=body.library_id,
                             only_missing=body.only_missing, force=body.force,
                             want_cover=body.cover)
    if res.get("ok") and res.get("queued"):
        pass
    return res


@router.get("/api/extract/status")
def extract_status():
    return extract.status()


@router.post("/api/books/{book_id}/extract")
def book_extract(book_id: int, force: bool = True, cover: bool = True):
    conn = _conn()
    try:
        res = extract.extract_one(conn, book_id, force=force, want_cover=cover)
        if res.get("ok"):
            rebuild_fts(conn)
        return res
    finally:
        conn.close()


# ------------------------------------------------------------------ 格式转换（calibre）
@router.get("/api/convert/info")
def convert_info():
    return convert.available()


class ConvertBody(BaseModel):
    book_id: int
    target: str = "epub"
    file_id: int = None


@router.post("/api/convert")
def convert_start(body: ConvertBody):
    res = convert.enqueue(body.book_id, body.target, body.file_id)
    if not res.get("ok"):
        return res
    return res


@router.get("/api/convert/jobs")
def convert_jobs(book_id: int = None, limit: int = 50):
    return {"items": convert.list_jobs(book_id, limit), "info": convert.available()}


@router.get("/api/convert/jobs/{job_id}/download")
def convert_download(job_id: int):
    j = convert.get_job(job_id)
    if not j:
        raise HTTPException(404, "任务不存在")
    p = j.get("out_path")
    if not p or not os.path.exists(p):
        raise HTTPException(404, "转换产物不存在")
    return FileResponse(p, filename=os.path.basename(p))


@router.delete("/api/convert/jobs/{job_id}")
def convert_delete(job_id: int):
    ok = convert.remove_job(job_id)
    if not ok:
        raise HTTPException(404, "任务不存在")
    return {"ok": True}
