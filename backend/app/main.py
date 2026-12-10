# -*- coding: utf-8 -*-
"""电子书看板 API 服务。"""
import json
import os
import sqlite3
import threading
from datetime import datetime

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, convert, db, extract, meta, sync
from .db import one, rows
from .scanner import UNCATEGORIZED

app = FastAPI(title="电子书看板", version="1.0")
_sync_lock = threading.Lock()
_fts_ok = None


# ------------------------------------------------------------------ 启动
@app.on_event("startup")
def _startup():
    db.init_db()
    conn = db.get_conn()
    try:
        cfg = config.load_config()
        sync.ensure_libraries(conn, cfg)
        _ensure_fts(conn)
    finally:
        conn.close()


def _ensure_fts(conn):
    global _fts_ok
    if _fts_ok is not None:
        return _fts_ok
    try:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS books_fts USING fts5("
                     "title, authors_text, publisher, isbn, summary, stem,"
                     " content='books', content_rowid='id', tokenize='trigram')")
        _fts_ok = True
    except sqlite3.OperationalError:
        _fts_ok = False
    return _fts_ok


def rebuild_fts(conn):
    if _ensure_fts(conn):
        try:
            conn.execute("INSERT INTO books_fts(books_fts) VALUES('rebuild')")
            conn.commit()
        except sqlite3.OperationalError:
            pass


def _conn():
    return db.get_conn()


# ------------------------------------------------------------------ 工具
def _lib_or_404(conn, library_id):
    lib = one(conn, "SELECT * FROM libraries WHERE id=?", (library_id,))
    if not lib:
        raise HTTPException(404, "书库不存在")
    return lib


def build_where(f, exclude=None, conn=None):
    """把筛选条件拼成 WHERE 子句。

    exclude 用于分面聚合：计算某个维度的可选值时，排除该维度自身的筛选，
    这样选中「格式=pdf」后，格式列表里仍然能看到 epub / txt 及其册数，可以直接切换。
    conn 传入调用方已打开的连接，避免每次查询都新建连接。
    """
    clauses = ["b.library_id = :lib"]
    params = {"lib": f["library_id"]}
    status = f.get("status") or "active"
    if status != "all" and exclude != "status":
        clauses.append("b.status = :status")
        params["status"] = status
    if f.get("category_id") and exclude != "category":
        cat = one(conn or _conn(), "SELECT * FROM categories WHERE id=?", (f["category_id"],))
        if cat:
            rel = cat["rel_path"]
            clauses.append("(b.folder_rel_path = :catrel OR b.folder_rel_path LIKE :catpre)")
            params["catrel"] = rel
            params["catpre"] = (rel + "/%") if rel else "%"
    if f.get("format") and exclude != "format":
        clauses.append("EXISTS (SELECT 1 FROM files f WHERE f.book_id=b.id AND f.status='active'"
                       " AND f.format=:fmt)")
        params["fmt"] = f["format"]
    if f.get("author") and exclude != "author":
        clauses.append("EXISTS (SELECT 1 FROM book_authors ba JOIN authors a ON a.id=ba.author_id"
                       " WHERE ba.book_id=b.id AND a.name=:author)")
        params["author"] = f["author"]
    if f.get("tag") and exclude != "tag":
        clauses.append("EXISTS (SELECT 1 FROM book_tags bt JOIN tags t ON t.id=bt.tag_id"
                       " WHERE bt.book_id=b.id AND t.name=:tag)")
        params["tag"] = f["tag"]
    if f.get("publisher") and exclude != "publisher":
        clauses.append("b.publisher = :publisher")
        params["publisher"] = f["publisher"]
    if f.get("year_from") and exclude != "year":
        clauses.append("b.pub_year >= :yf")
        params["yf"] = int(f["year_from"])
    if f.get("year_to") and exclude != "year":
        clauses.append("b.pub_year <= :yt")
        params["yt"] = int(f["year_to"])
    if f.get("meta_status") and exclude != "meta":
        clauses.append("b.meta_status = :ms")
        params["ms"] = f["meta_status"]
    if f.get("q"):
        q = f["q"].strip()
        if q:
            params["q"] = f"%{q}%"
            clauses.append("(b.title LIKE :q OR b.authors_text LIKE :q OR b.publisher LIKE :q"
                           " OR b.isbn LIKE :q OR b.summary LIKE :q OR b.stem LIKE :q)")
    return " AND ".join(clauses), params


def _filters(library_id, category_id, format_, author, tag, publisher, year_from, year_to,
             status, meta_status, q):
    return {"library_id": library_id, "category_id": category_id, "format": format_,
            "author": author, "tag": tag, "publisher": publisher, "year_from": year_from,
            "year_to": year_to, "status": status, "meta_status": meta_status, "q": q}


