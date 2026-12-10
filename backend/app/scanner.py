# -*- coding: utf-8 -*-
"""目录扫描：按各库自己的规则遍历，产出目录节点与文件清单。

分类树完全沿用各库的实际子文件夹层级；库级规则（层级上限、忽略目录、
是否把顶层目录当分类、散落文件策略）在这里吸收，不改动物理目录。
"""
import os

from . import config
from .fingerprint import clc_code_of, dir_fingerprint, file_quick_hash

UNCATEGORIZED = "__uncategorized__"


def _eff_dir(rel_dir, treat_root, limit):
    """把真实目录映射到生效分类节点（超深目录折叠到上层）。"""
    if not rel_dir:
        return ""
    if not treat_root:
        return ""
    depth = rel_dir.count("/") + 1
    if depth > limit:
        return "/".join(rel_dir.split("/")[:limit])
    return rel_dir


def scan_library(lib):
    """扫描一个书库。

    返回 {'dirs': {rel_path: info}, 'files': {rel_path: info}, 'error': None|str}
    dirs[rel] = {name, parent, depth, fingerprint, hashes, file_count, clc_code, is_virtual}
    files[rel] = {real_dir, dir, name, ext, size, mtime, quick_hash}
    """
    root = lib["path"]
    rules = lib.get("rules") or {}
    max_depth = int(rules.get("max_depth") or 8)
    flatten_below = int(rules.get("flatten_below") or 0)
    limit = min(max_depth, flatten_below) if flatten_below else max_depth
    treat_root = bool(rules.get("treat_root_as_category", True))
    ignore = set(rules.get("ignore_dirs") or [])
    loose_policy = rules.get("loose_files_policy", "uncategorized")

    dirs = {"": {"name": lib["name"], "parent": None, "depth": 0, "is_virtual": 0,
                 "clc_code": "", "files": []}}
    files = {}
    if not os.path.isdir(root):
        return {"dirs": dirs, "files": files, "error": f"路径不可达：{root}"}

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in ignore and not d.startswith("."))
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
        depth = 0 if rel_dir == "" else rel_dir.count("/") + 1

        if rel_dir and treat_root and depth <= limit:
            parent = rel_dir.rsplit("/", 1)[0] if "/" in rel_dir else ""
            dirs.setdefault(rel_dir, {
                "name": rel_dir.rsplit("/", 1)[-1],
                "parent": parent,
                "depth": depth,
                "is_virtual": 0,
                "clc_code": clc_code_of(rel_dir.rsplit("/", 1)[-1]),
                "files": [],
            })

        eff = _eff_dir(rel_dir, treat_root, limit)
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            ext = os.path.splitext(fn)[1].lower().lstrip(".")
            if ext not in config.BOOK_EXTS:
                continue
            full = os.path.join(dirpath, fn)
            try:
                st = os.stat(full)
            except OSError:
                continue
            rel_file = f"{rel_dir}/{fn}" if rel_dir else fn
            files[rel_file] = {
                "real_dir": rel_dir,
                "dir": eff,
                "name": fn,
                "ext": ext,
                "size": st.st_size,
                "mtime": st.st_mtime,
                "quick_hash": file_quick_hash(full, st.st_size),
            }

    # 散落在库根目录的文件
    if loose_policy == "uncategorized":
        loose = [r for r, f in files.items() if f["dir"] == ""]
        if loose:
            dirs[UNCATEGORIZED] = {"name": "未分类", "parent": "", "depth": 1,
                                   "is_virtual": 1, "clc_code": "", "files": []}
            for r in loose:
                files[r]["dir"] = UNCATEGORIZED

    # 每个节点聚合其子树内的文件（按真实路径，保证移动后指纹稳定）
    for rel, info in dirs.items():
        prefix = (rel + "/") if rel else ""
        sub = []
        for frel, finfo in files.items():
            rd = finfo["real_dir"]
            if rel == UNCATEGORIZED:
                if rd == "":
                    sub.append((frel, finfo["size"], finfo["quick_hash"]))
            elif rd == rel or rd.startswith(prefix):
                sub.append((frel[len(prefix):] if prefix else frel, finfo["size"], finfo["quick_hash"]))
        info["files"] = sub
        info["file_count"] = len(sub)
        info["fingerprint"] = dir_fingerprint(sub)
        info["hashes"] = {x[2] for x in sub if x[2]}

    return {"dirs": dirs, "files": files, "error": None}
