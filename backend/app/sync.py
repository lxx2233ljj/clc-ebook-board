# -*- coding: utf-8 -*-
"""同步引擎：目录树随本地文件夹变动自动跟随。

流程：拍快照(基线) → 增量对账 → 变更识别 → 置信度分级 → 自动应用 / 待人工确认。
原则：宁可多列待确认，绝不误判；删除只标记 missing，不物理删除数据；
所有自动应用的变更都记录 before_state，可按批次回滚。
"""
import json
import os
import sqlite3
import uuid
from datetime import datetime

from . import config
from .db import one, rows
from .fingerprint import jaccard
from .meta import cover_color, resolve
from .scanner import UNCATEGORIZED, scan_library


class SyncError(Exception):
    pass


def iso_now():
    return datetime.now().isoformat(timespec="seconds")


def new_uid():
    return uuid.uuid4().hex


# ------------------------------------------------------------------ 基础工具
def ensure_libraries(conn, cfg):
    """把配置文件里的书库同步进数据库，返回带 id 的书库列表。"""
    out = []
    for i, lib in enumerate(cfg.get("libraries", [])):
        row = one(conn, "SELECT * FROM libraries WHERE key=?", (lib["key"],))
        if not row:
            conn.execute(
                "INSERT INTO libraries(key, name, root_path, color, sort_order, sync_interval, created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (lib["key"], lib["name"], lib["path"], lib.get("color", "#409EFF"),
                 i, lib.get("sync_interval", 15), iso_now()))
            row = one(conn, "SELECT * FROM libraries WHERE key=?", (lib["key"],))
        else:
            conn.execute("UPDATE libraries SET name=?, root_path=?, color=?, sort_order=?,"
                         " sync_interval=? WHERE id=?",
                         (lib["name"], lib["path"], lib.get("color", "#409EFF"),
                          i, lib.get("sync_interval", 15), row["id"]))
            row = one(conn, "SELECT * FROM libraries WHERE id=?", (row["id"],))
        item = dict(lib)
        item["id"] = row["id"]
        item.setdefault("rules", {})
        out.append(item)
    conn.commit()
    return out


def ensure_root(conn, lib):
    root = one(conn, "SELECT * FROM categories WHERE library_id=? AND rel_path=''", (lib["id"],))
    if not root:
        conn.execute(
            "INSERT INTO categories(uid, library_id, parent_id, name, display_name, rel_path,"
            " depth, is_virtual, status, last_seen_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (new_uid(), lib["id"], None, lib["name"], lib["name"], "", 0, 0, "active", iso_now()))
        conn.commit()
        root = one(conn, "SELECT * FROM categories WHERE library_id=? AND rel_path=''", (lib["id"],))
    return root


def resolve_cat(conn, lib_id, rel):
    return one(conn, "SELECT * FROM categories WHERE library_id=? AND rel_path=?", (lib_id, rel))


def cat_by_uid(conn, uid):
    return one(conn, "SELECT * FROM categories WHERE uid=?", (uid,))


def _prefix(rel):
    return (rel + "/") if rel else ""


def _subtree_hashes(conn, lib_id, rel):
    """数据库中某目录子树内文件的快速指纹集合（用于相似度匹配）。"""
    if rel == UNCATEGORIZED:
        sql = "SELECT quick_hash FROM files WHERE library_id=? AND dir_rel=? AND status='active'"
        params = (lib_id, rel)
    else:
        sql = ("SELECT quick_hash FROM files WHERE library_id=? AND status='active'"
               " AND rel_path LIKE ?")
        params = (lib_id, _prefix(rel) + "%")
    return {r["quick_hash"] for r in rows(conn, sql, params) if r["quick_hash"]}


def _count_books_under(conn, lib_id, rel):
    if rel == UNCATEGORIZED:
        return one(conn, "SELECT COUNT(*) c FROM books WHERE library_id=? AND folder_rel_path=?",
                   (lib_id, rel))["c"]
    # 直接位于该目录下的书，folder_rel_path 等于目录本身（无结尾斜杠），需单独匹配
    return one(conn, "SELECT COUNT(*) c FROM books WHERE library_id=? AND"
                     " (folder_rel_path=? OR folder_rel_path LIKE ?)",
               (lib_id, rel, _prefix(rel) + "%"))["c"]


# ------------------------------------------------------------------ 事件写入
def _rewrite_subtree(conn, old_rel, new_rel, old_lib, new_lib, delta=0):
    """把 old_rel 子树（目录节点 / 图书 / 文件）整体改写到 new_rel。

    直接位于 old_rel 下的图书与文件，其 folder_rel_path / dir_rel 恰好等于 old_rel
    （没有结尾斜杠），必须单独匹配，否则会漏改或被写成带结尾斜杠的路径。
    """
    old_p, new_p = _prefix(old_rel), _prefix(new_rel)
    like = old_p + "%"
    conn.execute("UPDATE categories SET rel_path = ? || substr(rel_path, ?), library_id=?,"
                 " depth = depth + ? WHERE library_id=? AND rel_path LIKE ?",
                 (new_p, len(old_p) + 1, new_lib, delta, old_lib, like))
    conn.execute("UPDATE books SET folder_rel_path=?, library_id=? WHERE library_id=?"
                 " AND folder_rel_path=?", (new_rel, new_lib, old_lib, old_rel))
    conn.execute("UPDATE books SET folder_rel_path = ? || substr(folder_rel_path, ?),"
                 " library_id=? WHERE library_id=? AND folder_rel_path LIKE ?",
                 (new_p, len(old_p) + 1, new_lib, old_lib, like))
    conn.execute("UPDATE files SET rel_path = ? || substr(rel_path, ?), library_id=?"
                 " WHERE library_id=? AND rel_path LIKE ?",
                 (new_p, len(old_p) + 1, new_lib, old_lib, like))
    conn.execute("UPDATE files SET dir_rel=? WHERE library_id=? AND dir_rel=?",
                 (new_rel, new_lib, old_rel))
    conn.execute("UPDATE files SET dir_rel = ? || substr(dir_rel, ?) WHERE library_id=?"
                 " AND dir_rel LIKE ?", (new_p, len(old_p) + 1, new_lib, like))


def add_event(conn, batch_id, lib_id, etype, old_path, new_path, old_lib, new_lib,
              affected, confidence, evidence, plan, decision):
    cur = conn.execute(
        "INSERT INTO change_events(batch_id, library_id, type, old_path, new_path,"
        " old_library_id, new_library_id, affected_books, confidence, evidence, decision,"
        " plan, detected_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (batch_id, lib_id, etype, old_path, new_path, old_lib, new_lib, affected,
         confidence, json.dumps(evidence, ensure_ascii=False), decision,
         json.dumps(plan, ensure_ascii=False), iso_now()))
    return cur.lastrowid