SORTS = {
    "default": "b.title COLLATE NOCASE",
    "title": "b.title COLLATE NOCASE",
    "author": "b.authors_text COLLATE NOCASE",
    "year": "b.pub_year DESC, b.title",
    "year_asc": "b.pub_year ASC, b.title",
    "created": "b.created_at DESC",
    "updated": "b.updated_at DESC",
}


# ------------------------------------------------------------------ 基础接口
@app.get("/api/health")
def health():
    return {"ok": True, "time": datetime.now().isoformat(timespec="seconds")}


@app.get("/api/config")
def get_config():
    cfg = config.load_config()
    cal = config.find_calibre()
    return {
        "auto_apply_threshold": cfg.get("auto_apply_threshold", config.AUTO_APPLY_THRESHOLD),
        "match_threshold": cfg.get("match_threshold", config.MATCH_THRESHOLD),
        "online_fetch": config.ENABLE_ONLINE_FETCH,
        "book_exts": sorted(config.BOOK_EXTS),
        "convert_targets": config.CONVERT_TARGETS,
        "calibre": {"ok": cal.get("ok"), "version": cal.get("version")},
        "data_dir": config.DATA_DIR,
        "config_path": config.CONFIG_PATH,
    }


@app.get("/api/libraries")
def libraries():
    conn = _conn()
    try:
        out = []
        for lib in rows(conn, "SELECT * FROM libraries ORDER BY sort_order, id"):
            pending = one(conn, "SELECT COUNT(*) c FROM change_events WHERE library_id=?"
                                " AND decision='pending'", (lib["id"],))["c"]
            missing = one(conn, "SELECT COUNT(*) c FROM books WHERE library_id=? AND"
                                " status='missing'", (lib["id"],))["c"]
            size = one(conn, "SELECT COALESCE(SUM(size_bytes),0) s FROM files WHERE library_id=?"
                             " AND status='active'", (lib["id"],))["s"]
            dirs = one(conn, "SELECT COUNT(*) c FROM categories WHERE library_id=? AND"
                             " status='active' AND rel_path<>''", (lib["id"],))["c"]
            out.append({**lib, "pending": pending, "missing": missing,
                        "size_bytes": size, "dir_count": dirs,
                        "path_ok": os.path.isdir(lib["root_path"])})
        return out
    finally:
        conn.close()


@app.get("/api/tree")
def tree(library_id: int, include_missing: bool = False, only_filled: bool = True):
    """返回分类目录树。

    only_filled=True 时剪掉整棵子树都没有书的目录：目录树只呈现"真正装着书"的地方，
    避免一屏空文件夹。剪枝在算完 total_count 之后做，父子关系不丢。
    """
    conn = _conn()
    try:
        lib = _lib_or_404(conn, library_id)
        cats = rows(conn, "SELECT * FROM categories WHERE library_id=?", (library_id,))
        by_id = {c["id"]: {**c, "children": []} for c in cats}
        roots = []
        for c in by_id.values():
            if not include_missing and c["status"] != "active":
                continue
            p = by_id.get(c["parent_id"])
            if p and (include_missing or p["status"] == "active"):
                p["children"].append(c)
            else:
                roots.append(c)

        def walk(node, acc):
            total = node["book_count"]
            for ch in sorted(node["children"], key=lambda x: (x["clc_code"] or "", x["name"])):
                total += walk(ch, acc)
            node["total_count"] = total
            node["child_total"] = total - node["book_count"]
            acc.append(node["id"])
            return total

        for r in roots:
            walk(r, [])

        dropped = 0
        if only_filled:
            def prune(nodes):
                nonlocal dropped
                keep = []
                for n in nodes:
                    n["children"] = prune(n["children"])
                    if n.get("total_count", 0) > 0:
                        keep.append(n)
                    else:
                        dropped += 1
                return keep
            roots = prune(roots)
        return {"library": lib, "roots": roots, "pruned": dropped,
                "only_filled": only_filled}
    finally:
        conn.close()


