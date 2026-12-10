# -*- coding: utf-8 -*-
"""文件与目录指纹，用于变更识别（改名 / 移动 / 跨库移动）。"""
import hashlib
import os

QUICK_HASH_LIMIT = 1 << 20  # 1MB


def file_quick_hash(path, size=None):
    """快速指纹：文件大小 + 前 1MB 内容的 sha1。"""
    if size is None:
        size = os.path.getsize(path)
    h = hashlib.sha1()
    h.update(str(size).encode())
    try:
        with open(path, "rb") as f:
            h.update(f.read(QUICK_HASH_LIMIT))
    except OSError:
        return None
    return h.hexdigest()


def dir_fingerprint(entries):
    """目录指纹：子树内全部文件的 (相对路径, 大小, 快速指纹) 排序后求 hash。

    不含 mtime，因此目录被改名/移动后指纹保持不变；内容变化时指纹改变，
    此时回退到集合相似度匹配。
    """
    h = hashlib.sha1()
    for rel, size, qh in sorted(entries):
        h.update(f"{rel}|{size}|{qh}\n".encode("utf-8", "replace"))
    return h.hexdigest()


def jaccard(a, b):
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def clc_code_of(name):
    """从目录名中提取中图法类号（如 I、TP、I24、K811.1），提取不到返回空串。"""
    import re
    m = re.match(r"^([A-Z]{1,2}\d{0,3}(?:\.\d+)?)(?=\s|$)", name.strip())
    return m.group(1) if m else ""