# ------------------------------------------------------------------ 应用变更
def apply_event(conn, evt):
    """执行一条变更事件，返回 before_state（用于回滚）。"""
    plan = json.loads(evt["plan"]) if isinstance(evt["plan"], str) else evt["plan"]
    kind = plan["kind"]
    now = iso_now()

    if kind == "dir_add":
        parent = resolve_cat(conn, plan["lib_id"], plan["parent_rel"])
        if not parent:
            raise SyncError(f"父节点不存在：{plan['parent_rel'] or '(库根)'}")
        if resolve_cat(conn, plan["lib_id"], plan["rel"]):
            raise SyncError("目标节点已存在")
        uid = new_uid()
        conn.execute(
            "INSERT INTO categories(uid, library_id, parent_id, name, display_name, rel_path,"
            " depth, fingerprint, clc_code, is_virtual, status, last_seen_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?, 'active', ?)",
            (uid, plan["lib_id"], parent["id"], plan["name"], plan["name"], plan["rel"],
             plan["depth"], plan.get("fingerprint"), plan.get("clc_code", ""),
             plan.get("is_virtual", 0), now))
        return {"uid": uid}

    if kind == "dir_move":
        cat = cat_by_uid(conn, plan["uid"])
        if not cat:
            raise SyncError("节点不存在")
        old_rel, new_rel = plan["old_rel"], plan["new_rel"]
        old_lib, new_lib = plan["old_lib"], plan["new_lib"]
        new_parent = resolve_cat(conn, new_lib, plan["new_parent_rel"])
        if not new_parent:
            raise SyncError(f"目标父节点不存在：{plan['new_parent_rel'] or '(库根)'}")
        conflict = one(conn, "SELECT * FROM categories WHERE library_id=? AND rel_path=? AND uid<>?",
                       (new_lib, new_rel, plan["uid"]))
        if conflict:
            raise SyncError("目标路径已存在同名节点")
        before = {"old_rel": cat["rel_path"], "old_name": cat["name"],
                  "old_parent_id": cat["parent_id"], "old_lib": cat["library_id"],
                  "old_depth": cat["depth"]}
        new_depth = new_parent["depth"] + 1
        delta = new_depth - cat["depth"]
        before["old_lib"] = cat["library_id"]
        _rewrite_subtree(conn, old_rel, new_rel, old_lib, new_lib, delta)
        conn.execute("UPDATE categories SET name=?, rel_path=?, parent_id=?, library_id=?,"
                     " depth=?, status='active', missing_since=NULL, last_seen_at=? WHERE id=?",
                     (plan["new_name"], new_rel, new_parent["id"], new_lib, new_depth, now, cat["id"]))
        return before

    if kind == "dir_remove":
        cat = cat_by_uid(conn, plan["uid"])
        if not cat:
            raise SyncError("节点不存在")
        rel, lib_id = cat["rel_path"], cat["library_id"]
        like = _prefix(rel) + "%"
        conn.execute("UPDATE categories SET status='missing', missing_since=?"
                     " WHERE library_id=? AND (id=? OR rel_path LIKE ?)",
                     (now, lib_id, cat["id"], like))
        conn.execute("UPDATE books SET status='missing', missing_since=? WHERE library_id=?"
                     " AND (folder_rel_path=? OR folder_rel_path LIKE ?)",
                     (now, lib_id, rel, like))
        conn.execute("UPDATE files SET status='missing', missing_since=? WHERE library_id=?"
                     " AND rel_path LIKE ?", (now, lib_id, like))
        return {"rel": rel, "lib_id": lib_id}

    if kind == "file_add":
        cat = resolve_cat(conn, plan["lib_id"], plan["dir_rel"]) or \
            resolve_cat(conn, plan["lib_id"], "")
        stem = os.path.splitext(plan["name"])[0]
        book = one(conn, "SELECT * FROM books WHERE library_id=? AND category_id=? AND stem=?",
                   (plan["lib_id"], cat["id"], stem))
        created_book = False
        if not book:
            lib = one(conn, "SELECT * FROM libraries WHERE id=?", (plan["lib_id"],))
            md = resolve(lib["key"], plan["name"], stem)
            conn.execute(
                "INSERT INTO books(uid, library_id, category_id, folder_rel_path, stem, title,"
                " authors_text, isbn, publisher, pub_year, language, summary, cover_color,"
                " primary_format, meta_status, meta_source, status, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'active', ?, ?)",
                (new_uid(), plan["lib_id"], cat["id"], plan["dir_rel"], stem, md["title"],
                 "、".join(md["authors"]), md["isbn"], md["publisher"], md["pub_year"],
                 md["language"], md["summary"], cover_color(md["title"]), plan["ext"],
                 md["meta_status"], md["meta_source"], now, now))
            book = one(conn, "SELECT * FROM books WHERE library_id=? AND category_id=? AND stem=?",
                       (plan["lib_id"], cat["id"], stem))
            created_book = True
            _link_authors(conn, book["id"], md["authors"])
            _link_tags(conn, book["id"], md["tags"])
        cur = conn.execute(
            "INSERT INTO files(book_id, library_id, rel_path, dir_rel, format, size_bytes,"
            " quick_hash, mtime, is_primary, status) VALUES (?,?,?,?,?,?,?,?,0,'active')",
            (book["id"], plan["lib_id"], plan["rel"], plan["dir_rel"], plan["ext"],
             plan["size"], plan["quick_hash"], plan["mtime"]))
        _refresh_primary(conn, book["id"])
        return {"file_id": cur.lastrowid, "created_book": created_book, "book_id": book["id"]}

    if kind == "file_move":
        f = one(conn, "SELECT * FROM files WHERE id=?", (plan["file_id"],))
        if not f:
            raise SyncError("文件记录不存在")
        cat = resolve_cat(conn, plan["new_lib"], plan["new_dir_rel"]) or \
            resolve_cat(conn, plan["new_lib"], "")
        before = {"old_rel": f["rel_path"], "old_dir_rel": f["dir_rel"],
                  "old_lib": f["library_id"], "old_cat_id": None, "old_folder": None}
        book = one(conn, "SELECT * FROM books WHERE id=?", (f["book_id"],)) if f["book_id"] else None
        if book:
            before["old_cat_id"] = book["category_id"]
            before["old_folder"] = book["folder_rel_path"]
            conn.execute("UPDATE books SET library_id=?, category_id=?, folder_rel_path=?,"
                         " status='active', missing_since=NULL, updated_at=? WHERE id=?",
                         (plan["new_lib"], cat["id"], plan["new_dir_rel"], now, book["id"]))
        conn.execute("UPDATE files SET rel_path=?, dir_rel=?, library_id=?, status='active',"
                     " missing_since=NULL WHERE id=?",
                     (plan["new_rel"], plan["new_dir_rel"], plan["new_lib"], f["id"]))
        return before

    if kind == "file_remove":
        f = one(conn, "SELECT * FROM files WHERE id=?", (plan["file_id"],))
        if not f:
            raise SyncError("文件记录不存在")
        conn.execute("UPDATE files SET status='missing', missing_since=? WHERE id=?", (now, f["id"]))
        book_missing = False
        if f["book_id"]:
            left = one(conn, "SELECT COUNT(*) c FROM files WHERE book_id=? AND status='active'",
                       (f["book_id"],))["c"]
            if left == 0:
                conn.execute("UPDATE books SET status='missing', missing_since=? WHERE id=?",
                             (now, f["book_id"]))
                book_missing = True
        return {"book_missing": book_missing}

    if kind == "file_modified":
        f = one(conn, "SELECT * FROM files WHERE id=?", (plan["file_id"],))
        if not f:
            raise SyncError("文件记录不存在")
        before = {"size": f["size_bytes"], "mtime": f["mtime"], "quick_hash": f["quick_hash"]}
        conn.execute("UPDATE files SET size_bytes=?, mtime=?, quick_hash=? WHERE id=?",
                     (plan["size"], plan["mtime"], plan["quick_hash"], f["id"]))
        conn.execute("UPDATE books SET updated_at=? WHERE id=?", (now, f["book_id"]))
        return before

    if kind == "restore_dir":
        cat = cat_by_uid(conn, plan["uid"])
        if not cat:
            raise SyncError("节点不存在")
        rel, lib_id = cat["rel_path"], cat["library_id"]
        like = _prefix(rel) + "%"
        conn.execute("UPDATE categories SET status='active', missing_since=NULL, last_seen_at=?"
                     " WHERE library_id=? AND (id=? OR rel_path LIKE ?)", (now, lib_id, cat["id"], like))
        conn.execute("UPDATE books SET status='active', missing_since=NULL WHERE library_id=?"
                     " AND (folder_rel_path=? OR folder_rel_path LIKE ?)", (lib_id, rel, like))
        conn.execute("UPDATE files SET status='active', missing_since=NULL WHERE library_id=?"
                     " AND rel_path LIKE ?", (lib_id, like))
        return {"rel": rel, "lib_id": lib_id}

    if kind == "restore_file":
        conn.execute("UPDATE files SET status='active', missing_since=NULL WHERE id=?",
                     (plan["file_id"],))
        if plan.get("book_id"):
            conn.execute("UPDATE books SET status='active', missing_since=NULL WHERE id=?",
                         (plan["book_id"],))
        return {"file_id": plan["file_id"]}

    raise SyncError(f"未知变更类型：{kind}")