@app.get("/api/books")
def books(library_id: int, category_id: int = None, format: str = None, author: str = None,
          tag: str = None, publisher: str = None, year_from: int = None, year_to: int = None,
          status: str = "active", meta_status: str = None, q: str = None,
          sort: str = "default", page: int = 1, page_size: int = 48):
    conn = _conn()
    try:
        f = _filters(library_id, category_id, format, author, tag, publisher, year_from,
                     year_to, status, meta_status, q)
        where, params = build_where(f, conn=conn)
        total = one(conn, f"SELECT COUNT(*) c FROM books b WHERE {where}", params)["c"]
        order = SORTS.get(sort, SORTS["default"])
        sql = (f"SELECT b.*, c.name cat_name, c.rel_path cat_rel, c.is_virtual cat_virtual,"
               f" (SELECT COUNT(*) FROM files f WHERE f.book_id=b.id AND f.status='active') file_count,"
               f" (SELECT COALESCE(SUM(size_bytes),0) FROM files f WHERE f.book_id=b.id AND f.status='active') size_bytes"
               f" FROM books b LEFT JOIN categories c ON c.id=b.category_id"
               f" WHERE {where} ORDER BY {order} LIMIT :lim OFFSET :off")
        params.update({"lim": page_size, "off": (page - 1) * page_size})
        items = rows(conn, sql, params)
        for it in items:
            it["formats"] = [r["format"] for r in rows(
                conn, "SELECT DISTINCT format FROM files WHERE book_id=? AND status='active'",
                (it["id"],))]
        return {"items": items, "total": total, "page": page, "page_size": page_size}
    finally:
        conn.close()


@app.get("/api/facets")
def facets(library_id: int, category_id: int = None, format: str = None, author: str = None,
           tag: str = None, publisher: str = None, year_from: int = None, year_to: int = None,
           status: str = "active", meta_status: str = None, q: str = None):
    conn = _conn()
    try:
        f = _filters(library_id, category_id, format, author, tag, publisher, year_from,
                     year_to, status, meta_status, q)

        def q_(exclude, sql, extra_params=None):
            where, params = build_where(f, exclude=exclude, conn=conn)
            p = dict(params)
            if extra_params:
                p.update(extra_params)
            return rows(conn, sql.format(where=where), p)

        out = {}
        out["formats"] = q_("format",
                            "SELECT f.format name, COUNT(DISTINCT b.id) count FROM books b"
                            " JOIN files f ON f.book_id=b.id AND f.status='active'"
                            " WHERE {where} GROUP BY f.format ORDER BY count DESC")
        out["authors"] = q_("author",
                            "SELECT a.name name, COUNT(DISTINCT b.id) count FROM books b"
                            " JOIN book_authors ba ON ba.book_id=b.id"
                            " JOIN authors a ON a.id=ba.author_id"
                            " WHERE {where} GROUP BY a.id ORDER BY count DESC, a.name LIMIT 60")
        out["tags"] = q_("tag",
                         "SELECT t.name name, COUNT(DISTINCT b.id) count FROM books b"
                         " JOIN book_tags bt ON bt.book_id=b.id JOIN tags t ON t.id=bt.tag_id"
                         " WHERE {where} GROUP BY t.id ORDER BY count DESC, t.name LIMIT 60")
        out["publishers"] = q_("publisher",
                               "SELECT b.publisher name, COUNT(*) count FROM books b"
                               " WHERE {where} AND b.publisher<>'' GROUP BY b.publisher"
                               " ORDER BY count DESC, b.publisher LIMIT 40")
        out["years"] = q_("year",
                          "SELECT b.pub_year name, COUNT(*) count FROM books b"
                          " WHERE {where} AND b.pub_year IS NOT NULL GROUP BY b.pub_year"
                          " ORDER BY b.pub_year DESC")
        out["meta"] = q_("meta",
                         "SELECT b.meta_status name, COUNT(*) count FROM books b"
                         " WHERE {where} GROUP BY b.meta_status")
        out["status"] = q_("status",
                           "SELECT b.status name, COUNT(*) count FROM books b"
                           " WHERE {where} GROUP BY b.status")
        return out
    finally:
        conn.close()


@app.get("/api/books/{book_id}")
def book_detail(book_id: int):
    conn = _conn()
    try:
        b = one(conn, "SELECT * FROM books WHERE id=?", (book_id,))
        if not b:
            raise HTTPException(404, "图书不存在")
        lib = one(conn, "SELECT * FROM libraries WHERE id=?", (b["library_id"],))
        cat = one(conn, "SELECT * FROM categories WHERE id=?", (b["category_id"],)) if b["category_id"] else None
        files = rows(conn, "SELECT * FROM files WHERE book_id=? ORDER BY is_primary DESC, format",
                     (book_id,))
        authors = [r["name"] for r in rows(
            conn, "SELECT a.name FROM book_authors ba JOIN authors a ON a.id=ba.author_id"
                  " WHERE ba.book_id=? ORDER BY ba.sort_order", (book_id,))]
        tags = rows(conn, "SELECT t.* FROM book_tags bt JOIN tags t ON t.id=bt.tag_id"
                          " WHERE bt.book_id=? ORDER BY t.name", (book_id,))
        path_parts = (b["folder_rel_path"] or "").split("/") if b["folder_rel_path"] else []
        events = rows(conn, "SELECT * FROM change_events WHERE (old_path LIKE ? OR new_path LIKE ?)"
                            " ORDER BY id DESC LIMIT 10",
                      (f"%{b['stem']}%", f"%{b['stem']}%"))
        return {"book": b, "library": lib, "category": cat, "files": files, "authors": authors,
                "tags": tags, "path_parts": path_parts, "events": events}
    finally:
        conn.close()


