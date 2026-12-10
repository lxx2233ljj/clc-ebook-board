# -*- coding: utf-8 -*-
"""电子书格式转换：直接用 calibre 的 ebook-convert，不自己实现转换逻辑。

任务落库到 convert_jobs，后台单线程顺序执行，前端轮询状态后下载产物。
没装 calibre 时接口如实返回不可用，并给出安装命令。
"""
import os
import re
import shutil
import subprocess
import threading
from datetime import datetime

from . import config, db

_LOCK = threading.Lock()
_PUMPING = False

INSTALL_HINT = "Ubuntu/Debian: sudo apt-get install -y calibre ｜ macOS: brew install --cask calibre"


def available():
    cal = config.find_calibre()
    return {
        "ok": bool(cal.get("ok")),
        "engine": "calibre ebook-convert",
        "version": cal.get("version") or "",
        "bin_dir": cal.get("bin_dir") or "",
        "targets": config.CONVERT_TARGETS,
        "install_hint": INSTALL_HINT,
        "convert_dir": config.convert_dir(),
    }


def _safe(name, fallback="book"):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", name or "").strip()
    s = re.sub(r"\s+", " ", s)
    return (s[:80] or fallback)


def _source_file(conn, book_id, file_id=None):
    if file_id:
        f = db.one(conn, "SELECT * FROM files WHERE id=? AND status='active'", (file_id,))
        if f:
            return f
    fs = db.rows(conn, "SELECT * FROM files WHERE book_id=? AND status='active'", (book_id,))
    if not fs:
        return None
    order = {fmt: i for i, fmt in enumerate(config.FORMAT_PRIORITY)}
    fs.sort(key=lambda x: (order.get((x.get("format") or "").lower(), 99),
                           -(x.get("size_bytes") or 0)))
    # 优先拿能被 calibre 读的格式
    for f in fs:
        if (f.get("format") or "").lower() in ("epub", "pdf", "mobi", "azw3", "docx", "txt", "html", "rtf"):
            return f
    return fs[0]


def _physical(conn, f):
    lib = db.one(conn, "SELECT * FROM libraries WHERE id=?", (f["library_id"],))
    if not lib:
        return None
    p = os.path.realpath(os.path.join(lib["root_path"], f["rel_path"]))
    return p if os.path.exists(p) else None


def enqueue(book_id, target="epub", file_id=None, library_id=None):
    info = available()
    if not info["ok"]:
        return {"ok": False, "message": "未检测到 calibre，无法转换", "hint": INSTALL_HINT}
    target = (target or "").lower().lstrip(".")
    if target not in config.CONVERT_TARGETS:
        return {"ok": False, "message": f"不支持的目标格式：{target}"}

    conn = db.get_conn()
    try:
        book = db.one(conn, "SELECT * FROM books WHERE id=?", (book_id,))
        if not book:
            return {"ok": False, "message": "图书不存在"}
        f = _source_file(conn, book_id, file_id)
        if not f:
            return {"ok": False, "message": "这本书没有可转换的文件"}
        src_fmt = (f.get("format") or "").lower()
        if src_fmt == target:
            return {"ok": False, "message": f"源文件已经是 {target.upper()} 格式"}
        src = _physical(conn, f)
        if not src:
            return {"ok": False, "message": "物理文件不存在，无法转换"}
        now = datetime.now().isoformat(timespec="seconds")
        cur = conn.execute(
            "INSERT INTO convert_jobs(book_id, file_id, library_id, title, source_format, target,"
            " status, message, engine, created_at) VALUES (?,?,?,?,?,?,'queued',?,?,?)",
            (book_id, f["id"], book["library_id"], book.get("title") or book.get("stem"),
             src_fmt, target, "排队中", f"calibre {info.get('version') or ''}".strip(), now))
        conn.commit()
        job_id = cur.lastrowid
    finally:
        conn.close()
    _pump()
    return {"ok": True, "job_id": job_id, "queued": True}


def _pump():
    """拉起后台执行线程（同一时刻只有一个）。"""
    global _PUMPING
    with _LOCK:
        if _PUMPING:
            return
        _PUMPING = True
    threading.Thread(target=_run_loop, daemon=True).start()