def rollback_event(conn, evt):
    """撤销一条已应用的变更。"""
    plan = json.loads(evt["plan"]) if isinstance(evt["plan"], str) else evt["plan"]
    before = json.loads(evt["before_state"]) if evt.get("before_state") else {}
    kind = plan["kind"]
    now = iso_now()

    if kind == "dir_add":
        cat = one(conn, "SELECT * FROM categories WHERE uid=?", (before.get("uid"),))
        if cat:
            conn.execute("UPDATE categories SET status='missing', missing_since=? WHERE id=?",
                         (now, cat["id"]))
        return

    if kind == "dir_move":
        cat = cat_by_uid(conn, plan["uid"])
        if not cat:
            return
        old_rel, new_rel = plan["new_rel"], plan["old_rel"]
        old_lib, new_lib = plan["new_lib"], plan["old_lib"]
        delta = before.get("old_depth", cat["depth"]) - cat["depth"]
        _rewrite_subtree(conn, old_rel, new_rel, old_lib, new_lib, delta)
        conn.execute("UPDATE categories SET name=?, rel_path=?, parent_id=?, library_id=?, depth=?"
                     " WHERE id=?",
                     (before.get("old_name"), plan["old_rel"], before.get("old_parent_id"),
                      plan["old_lib"], before.get("old_depth"), cat["id"]))
        return

    if kind == "dir_remove":
        rel, lib_id = before.get("rel"), before.get("lib_id")
        if rel is None:
            return
        like = _prefix(rel) + "%"
        conn.execute("UPDATE categories SET status='active', missing_since=NULL WHERE library_id=?"
                     " AND (rel_path=? OR rel_path LIKE ?)", (lib_id, rel, like))
        conn.execute("UPDATE books SET status='active', missing_since=NULL WHERE library_id=?"
                     " AND (folder_rel_path=? OR folder_rel_path LIKE ?)", (lib_id, rel, like))
        conn.execute("UPDATE files SET status='active', missing_since=NULL WHERE library_id=?"
                     " AND rel_path LIKE ?", (lib_id, like))
        return

    if kind == "file_add":
        conn.execute("UPDATE files SET status='missing', missing_since=? WHERE id=?",
                     (now, before.get("file_id")))
        if before.get("created_book"):
            conn.execute("UPDATE books SET status='missing', missing_since=? WHERE id=?",
                         (now, before.get("book_id")))
        return

    if kind == "file_move":
        conn.execute("UPDATE files SET rel_path=?, dir_rel=?, library_id=? WHERE id=?",
                     (before.get("old_rel"), before.get("old_dir_rel"), before.get("old_lib"),
                      plan["file_id"]))
        if before.get("old_cat_id"):
            conn.execute("UPDATE books SET library_id=?, category_id=?, folder_rel_path=?"
                         " WHERE id=?", (before.get("old_lib"), before.get("old_cat_id"),
                                         before.get("old_folder"), plan["book_id"]))
        return

    if kind == "file_remove":
        conn.execute("UPDATE files SET status='active', missing_since=NULL WHERE id=?",
                     (plan["file_id"],))
        if before.get("book_missing") and plan.get("book_id"):
            conn.execute("UPDATE books SET status='active', missing_since=NULL WHERE id=?",
                         (plan["book_id"],))
        return

    if kind == "file_modified":
        conn.execute("UPDATE files SET size_bytes=?, mtime=?, quick_hash=? WHERE id=?",
                     (before.get("size"), before.get("mtime"), before.get("quick_hash"),
                      plan["file_id"]))
        return

    if kind in ("restore_dir", "restore_file"):
        if kind == "restore_file":
            conn.execute("UPDATE files SET status='missing', missing_since=? WHERE id=?",
                         (now, plan["file_id"]))
        return


