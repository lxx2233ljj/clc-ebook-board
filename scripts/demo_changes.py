#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在演示书库上模拟一次"整批整理"，用于展示目录随动与变更中心。

会真实改动 sample-library 下的目录与文件（改名 / 移动 / 并入 / 跨库移动 / 删除 / 新增 / 修改），
随后调用同步接口，由系统识别变更并分级处置。

用法：
  python3 scripts/demo_changes.py            # 执行变动并触发同步
  python3 scripts/demo_changes.py --revert   # 还原变动并重新同步
"""
import json
import os
import shutil
import sys
import urllib.request

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "sample-library"))
MAIN = os.path.join(BASE, "main")
CS = os.path.join(BASE, "cs")
INBOX = os.path.join(BASE, "inbox")
API = os.environ.get("API_BASE", "http://127.0.0.1:8090")

# (说明, 源, 目标)
MOVES = [
    ("目录改名", f"{MAIN}/I 文学/I2 中国文学/I24 小说",
     f"{MAIN}/I 文学/I2 中国文学/I24 小说（整理后）"),
    ("目录移动", f"{MAIN}/K 历史、地理/K2 中国史/K20 通史",
     f"{MAIN}/K 历史、地理/K2 中国史/K23 封建社会史"),
    ("目录并入已有目录（批量文件移动）",
     f"{MAIN}/T 工业技术/TP 自动化技术、计算机技术/TP31 计算机软件",
     f"{MAIN}/T 工业技术/TP 自动化技术、计算机技术/TP3 计算技术、计算机技术"),
    ("移动且内容变化（同名不同父）", f"{MAIN}/H 语言、文字/H3 常用外国语/H31 英语",
     f"{MAIN}/H 语言、文字/H1 汉语/H31 英语"),
    ("跨库移动目录", f"{CS}/数据库/MySQL",
     f"{MAIN}/T 工业技术/TP 自动化技术、计算机技术/TP39 计算机的应用"),
    ("跨库移动文件", f"{INBOX}/book_001.epub",
     f"{MAIN}/Z 综合性图书/Z1 丛书/Z12 中国丛书/book_001.epub"),
]
EXTRA_IN_MOVED = (f"{MAIN}/H 语言、文字/H1 汉语/H31 英语", "英语语法新编.epub")
NEW_DIR = f"{MAIN}/N 自然科学总论/N9 自然科学普及读物/N91 科普读物/新书速递"
NEW_FILES = ["时间简史（插图版）.epub", "万物简史.epub"]
LOOSE_FILE = f"{MAIN}/随手下载的电子书.epub"
DELETE_DIR = f"{MAIN}/S 农业科学/S3 农学/S31 作物栽培"
DELETE_EMPTY = f"{MAIN}/E 军事/E8 军事技术/E82 军事工程"
MODIFY_FILE = f"{MAIN}/I 文学/I2 中国文学/I26 散文/背影 - 朱自清.txt"


def log(msg):
    print(f"  · {msg}")


def make_epub(path, title):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from gen_sample_library import make_epub as _mk
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _mk(path, title, "佚名")


def apply_changes():
    print("执行目录变动：")
    for note, src, dst in MOVES:
        if not os.path.exists(src):
            log(f"[跳过] {note}：源不存在（可能已执行过）")
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
        log(f"{note}：{os.path.relpath(src, BASE)} → {os.path.relpath(dst, BASE)}")

    d, name = EXTRA_IN_MOVED
    p = os.path.join(d, name)
    if os.path.isdir(d) and not os.path.exists(p):
        make_epub(p, os.path.splitext(name)[0])
        log(f"在已移动目录内新增一本书：{name}（制造“移动 + 内容变化”）")

    if not os.path.isdir(NEW_DIR):
        os.makedirs(NEW_DIR, exist_ok=True)
        for n in NEW_FILES:
            make_epub(os.path.join(NEW_DIR, n), os.path.splitext(n)[0])
        log(f"新增目录与 {len(NEW_FILES)} 本新书：{os.path.relpath(NEW_DIR, BASE)}")

    if not os.path.exists(LOOSE_FILE):
        make_epub(LOOSE_FILE, "随手下载的电子书")
        log("在主库根目录放入散落文件（演示未分类兜底）")

    if os.path.isdir(DELETE_DIR):
        shutil.rmtree(DELETE_DIR)
        log(f"删除有书的目录：{os.path.relpath(DELETE_DIR, BASE)}（演示已丢失）")
    if os.path.isdir(DELETE_EMPTY):
        shutil.rmtree(DELETE_EMPTY)
        log(f"删除空目录：{os.path.relpath(DELETE_EMPTY, BASE)}")

    if os.path.exists(MODIFY_FILE):
        with open(MODIFY_FILE, "a", encoding="utf-8") as f:
            f.write("\n（追加内容，模拟文件被修改）\n")
        log(f"修改文件内容：{os.path.relpath(MODIFY_FILE, BASE)}")


def revert_changes():
    print("还原目录变动：")
    for note, src, dst in reversed(MOVES):
        if os.path.exists(dst) and not os.path.exists(src):
            os.makedirs(os.path.dirname(src), exist_ok=True)
            shutil.move(dst, src)
            log(f"还原{note}：{os.path.relpath(dst, BASE)} → {os.path.relpath(src, BASE)}")
    d, name = EXTRA_IN_MOVED
    p = os.path.join(d, name)
    if os.path.exists(p):
        os.remove(p)
        log("移除演示新增书籍")
    if os.path.isdir(NEW_DIR):
        shutil.rmtree(NEW_DIR)
        log("移除新增目录")
    if os.path.exists(LOOSE_FILE):
        os.remove(LOOSE_FILE)
        log("移除散落文件")
    for dd in (DELETE_DIR, DELETE_EMPTY):
        if not os.path.isdir(dd):
            os.makedirs(dd, exist_ok=True)
            log(f"重建被删目录：{os.path.relpath(dd, BASE)}")
    if os.path.exists(MODIFY_FILE):
        with open(MODIFY_FILE, "r", encoding="utf-8") as f:
            content = f.read().replace("\n（追加内容，模拟文件被修改）\n", "")
        with open(MODIFY_FILE, "w", encoding="utf-8") as f:
            f.write(content)
        log("还原被修改的文件")


def sync():
    print("触发全库同步：")
    req = urllib.request.Request(f"{API}/api/sync", data=b"{}",
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=300) as r:
        data = json.loads(r.read().decode("utf-8"))
    if not data.get("ok"):
        print("  同步未执行：", data.get("message"))
        return
    s = data["summary"]
    print(f"  自动应用 {s['applied']} 条")
    for lib in s["libraries"]:
        print(f"  · {lib['name']}：{lib['counts'] or '无变更'}，待确认 {lib['pending']} 条")


if __name__ == "__main__":
    if "--revert" in sys.argv:
        revert_changes()
    else:
        apply_changes()
    sync()