class BookPatch(BaseModel):
    title: str = None
    authors: list = None
    publisher: str = None
    pub_year: int = None
    summary: str = None
    isbn: str = None
    tags: list = None


@app.patch("/api/books/{book_id}")
def book_update(book_id: int, body: BookPatch):
    conn = _conn()
    try:
        b = one(conn, "SELECT * FROM books WHERE id=?", (book_id,))
        if not b:
            raise HTTPException(404, "图书不存在")
        fields, params = [], []
        for col in ("title", "publisher", "summary", "isbn"):
            v = getattr(body, col)
            if v is not None:
                fields.append(f"{col}=?")
                params.append(v)
        if body.pub_year is not None:
            fields.append("pub_year=?")
            params.append(body.pub_year)
        if body.authors is not None:
            fields.append("authors_text=?")
            params.append("、".join(body.authors))
            conn.execute("DELETE FROM book_authors WHERE book_id=?", (book_id,))
            sync._link_authors(conn, book_id, body.authors)
        if body.tags is not None:
            conn.execute("DELETE FROM book_tags WHERE book_id=?", (book_id,))
            sync._link_tags(conn, book_id, body.tags)
        if fields:
            fields.append("updated_at=?")
            params.append(sync.iso_now())
            params.append(book_id)
            conn.execute(f"UPDATE books SET {', '.join(fields)} WHERE id=?", params)
            conn.execute("UPDATE books SET meta_status='manual', meta_source='人工编辑'"
                         " WHERE id=? AND meta_status IN ('pending','parsed')", (book_id,))
        conn.commit()
        sync.recount(conn)
        rebuild_fts(conn)
        return {"ok": True}
    finally:
        conn.close()


@app.post("/api/books/{book_id}/fetch-meta")
def book_fetch_meta(book_id: int):
    conn = _conn()
    try:
        b = one(conn, "SELECT * FROM books WHERE id=?", (book_id,))
        if not b:
            raise HTTPException(404, "图书不存在")
        if not config.ENABLE_ONLINE_FETCH:
            return {"ok": False, "errors": ["在线抓取已关闭"]}
        res = meta.fetch_online(conn, b)
        if res.get("ok"):
            p = res["payload"]
            conn.execute("UPDATE books SET title=COALESCE(?,title), authors_text=COALESCE(?,authors_text),"
                         " publisher=COALESCE(?,publisher), pub_year=COALESCE(?,pub_year),"
                         " isbn=COALESCE(?,isbn), summary=COALESCE(?,summary), meta_status='fetched',"
                         " meta_source=?, updated_at=? WHERE id=?",
                         (p.get("title"), "、".join(p.get("authors") or []) or None,
                          p.get("publisher") or None, p.get("pub_year"), p.get("isbn") or None,
                          p.get("summary") or None, res["source"], sync.iso_now(), book_id))
            if p.get("authors"):
                conn.execute("DELETE FROM book_authors WHERE book_id=?", (book_id,))
                sync._link_authors(conn, book_id, p["authors"])
            conn.commit()
            sync.recount(conn)
        return res
    finally:
        conn.close()


@app.get("/api/files/{file_id}/download")
def download(file_id: int):
    conn = _conn()
    try:
        f = one(conn, "SELECT * FROM files WHERE id=?", (file_id,))
        if not f:
            raise HTTPException(404, "文件不存在")
        lib = one(conn, "SELECT * FROM libraries WHERE id=?", (f["library_id"],))
        path = os.path.realpath(os.path.join(lib["root_path"], f["rel_path"]))
        if not path.startswith(os.path.realpath(lib["root_path"])):
            raise HTTPException(400, "非法路径")
        if not os.path.exists(path):
            # 文件已不在原路径：若存在待确认的移动/改名变更，按新位置兜底读取
            alt = _pending_target_path(conn, f)
            if alt:
                path = alt
        if not os.path.exists(path):
            raise HTTPException(404, "物理文件不存在")
        return FileResponse(path, filename=os.path.basename(path))
    finally:
        conn.close()