def _run_loop():
    global _PUMPING
    try:
        while True:
            conn = db.get_conn()
            try:
                job = db.one(conn, "SELECT * FROM convert_jobs WHERE status='queued'"
                                    " ORDER BY id LIMIT 1")
                if not job:
                    break
                conn.execute("UPDATE convert_jobs SET status='running', message=? WHERE id=?",
                             ("转换中", job["id"]))
                conn.commit()
                f = db.one(conn, "SELECT * FROM files WHERE id=?", (job["file_id"],))
                src = _physical(conn, f) if f else None
                out_dir = os.path.join(config.convert_dir(), str(job["book_id"]))
                os.makedirs(out_dir, exist_ok=True)
                out = os.path.join(out_dir, f"{_safe(job['title'])}.{job['target']}")
            finally:
                conn.close()

            if not src:
                _finish(job["id"], "failed", "源文件不存在")
                continue
            cal = config.find_calibre()
            if not cal.get("ok"):
                _finish(job["id"], "failed", "calibre 已不可用")
                continue
            cmd = [cal["convert"], src, out]
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=600,
                                   env=config.calibre_env())
                tail = (p.stderr or p.stdout or "").strip().splitlines()
                if p.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
                    _finish(job["id"], "done", "转换完成", out)
                else:
                    _finish(job["id"], "failed",
                            (tail[-1] if tail else f"ebook-convert 退出码 {p.returncode}")[:300])
            except subprocess.TimeoutExpired:
                _finish(job["id"], "failed", "转换超时（10 分钟）")
            except (OSError, subprocess.SubprocessError) as e:
                _finish(job["id"], "failed", f"{type(e).__name__}: {e}")
    finally:
        with _LOCK:
            _PUMPING = False


def _finish(job_id, status, message, out_path=None):
    conn = db.get_conn()
    try:
        size = os.path.getsize(out_path) if out_path and os.path.exists(out_path) else None
        conn.execute("UPDATE convert_jobs SET status=?, message=?, out_path=?, out_size=?,"
                     " finished_at=? WHERE id=?",
                     (status, message, out_path, size,
                      datetime.now().isoformat(timespec="seconds"), job_id))
        conn.commit()
    finally:
        conn.close()


def list_jobs(book_id=None, limit=50):
    conn = db.get_conn()
    try:
        sql = ("SELECT j.*, b.title book_title, b.cover_color FROM convert_jobs j"
               " LEFT JOIN books b ON b.id=j.book_id WHERE 1=1")
        params = []
        if book_id:
            sql += " AND j.book_id=?"
            params.append(book_id)
        sql += " ORDER BY j.id DESC LIMIT ?"
        params.append(limit)
        items = db.rows(conn, sql, params)
        for j in items:
            if j.get("out_path"):
                j["file_name"] = os.path.basename(j["out_path"])
        return items
    finally:
        conn.close()


def get_job(job_id):
    conn = db.get_conn()
    try:
        return db.one(conn, "SELECT * FROM convert_jobs WHERE id=?", (job_id,))
    finally:
        conn.close()


def remove_job(job_id, delete_file=True):
    conn = db.get_conn()
    try:
        j = db.one(conn, "SELECT * FROM convert_jobs WHERE id=?", (job_id,))
        if not j:
            return False
        if delete_file and j.get("out_path") and os.path.exists(j["out_path"]):
            try:
                os.remove(j["out_path"])
            except OSError:
                pass
        conn.execute("DELETE FROM convert_jobs WHERE id=?", (job_id,))
        conn.commit()
        return True
    finally:
        conn.close()


def write_meta(path, fields):
    """用 calibre ebook-meta 把元数据写回文件本体（批量编辑里可选）。"""
    cal = config.find_calibre()
    if not cal.get("ok") or not cal.get("meta") or not os.path.exists(path):
        return {"ok": False, "message": "calibre ebook-meta 不可用"}
    cmd = [cal["meta"], path]
    if fields.get("title"):
        cmd += ["--title", fields["title"]]
    if fields.get("authors"):
        cmd += ["--authors", fields["authors"]]
    if fields.get("publisher"):
        cmd += ["--publisher", fields["publisher"]]
    if fields.get("pub_year"):
        cmd += ["--pubdate", f"{int(fields['pub_year'])}-01-01"]
    if fields.get("isbn"):
        cmd += ["--isbn", fields["isbn"]]
    if fields.get("summary"):
        cmd += ["--comments", fields["summary"]]
    if fields.get("language"):
        cmd += ["--language", fields["language"]]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                           env=config.calibre_env())
        if p.returncode == 0:
            return {"ok": True}
        tail = (p.stderr or p.stdout or "").strip().splitlines()
        return {"ok": False, "message": (tail[-1] if tail else "写入失败")[:200]}
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "message": f"{type(e).__name__}: {e}"}


def cleanup_tmp():
    tmp = os.path.join(config.convert_dir(), ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