def _link_authors(conn, book_id, authors):
    for i, a in enumerate(authors or []):
        a = (a or "").strip()
        if not a:
            continue
        conn.execute("INSERT OR IGNORE INTO authors(name) VALUES (?)", (a,))
        aid = one(conn, "SELECT id FROM authors WHERE name=?", (a,))["id"]
        conn.execute("INSERT OR IGNORE INTO book_authors(book_id, author_id, sort_order)"
                     " VALUES (?,?,?)", (book_id, aid, i))


def _link_tags(conn, book_id, tags):
    for t in tags or []:
        t = (t or "").strip()
        if not t:
            continue
        conn.execute("INSERT OR IGNORE INTO tags(name, type) VALUES (?, 'manual')", (t,))
        tid = one(conn, "SELECT id FROM tags WHERE name=?", (t,))["id"]
        conn.execute("INSERT OR IGNORE INTO book_tags(book_id, tag_id) VALUES (?,?)", (book_id, tid))


def _refresh_primary(conn, book_id):
    fs = rows(conn, "SELECT * FROM files WHERE book_id=? AND status='active'", (book_id,))
    if not fs:
        return
    pri = sorted(fs, key=lambda f: config.FORMAT_PRIORITY.index(f["format"])
                 if f["format"] in config.FORMAT_PRIORITY else 99)[0]
    conn.execute("UPDATE files SET is_primary = CASE WHEN id=? THEN 1 ELSE 0 END WHERE book_id=?",
                 (pri["id"], book_id))
    conn.execute("UPDATE books SET primary_format=? WHERE id=?", (pri["format"], book_id))


def recount(conn):
    conn.execute("UPDATE categories SET book_count = (SELECT COUNT(*) FROM books b"
                 " WHERE b.category_id = categories.id AND b.status='active')")
    conn.execute("UPDATE authors SET book_count = (SELECT COUNT(*) FROM book_authors ba"
                 " JOIN books b ON b.id = ba.book_id WHERE ba.author_id = authors.id"
                 " AND b.status='active')")
    conn.execute("UPDATE tags SET book_count = (SELECT COUNT(*) FROM book_tags bt"
                 " JOIN books b ON b.id = bt.book_id WHERE bt.tag_id = tags.id"
                 " AND b.status='active')")
    conn.execute("UPDATE libraries SET book_count = (SELECT COUNT(*) FROM books b"
                 " WHERE b.library_id = libraries.id AND b.status='active')")
    conn.commit()