def _pending_target_path(conn, f):
    """文件原路径已消失时，尝试从待确认变更里推导出它的新物理路径。

    待确认期间原库条目保持可见，但物理文件可能已被整批移动到新位置（含跨库），
    此时直接按记录路径读取会 404；这里按变更计划里的新位置兜底，保证仍可下载。
    """
    evts = rows(conn, "SELECT plan, old_library_id, new_library_id FROM change_events"
                      " WHERE decision='pending' AND plan IS NOT NULL")
    for e in evts:
        try:
            plan = json.loads(e["plan"]) if isinstance(e["plan"], str) else e["plan"]
        except (TypeError, ValueError):
            continue
        if not plan or plan.get("old_lib") != f["library_id"]:
            continue
        new_lib_id = plan.get("new_lib")
        new_rel = plan.get("new_rel")
        if not new_lib_id or not new_rel:
            continue
        kind = plan.get("kind")
        if kind == "file_move":
            if plan.get("file_id") != f["id"]:
                continue
            target_rel = new_rel
        elif kind == "dir_move":
            old_rel = plan.get("old_rel") or ""
            prefix = old_rel + "/"
            if not f["rel_path"].startswith(prefix):
                continue
            target_rel = new_rel + "/" + f["rel_path"][len(prefix):]
        else:
            continue
        nlib = one(conn, "SELECT * FROM libraries WHERE id=?", (new_lib_id,))
        if not nlib:
            continue
        root = os.path.realpath(nlib["root_path"])
        cand = os.path.realpath(os.path.join(root, target_rel))
        if not cand.startswith(root):
            continue
        if os.path.exists(cand):
            return cand
    return None


@app.get("/api/cover/{book_id}.svg")
def cover(book_id: int):
    conn = _conn()
    try:
        b = one(conn, "SELECT * FROM books WHERE id=?", (book_id,))
        if not b:
            raise HTTPException(404, "图书不存在")
        title = b["title"] or ""
        author = b["authors_text"] or ""
        color = b["cover_color"] or "#4a6fa5"
        lines, cur = [], ""
        for ch in title:
            cur += ch
            if len(cur) >= 7:
                lines.append(cur)
                cur = ""
        if cur:
            lines.append(cur)
        lines = lines[:4]
        svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="240" height="320" viewBox="0 0 240 320">',
               f'<rect width="240" height="320" fill="{color}"/>',
               '<rect x="14" y="14" width="212" height="292" fill="none" stroke="rgba(255,255,255,.35)" stroke-width="1.5"/>']
        y = 110
        for ln in lines:
            svg.append(f'<text x="120" y="{y}" font-size="26" font-family="sans-serif" fill="#fff"'
                       f' text-anchor="middle" font-weight="600">{_esc(ln)}</text>')
            y += 36
        svg.append(f'<text x="120" y="270" font-size="14" font-family="sans-serif"'
                   f' fill="rgba(255,255,255,.85)" text-anchor="middle">{_esc(author[:16])}</text>')
        svg.append(f'<text x="120" y="294" font-size="11" font-family="sans-serif"'
                   f' fill="rgba(255,255,255,.6)" text-anchor="middle">'
                   f'{_esc((b["primary_format"] or "").upper())}</text>')
        svg.append("</svg>")
        return Response("".join(svg), media_type="image/svg+xml",
                        headers={"Cache-Control": "max-age=3600"})
    finally:
        conn.close()


def _esc(s):
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ------------------------------------------------------------------ 统计看板
@app.get("/api/stats")
def stats(library_id: int):
    conn = _conn()
    try:
        lib = _lib_or_404(conn, library_id)
        books_n = one(conn, "SELECT COUNT(*) c FROM books WHERE library_id=? AND status='active'",
                      (library_id,))["c"]
        files_n = one(conn, "SELECT COUNT(*) c FROM files WHERE library_id=? AND status='active'",
                      (library_id,))["c"]
        size = one(conn, "SELECT COALESCE(SUM(size_bytes),0) s FROM files WHERE library_id=?"
                         " AND status='active'", (library_id,))["s"]
        dirs_n = one(conn, "SELECT COUNT(*) c FROM categories WHERE library_id=? AND"
                           " status='active' AND rel_path<>''", (library_id,))["c"]
        pending = one(conn, "SELECT COUNT(*) c FROM change_events WHERE library_id=?"
                            " AND decision='pending'", (library_id,))["c"]
        missing = one(conn, "SELECT COUNT(*) c FROM books WHERE library_id=? AND status='missing'",
                      (library_id,))["c"]
        meta_dist = rows(conn, "SELECT meta_status name, COUNT(*) count FROM books"
                               " WHERE library_id=? AND status='active' GROUP BY meta_status",
                         (library_id,))
        filled = sum(m["count"] for m in meta_dist if m["name"] in ("seed", "fetched", "manual",
                                                                    "embedded"))
        covers = one(conn, "SELECT COUNT(*) c FROM books WHERE library_id=? AND status='active'"
                           " AND IFNULL(has_cover,0)=1", (library_id,))["c"]

        # 顶层分类分布
        tops = rows(conn, "SELECT * FROM categories WHERE library_id=? AND depth=1 AND"
                          " status='active' ORDER BY clc_code, name", (library_id,))
        cat_dist = []
        for t in tops:
            if t["is_virtual"]:
                cnt = one(conn, "SELECT COUNT(*) c FROM books WHERE library_id=? AND"
                                " folder_rel_path=? AND status='active'",
                          (library_id, t["rel_path"]))["c"]
            else:
                cnt = one(conn, "SELECT COUNT(*) c FROM books WHERE library_id=? AND"
                                " (folder_rel_path=? OR folder_rel_path LIKE ?) AND status='active'",
                          (library_id, t["rel_path"], t["rel_path"] + "/%"))["c"]
            cat_dist.append({"name": t["display_name"] or t["name"], "code": t["clc_code"],
                             "count": cnt, "id": t["id"]})
        cat_dist.sort(key=lambda x: -x["count"])

        fmt_dist = rows(conn, "SELECT format name, COUNT(*) count, COALESCE(SUM(size_bytes),0) bytes"
                              " FROM files WHERE library_id=? AND status='active'"
                              " GROUP BY format ORDER BY count DESC", (library_id,))
        author_top = rows(conn, "SELECT a.name name, COUNT(DISTINCT b.id) count FROM books b"
                                " JOIN book_authors ba ON ba.book_id=b.id"
                                " JOIN authors a ON a.id=ba.author_id"
                                " WHERE b.library_id=? AND b.status='active'"
                                " GROUP BY a.id ORDER BY count DESC, a.name LIMIT 10", (library_id,))
        pub_top = rows(conn, "SELECT publisher name, COUNT(*) count FROM books WHERE library_id=?"
                             " AND status='active' AND publisher<>'' GROUP BY publisher"
                             " ORDER BY count DESC LIMIT 10", (library_id,))
        tag_top = rows(conn, "SELECT t.name name, COUNT(DISTINCT b.id) count FROM books b"
                             " JOIN book_tags bt ON bt.book_id=b.id JOIN tags t ON t.id=bt.tag_id"
                             " WHERE b.library_id=? AND b.status='active' GROUP BY t.id"
                             " ORDER BY count DESC LIMIT 12", (library_id,))
        year_dist = rows(conn, "SELECT pub_year name, COUNT(*) count FROM books WHERE library_id=?"
                               " AND status='active' AND pub_year IS NOT NULL"
                               " GROUP BY pub_year ORDER BY pub_year", (library_id,))
        depth_dist = rows(conn, "SELECT depth name, COUNT(*) count FROM categories"
                                " WHERE library_id=? AND status='active' AND rel_path<>''"
                                " GROUP BY depth ORDER BY depth", (library_id,))
        loose = one(conn, "SELECT COUNT(*) c FROM books WHERE library_id=? AND folder_rel_path=?"
                          " AND status='active'", (library_id, UNCATEGORIZED))["c"]
        empty_dirs = one(conn, "SELECT COUNT(*) c FROM categories c WHERE c.library_id=?"
                               " AND c.status='active' AND c.rel_path<>'' AND NOT EXISTS"
                               " (SELECT 1 FROM books b WHERE b.category_id=c.id"
                               "  AND b.status='active')", (library_id,))["c"]
        biggest = rows(conn, "SELECT c.display_name name, c.rel_path, COUNT(*) count FROM books b"
                             " JOIN categories c ON c.id=b.category_id WHERE b.library_id=?"
                             " AND b.status='active' GROUP BY c.id ORDER BY count DESC LIMIT 5",
                       (library_id,))
        evt_types = rows(conn, "SELECT type name, COUNT(*) count FROM change_events"
                               " WHERE library_id=? GROUP BY type ORDER BY count DESC", (library_id,))
        decisions = rows(conn, "SELECT decision name, COUNT(*) count FROM change_events"
                               " WHERE library_id=? GROUP BY decision", (library_id,))
        batches = rows(conn, "SELECT * FROM sync_batches WHERE library_id=? ORDER BY id DESC"
                             " LIMIT 8", (library_id,))
        for b in batches:
            # counts 在库里是 JSON 文本，接口层统一还原成对象，方便前端直接使用
            try:
                b["counts"] = json.loads(b["counts"]) if b.get("counts") else {}
            except (TypeError, ValueError):
                b["counts"] = {}
        dup = one(conn, "SELECT COUNT(*) c FROM (SELECT quick_hash FROM files WHERE library_id=?"
                        " AND status='active' GROUP BY quick_hash HAVING COUNT(*)>1)",
                  (library_id,))["c"]

        return {
            "library": lib,
            "cards": {"books": books_n, "files": files_n, "size_bytes": size, "dirs": dirs_n,
                      "pending": pending, "missing": missing, "loose": loose,
                      "empty_dirs": empty_dirs, "duplicates": dup,
                      "meta_filled": filled, "covers": covers,
                      "cover_rate": round(covers / books_n * 100, 1) if books_n else 0,
                      "meta_rate": round(filled / books_n * 100, 1) if books_n else 0},
            "meta_dist": meta_dist, "cat_dist": cat_dist, "fmt_dist": fmt_dist,
            "author_top": author_top, "pub_top": pub_top, "tag_top": tag_top,
            "year_dist": year_dist, "depth_dist": depth_dist, "biggest_dirs": biggest,
            "evt_types": evt_types, "decisions": decisions, "batches": batches,
        }
    finally:
        conn.close()