# ------------------------------------------------------------------ 同步主流程
def run_sync(conn, cfg, lib_ids=None, trigger="manual"):
    libs = ensure_libraries(conn, cfg)
    target = [l for l in libs if lib_ids is None or l["id"] in lib_ids]
    threshold = float(cfg.get("match_threshold", config.MATCH_THRESHOLD))
    auto_threshold = float(cfg.get("auto_apply_threshold", config.AUTO_APPLY_THRESHOLD))

    scans, batches = {}, {}
    for lib in target:
        ensure_root(conn, lib)
        scans[lib["id"]] = scan_library(lib)
        cur = conn.execute("INSERT INTO sync_batches(library_id, trigger, started_at, status)"
                           " VALUES (?,?,?, 'running')", (lib["id"], trigger, iso_now()))
        batches[lib["id"]] = cur.lastrowid
    conn.commit()

    removed_dirs, added_dirs = [], []
    removed_files, added_files, modified_files = [], [], []
    restores = []

    for lib in target:
        scan = scans[lib["id"]]
        db_cats = {r["rel_path"]: r for r in rows(
            conn, "SELECT * FROM categories WHERE library_id=?", (lib["id"],))}
        db_files = {r["rel_path"]: r for r in rows(
            conn, "SELECT * FROM files WHERE library_id=?", (lib["id"],))}

        for rel, cat in db_cats.items():
            if rel == "" or cat["status"] == "missing":
                continue
            if rel not in scan["dirs"]:
                removed_dirs.append({"lib": lib, "cat": cat})
        for rel, info in scan["dirs"].items():
            if rel == "":
                continue
            cat = db_cats.get(rel)
            if cat is None:
                added_dirs.append({"lib": lib, "rel": rel, "info": info})
            elif cat["status"] == "missing":
                restores.append(("dir", lib, cat, info))

        for rel, f in db_files.items():
            if f["status"] == "missing":
                continue
            cur_f = scan["files"].get(rel)
            if cur_f is None:
                removed_files.append({"lib": lib, "file": f})
            elif (abs((f["mtime"] or 0) - cur_f["mtime"]) > 1 or f["size_bytes"] != cur_f["size"]
                  or f["quick_hash"] != cur_f["quick_hash"]):
                modified_files.append({"lib": lib, "file": f, "info": cur_f})
        for rel, info in scan["files"].items():
            f = db_files.get(rel)
            if f is None:
                added_files.append({"lib": lib, "rel": rel, "info": info})
            elif f["status"] == "missing":
                restores.append(("file", lib, f, info))

    events = []  # (order, event_id)
    ignored = {(r["type"], r["old_path"] or "", r["new_path"] or "",
                r["old_library_id"] or 0, r["new_library_id"] or 0)
               for r in rows(conn, "SELECT * FROM ignored_changes")}
    # 仍在等待人工确认的变更：本次同步若再次识别到，不重复生成事件
    pending_keys = {(r["type"], r["old_path"] or "", r["new_path"] or "",
                     r["old_library_id"] or 0, r["new_library_id"] or 0)
                    for r in rows(conn, "SELECT type, old_path, new_path, old_library_id,"
                                       " new_library_id FROM change_events WHERE decision='pending'")}
    detected = set()

    def emit(lib, etype, old_path, new_path, old_lib, new_lib, affected, conf, evidence, plan,
             force_pending=False):
        key = (etype, old_path or "", new_path or "", old_lib or 0, new_lib or 0)
        detected.add(key)
        if key in ignored:
            # 用户已明确忽略这组变更：不再生成事件，库内数据保持原样
            return None
        if key in pending_keys:
            # 已有同一条待确认记录，保持原样，避免重复堆积
            return None
        cross = old_lib is not None and new_lib is not None and old_lib != new_lib
        decision = "pending"
        if not force_pending and not cross and conf >= auto_threshold:
            decision = "auto_applied"
        eid = add_event(conn, batches[lib["id"]], lib["id"], etype, old_path, new_path,
                        old_lib, new_lib, affected, conf, evidence, plan, decision)
        events.append(eid)
        return eid

    # ---- 目录：先精确指纹，再相似度
    used_added = set()
    fp_map = {}
    for j, a in enumerate(added_dirs):
        fp_map.setdefault(a["info"]["fingerprint"], []).append(j)
    dir_pairs = []
    for i, r in enumerate(removed_dirs):
        cands = [j for j in fp_map.get(r["cat"]["fingerprint"], []) if j not in used_added]
        if len(cands) == 1:
            used_added.add(cands[0])
            dir_pairs.append((i, cands[0], 1.0,
                              {"match": "fingerprint", "fingerprint": r["cat"]["fingerprint"]}))
        elif len(cands) > 1:
            used_added.update(cands)
            dir_pairs.append((i, None, 0.0, {"match": "ambiguous",
                                             "candidates": [added_dirs[j]["rel"] for j in cands]}))
    matched_removed = {p[0] for p in dir_pairs}
    for i, r in enumerate(removed_dirs):
        if i in matched_removed:
            continue
        rset = _subtree_hashes(conn, r["lib"]["id"], r["cat"]["rel_path"])
        scored = []
        for j, a in enumerate(added_dirs):
            if j in used_added:
                continue
            sim = jaccard(rset, a["info"]["hashes"])
            if sim >= threshold:
                scored.append((sim, j))
        if not scored:
            continue
        scored.sort(reverse=True)
        if len(scored) == 1 or scored[0][0] - scored[1][0] > 0.05:
            used_added.add(scored[0][1])
            dir_pairs.append((i, scored[0][1], scored[0][0],
                              {"match": "similarity", "similarity": round(scored[0][0], 3)}))
        else:
            used_added.update(j for _, j in scored)
            dir_pairs.append((i, None, scored[0][0],
                              {"match": "ambiguous",
                               "candidates": [added_dirs[j]["rel"] for _, j in scored[:5]]}))

    # 第三轮：同名候选（移动的同时目录内容也变了）。只给候选，不自动应用。
    matched_removed = {p[0] for p in dir_pairs}
    for i, r in enumerate(removed_dirs):
        if i in matched_removed:
            continue
        base = r["cat"]["rel_path"].rsplit("/", 1)[-1]
        rset = _subtree_hashes(conn, r["lib"]["id"], r["cat"]["rel_path"])
        for j, a in enumerate(added_dirs):
            if j in used_added or a["info"]["name"] != base:
                continue
            sim = jaccard(rset, a["info"]["hashes"])
            if sim >= 0.4:
                used_added.add(j)
                dir_pairs.append((i, j, min(round(sim, 3), 0.89),
                                  {"match": "name_and_overlap", "similarity": round(sim, 3),
                                   "note": "目录同名且内容部分重合，需人工确认"}))
                break

    # 目录级变更会连带处理其子树内的文件（路径前缀重写 / 标记丢失），
    # 这些文件不再单独产生事件，避免同一批变更被重复应用。
    skip_removed, skip_added = [], []
    paired_removed = {p[0] for p in dir_pairs}
    for i, j, conf, ev in dir_pairs:
        r = removed_dirs[i]
        skip_removed.append((r["lib"]["id"], _prefix(r["cat"]["rel_path"])))
        cross = j is not None and removed_dirs[i]["lib"]["id"] != added_dirs[j]["lib"]["id"]
        is_pending = (j is None) or conf < auto_threshold or cross
        if j is not None:
            a = added_dirs[j]
            skip_added.append((a["lib"]["id"], _prefix(a["rel"]), is_pending))
        else:
            for cand in ev.get("candidates", []):
                for a in added_dirs:
                    if a["rel"] == cand:
                        skip_added.append((a["lib"]["id"], _prefix(a["rel"]), True))
    for i, r in enumerate(removed_dirs):
        if i not in paired_removed:
            skip_removed.append((r["lib"]["id"], _prefix(r["cat"]["rel_path"])))

    def _under(lib_id, path, prefixes):
        for item in prefixes:
            plib, pre = item[0], item[1]
            if plib == lib_id and (path == pre.rstrip("/") or path.startswith(pre)):
                return True
        return False

    def _under_pending(lib_id, path):
        for plib, pre, pending in skip_added:
            if pending and plib == lib_id and (path == pre.rstrip("/") or path.startswith(pre)):
                return True
        return False

    all_removed_files = list(removed_files)
    removed_hashes = {r["file"]["quick_hash"] for r in all_removed_files if r["file"]["quick_hash"]}
    removed_files = [r for r in removed_files
                     if not _under(r["lib"]["id"], r["file"]["rel_path"], skip_removed)]
    added_files = [a for a in added_files
                   if not _under_pending(a["lib"]["id"], a["info"]["real_dir"])
                   and not _under_pending(a["lib"]["id"], a["info"]["dir"])
                   and not (_under(a["lib"]["id"], a["info"]["real_dir"], skip_added)
                            and a["info"]["quick_hash"] in removed_hashes)]

    for i, j, conf, ev in dir_pairs:
        r = removed_dirs[i]
        cat = r["cat"]
        if j is None:
            plan = {"kind": "dir_move", "uid": cat["uid"], "old_rel": cat["rel_path"],
                    "new_rel": None, "old_lib": r["lib"]["id"], "new_lib": r["lib"]["id"],
                    "new_parent_rel": None, "new_name": cat["name"]}
            emit(r["lib"], "dir_moved", cat["rel_path"], None, r["lib"]["id"], None,
                 _count_books_under(conn, r["lib"]["id"], cat["rel_path"]), conf, ev, plan,
                 force_pending=True)
            continue
        a = added_dirs[j]
        new_rel = a["rel"]
        plan = {"kind": "dir_move", "uid": cat["uid"], "old_rel": cat["rel_path"],
                "new_rel": new_rel, "old_lib": r["lib"]["id"], "new_lib": a["lib"]["id"],
                "new_parent_rel": a["info"]["parent"], "new_name": a["info"]["name"]}
        etype = "dir_renamed" if (a["info"]["parent"] == cat["rel_path"].rsplit("/", 1)[0]
                                  if "/" in cat["rel_path"] else "") else "dir_moved"
        emit(r["lib"], etype, cat["rel_path"], new_rel, r["lib"]["id"], a["lib"]["id"],
             _count_books_under(conn, r["lib"]["id"], cat["rel_path"]), conf, ev, plan)

    for i, r in enumerate(removed_dirs):
        if i in {p[0] for p in dir_pairs}:
            continue
        cat = r["cat"]
        emit(r["lib"], "dir_removed", cat["rel_path"], None, r["lib"]["id"], None,
             _count_books_under(conn, r["lib"]["id"], cat["rel_path"]), 1.0,
             {"reason": "扫描未发现该目录"}, {"kind": "dir_remove", "uid": cat["uid"]})

    for j, a in enumerate(added_dirs):
        if j in used_added:
            continue
        info = a["info"]
        plan = {"kind": "dir_add", "lib_id": a["lib"]["id"], "rel": a["rel"],
                "name": info["name"], "parent_rel": info["parent"], "depth": info["depth"],
                "fingerprint": info["fingerprint"], "clc_code": info["clc_code"],
                "is_virtual": info["is_virtual"]}
        emit(a["lib"], "dir_added", None, a["rel"], None, a["lib"]["id"], 0, 1.0,
             {"reason": "新目录"}, plan)

    # ---- 文件：按快速指纹精确匹配
    used_added_f = set()
    hash_map = {}
    for j, a in enumerate(added_files):
        hash_map.setdefault(a["info"]["quick_hash"], []).append(j)
    file_pairs = []
    for i, r in enumerate(removed_files):
        cands = [j for j in hash_map.get(r["file"]["quick_hash"], []) if j not in used_added_f]
        if len(cands) == 1:
            used_added_f.add(cands[0])
            file_pairs.append((i, cands[0], 1.0, {"match": "quick_hash",
                                                  "quick_hash": r["file"]["quick_hash"]}))
        elif len(cands) > 1:
            used_added_f.update(cands)
            file_pairs.append((i, None, 0.0, {"match": "ambiguous",
                                              "candidates": [added_files[j]["rel"] for j in cands]}))

    # 同名候选（文件被移动且内容有改动）：只给候选，不自动应用
    matched_removed_f = {p[0] for p in file_pairs}
    for i, r in enumerate(removed_files):
        if i in matched_removed_f:
            continue
        base = r["file"]["rel_path"].rsplit("/", 1)[-1]
        for j, a in enumerate(added_files):
            if j in used_added_f or a["info"]["name"] != base:
                continue
            used_added_f.add(j)
            file_pairs.append((i, j, 0.5, {"match": "name_only",
                                           "note": "文件名相同但内容已变，需人工确认"}))
            break

    for i, j, conf, ev in file_pairs:
        r = removed_files[i]
        f = r["file"]
        if j is None:
            plan = {"kind": "file_move", "file_id": f["id"], "book_id": f["book_id"],
                    "old_rel": f["rel_path"], "new_rel": None, "old_lib": r["lib"]["id"],
                    "new_lib": None, "new_dir_rel": None}
            emit(r["lib"], "file_moved", f["rel_path"], None, r["lib"]["id"], None, 1, conf, ev,
                 plan, force_pending=True)
            continue
        a = added_files[j]
        plan = {"kind": "file_move", "file_id": f["id"], "book_id": f["book_id"],
                "old_rel": f["rel_path"], "new_rel": a["rel"], "old_lib": r["lib"]["id"],
                "new_lib": a["lib"]["id"], "new_dir_rel": a["info"]["dir"]}
        emit(r["lib"], "file_moved", f["rel_path"], a["rel"], r["lib"]["id"], a["lib"]["id"],
             1, conf, ev, plan)

    for i, r in enumerate(removed_files):
        if i in {p[0] for p in file_pairs}:
            continue
        f = r["file"]
        emit(r["lib"], "file_removed", f["rel_path"], None, r["lib"]["id"], None, 1, 1.0,
             {"reason": "扫描未发现该文件"},
             {"kind": "file_remove", "file_id": f["id"], "book_id": f["book_id"]})

    for j, a in enumerate(added_files):
        if j in used_added_f:
            continue
        info = a["info"]
        plan = {"kind": "file_add", "lib_id": a["lib"]["id"], "rel": a["rel"],
                "dir_rel": info["dir"], "name": info["name"], "ext": info["ext"],
                "size": info["size"], "mtime": info["mtime"], "quick_hash": info["quick_hash"]}
        emit(a["lib"], "file_added", None, a["rel"], None, a["lib"]["id"], 1, 1.0,
             {"reason": "新文件"}, plan)

    for m in modified_files:
        f, info = m["file"], m["info"]
        emit(m["lib"], "file_modified", f["rel_path"], f["rel_path"], m["lib"]["id"],
             m["lib"]["id"], 1, 1.0, {"reason": "大小或修改时间变化"},
             {"kind": "file_modified", "file_id": f["id"], "size": info["size"],
              "mtime": info["mtime"], "quick_hash": info["quick_hash"]})

    for kind, lib, row, info in restores:
        if kind == "dir":
            emit(lib, "dir_restored", row["rel_path"], row["rel_path"], lib["id"], lib["id"],
                 0, 1.0, {"reason": "目录重新出现"}, {"kind": "restore_dir", "uid": row["uid"]})
        else:
            emit(lib, "file_restored", row["rel_path"], row["rel_path"], lib["id"], lib["id"],
                 1, 1.0, {"reason": "文件重新出现"},
                 {"kind": "restore_file", "file_id": row["id"], "book_id": row["book_id"]})

    # 本次已扫描的库中，若旧的待确认变更在磁盘上已不存在（例如又改回去了），
    # 标记为失效，避免用户确认一条已经不成立的变更。
    ok_libs = [l["id"] for l in target if not scans[l["id"]].get("error")]
    if lib_ids is None and ok_libs:
        marks = ",".join("?" for _ in ok_libs)
        for evt in rows(conn, "SELECT id, type, old_path, new_path, old_library_id,"
                              " new_library_id, batch_id FROM change_events"
                              f" WHERE decision='pending' AND library_id IN ({marks})",
                        tuple(ok_libs)):
            if evt["batch_id"] in batches.values():
                continue
            key = (evt["type"], evt["old_path"] or "", evt["new_path"] or "",
                   evt["old_library_id"] or 0, evt["new_library_id"] or 0)
            if key not in detected:
                conn.execute("UPDATE change_events SET decision='stale', decided_at=?"
                             " WHERE id=?", (iso_now(), evt["id"]))

    conn.commit()

    # ---- 应用自动生效的变更（顺序：恢复 → 新增目录 → 目录移动 → 文件）
    order = {"dir_restored": 0, "file_restored": 1, "dir_added": 2, "dir_renamed": 3,
             "dir_moved": 3, "file_added": 4, "file_moved": 5, "file_modified": 6,
             "dir_removed": 7, "file_removed": 8}
    # 只处理本次同步产生的批次；历史批次的事件早已应用过，不能重复应用
    batch_ids = [batches[l["id"]] for l in target if l["id"] in batches]
    if batch_ids:
        marks = ",".join("?" for _ in batch_ids)
        auto_events = rows(conn, "SELECT * FROM change_events WHERE decision='auto_applied'"
                                 f" AND batch_id IN ({marks})", tuple(batch_ids))
    else:
        auto_events = []
    auto_events.sort(key=lambda e: (order.get(e["type"], 9), e["id"]))
    applied, failed = 0, []
    for evt in auto_events:
        conn.execute("SAVEPOINT apply_evt")
        try:
            before = apply_event(conn, evt)
            conn.execute("UPDATE change_events SET before_state=?, decided_at=? WHERE id=?",
                         (json.dumps(before, ensure_ascii=False), iso_now(), evt["id"]))
            conn.execute("RELEASE apply_evt")
            applied += 1
        except (SyncError, sqlite3.Error) as e:
            # 单个事件应用失败不应中断整批同步：回滚该事件自身的改动，
            # 降级为待人工确认，并把失败原因写进证据，供变更中心展示。
            msg = f"{type(e).__name__}: {e}"
            try:
                conn.execute("ROLLBACK TO apply_evt")
                conn.execute("RELEASE apply_evt")
            except sqlite3.Error:
                pass
            conn.execute("UPDATE change_events SET decision='pending', evidence=? WHERE id=?",
                         (json.dumps({"error": msg}, ensure_ascii=False), evt["id"]))
            failed.append({"event": evt["id"], "type": evt["type"], "error": msg})
    conn.commit()

    recount(conn)

    summary = {"trigger": trigger, "libraries": [], "applied": applied, "failed": failed}
    for lib in target:
        counts = {}
        for r in rows(conn, "SELECT type, COUNT(*) c FROM change_events WHERE batch_id=?"
                          " GROUP BY type", (batches[lib["id"]],)):
            counts[r["type"]] = r["c"]
        pending = one(conn, "SELECT COUNT(*) c FROM change_events WHERE batch_id=? AND"
                            " decision='pending'", (batches[lib["id"]],))["c"]
        conn.execute("UPDATE sync_batches SET finished_at=?, status='done', counts=? WHERE id=?",
                     (iso_now(), json.dumps(counts, ensure_ascii=False), batches[lib["id"]]))
        conn.execute("UPDATE libraries SET last_sync_at=? WHERE id=?", (iso_now(), lib["id"]))
        summary["libraries"].append({
            "library_id": lib["id"], "key": lib["key"], "name": lib["name"],
            "batch_id": batches[lib["id"]], "counts": counts, "pending": pending,
            "error": scans[lib["id"]]["error"],
            "dirs": len(scans[lib["id"]]["dirs"]), "files": len(scans[lib["id"]]["files"]),
        })
    conn.commit()
    return summary