# ------------------------------------------------------------------ 变更中心
@app.get("/api/changes")
def changes(library_id: int = None, decision: str = None, batch_id: int = None,
            limit: int = 200):
    conn = _conn()
    try:
        sql = "SELECT e.*, l.name lib_name, ol.name old_lib_name, nl.name new_lib_name" \
              " FROM change_events e LEFT JOIN libraries l ON l.id=e.library_id" \
              " LEFT JOIN libraries ol ON ol.id=e.old_library_id" \
              " LEFT JOIN libraries nl ON nl.id=e.new_library_id WHERE 1=1"
        params = []
        if library_id:
            sql += " AND e.library_id=?"
            params.append(library_id)
        if decision:
            sql += " AND e.decision=?"
            params.append(decision)
        if batch_id:
            sql += " AND e.batch_id=?"
            params.append(batch_id)
        # 符合条件的总数（不受 limit 影响），前端据此提示「仅显示前 N 条」
        csql = "SELECT COUNT(*) c FROM change_events e WHERE 1=1"
        cparams = []
        if library_id:
            csql += " AND e.library_id=?"
            cparams.append(library_id)
        if decision:
            csql += " AND e.decision=?"
            cparams.append(decision)
        if batch_id:
            csql += " AND e.batch_id=?"
            cparams.append(batch_id)
        total = one(conn, csql, cparams)["c"]
        sql += " ORDER BY e.id DESC LIMIT ?"
        params.append(limit)
        events = rows(conn, sql, params)
        for e in events:
            e["evidence"] = json.loads(e["evidence"]) if e.get("evidence") else {}
            e["plan"] = json.loads(e["plan"]) if e.get("plan") else {}
        bsql = "SELECT b.*, l.name lib_name FROM sync_batches b LEFT JOIN libraries l" \
               " ON l.id=b.library_id"
        bparams = []
        if library_id:
            bsql += " WHERE b.library_id=?"
            bparams.append(library_id)
        bsql += " ORDER BY b.id DESC LIMIT 20"
        batches = rows(conn, bsql, bparams)
        for b in batches:
            b["counts"] = json.loads(b["counts"]) if b.get("counts") else {}
        return {"events": events, "batches": batches, "total": total, "limit": limit}
    finally:
        conn.close()


class DecideBody(BaseModel):
    decision: str


@app.post("/api/changes/{event_id}/decide")
def change_decide(event_id: int, body: DecideBody):
    conn = _conn()
    try:
        evt = sync.decide_event(conn, event_id, body.decision)
        rebuild_fts(conn)
        return {"ok": True, "event": evt}
    except sync.SyncError as e:
        raise HTTPException(400, str(e))
    finally:
        conn.close()


class BatchDecideBody(BaseModel):
    ids: list = None
    batch_id: int = None
    decision: str = "confirm"


@app.post("/api/changes/batch-decide")
def change_batch_decide(body: BatchDecideBody):
    conn = _conn()
    try:
        if body.ids:
            ids = body.ids
        elif body.batch_id:
            ids = [r["id"] for r in rows(conn, "SELECT id FROM change_events WHERE batch_id=?"
                                                " AND decision='pending'", (body.batch_id,))]
        else:
            raise HTTPException(400, "缺少 ids 或 batch_id")
        ok, failed = 0, []
        for eid in ids:
            try:
                sync.decide_event(conn, eid, body.decision)
                ok += 1
            except sync.SyncError as e:
                failed.append({"id": eid, "error": str(e)})
        rebuild_fts(conn)
        return {"ok": True, "applied": ok, "failed": failed}
    finally:
        conn.close()


# ------------------------------------------------------------------ 同步
class SyncBody(BaseModel):
    library_id: int = None