# ------------------------------------------------------------------ 人工决策
def decide_event(conn, event_id, decision):
    """decision: confirm | ignore | rollback"""
    evt = one(conn, "SELECT * FROM change_events WHERE id=?", (event_id,))
    if not evt:
        raise SyncError("事件不存在")
    now = iso_now()
    if decision == "confirm":
        if evt["decision"] in ("confirmed", "auto_applied"):
            return evt
        if evt["decision"] == "stale":
            raise SyncError("该变更在磁盘上已不成立（已失效），无需确认")
        before = apply_event(conn, evt)
        conn.execute("UPDATE change_events SET decision='confirmed', before_state=?, decided_at=?"
                     " WHERE id=?", (json.dumps(before, ensure_ascii=False), now, event_id))
    elif decision == "ignore":
        conn.execute("UPDATE change_events SET decision='ignored', decided_at=? WHERE id=?",
                     (now, event_id))
        # 记入忽略清单：后续同步遇到同一组变更不再重复提示
        conn.execute("INSERT OR IGNORE INTO ignored_changes(type, old_path, new_path,"
                     " old_library_id, new_library_id, created_at) VALUES (?,?,?,?,?,?)",
                     (evt["type"], evt["old_path"], evt["new_path"], evt["old_library_id"],
                      evt["new_library_id"], now))
    elif decision == "rollback":
        if evt["decision"] in ("auto_applied", "confirmed"):
            rollback_event(conn, evt)
        conn.execute("UPDATE change_events SET decision='rolled_back', decided_at=? WHERE id=?",
                     (now, event_id))
        # 若该变更曾被忽略后又回滚，撤销忽略记录
        conn.execute("DELETE FROM ignored_changes WHERE type=? AND IFNULL(old_path,'')=?"
                     " AND IFNULL(new_path,'')=? AND IFNULL(old_library_id,0)=?"
                     " AND IFNULL(new_library_id,0)=?",
                     (evt["type"], evt["old_path"] or "", evt["new_path"] or "",
                      evt["old_library_id"] or 0, evt["new_library_id"] or 0))
    else:
        raise SyncError("未知操作")
    conn.commit()
    recount(conn)
    return one(conn, "SELECT * FROM change_events WHERE id=?", (event_id,))