@app.post("/api/sync")
def do_sync(body: SyncBody):
    """手动触发同步。

    始终做全库扫描：跨库移动/跨库目录迁移的识别必须同时看到"移出"和"移入"两侧，
    只扫单个库会把跨库移动误判成"删除 + 新增"。
    """
    if not _sync_lock.acquire(blocking=False):
        return {"ok": False, "message": "已有同步任务在执行"}
    conn = _conn()
    try:
        cfg = config.load_config()
        sync.ensure_libraries(conn, cfg)
        summary = sync.run_sync(conn, cfg, lib_ids=None, trigger="manual")
        rebuild_fts(conn)
        st = config.load_settings()
        auto = None
        if st.get("auto_extract_on_sync"):
            # 同步后自动补一轮封面/元数据（只处理还缺的，跑在后台）
            auto = extract.start_auto(only_missing=True,
                                      want_cover=bool(st.get("auto_extract_covers", True)))
        return {"ok": True, "summary": summary, "auto_extract": auto}
    finally:
        conn.close()
        _sync_lock.release()


# ------------------------------------------------------------------ 整理建议
@app.get("/api/issues")
def issues(library_id: int):
    conn = _conn()
    try:
        lib = _lib_or_404(conn, library_id)
        loose = rows(conn, "SELECT b.id, b.title, b.folder_rel_path, b.primary_format FROM books b"
                           " WHERE b.library_id=? AND b.folder_rel_path=? AND b.status='active'",
                     (library_id, UNCATEGORIZED))
        pending_meta = rows(conn, "SELECT id, title, stem, folder_rel_path, primary_format"
                                  " FROM books WHERE library_id=? AND status='active'"
                                  " AND meta_status='pending'", (library_id,))
        parsed_meta = rows(conn, "SELECT id, title, authors_text, primary_format FROM books WHERE"
                                 " library_id=? AND status='active' AND meta_status='parsed'",
                           (library_id,))
        missing = rows(conn, "SELECT id, title, folder_rel_path, missing_since FROM books WHERE"
                             " library_id=? AND status='missing' ORDER BY missing_since DESC",
                       (library_id,))
        dup_groups = rows(conn, "SELECT quick_hash, COUNT(*) n FROM files WHERE library_id=?"
                                " AND status='active' GROUP BY quick_hash HAVING n>1",
                          (library_id,))
        dups = []
        for g in dup_groups:
            fs = rows(conn, "SELECT f.*, b.title, l.name lib_name FROM files f"
                            " LEFT JOIN books b ON b.id=f.book_id"
                            " LEFT JOIN libraries l ON l.id=f.library_id"
                            " WHERE f.quick_hash=? AND f.status='active'", (g["quick_hash"],))
            cross = len({f["library_id"] for f in fs}) > 1
            dups.append({"quick_hash": g["quick_hash"], "files": fs, "cross_library": cross})
        cross_only = []
        for g in rows(conn, "SELECT quick_hash, COUNT(*) n FROM files WHERE status='active'"
                            " GROUP BY quick_hash HAVING n>1"):
            fs = rows(conn, "SELECT f.*, b.title, l.name lib_name FROM files f"
                            " LEFT JOIN books b ON b.id=f.book_id"
                            " LEFT JOIN libraries l ON l.id=f.library_id"
                            " WHERE f.quick_hash=? AND f.status='active'", (g["quick_hash"],))
            libs_involved = {f["library_id"] for f in fs}
            if len(libs_involved) > 1 and library_id in libs_involved:
                cross_only.append({"quick_hash": g["quick_hash"], "files": fs, "cross_library": True})
        return {"library": lib, "loose": loose, "pending_meta": pending_meta,
                "parsed_meta": parsed_meta, "missing": missing, "duplicates": dups,
                "cross_duplicates": cross_only}
    finally:
        conn.close()


# ------------------------------------------------------------------ 封面（实图）
@app.get("/api/cover/{book_id}.img")
def cover_image(book_id: int):
    """返回从电子书里提取出来的真实封面；没有则 404，前端回退到 SVG 书脊。"""
    conn = _conn()
    try:
        b = one(conn, "SELECT id, cover_path, has_cover, updated_at FROM books WHERE id=?",
                (book_id,))
        if not b or not b.get("has_cover") or not b.get("cover_path"):
            raise HTTPException(404, "没有封面图")
        path = os.path.join(config.DATA_DIR, b["cover_path"])
        if not os.path.exists(path):
            raise HTTPException(404, "封面文件已丢失")
        ext = os.path.splitext(path)[1].lower()
        media = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                 ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp"}.get(ext,
                                                                                    "image/jpeg")
        return FileResponse(path, media_type=media,
                            headers={"Cache-Control": "max-age=86400"})
    finally:
        conn.close()


# ------------------------------------------------------------------ 扩展接口
from . import routes2 as _routes2   # noqa: E402  （放在末尾避免循环导入）

app.include_router(_routes2.router)


# ------------------------------------------------------------------ 静态前端
if os.path.isdir(config.FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=config.FRONTEND_DIR, html=True), name="frontend")
