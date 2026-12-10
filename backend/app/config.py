# -*- coding: utf-8 -*-
"""全局配置、书库配置与运行期设置的读写。"""
import json
import os
import shutil

import yaml

APP_DIR = os.path.dirname(os.path.abspath(__file__))          # backend/app
BACKEND_DIR = os.path.dirname(APP_DIR)                        # backend
ROOT_DIR = os.path.dirname(BACKEND_DIR)                       # 工程根目录

DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(ROOT_DIR, "data")
CONFIG_PATH = os.environ.get("CONFIG_PATH") or os.path.join(DATA_DIR, "libraries.yml")
SEED_PATH = os.path.join(DATA_DIR, "seed_metadata.json")
DB_PATH = os.path.join(DATA_DIR, "library.db")
FRONTEND_DIR = os.environ.get("FRONTEND_DIR") or os.path.join(ROOT_DIR, "frontend")
SETTINGS_PATH = os.environ.get("SETTINGS_PATH") or os.path.join(DATA_DIR, "settings.json")

AUTO_APPLY_THRESHOLD = float(os.environ.get("AUTO_APPLY_THRESHOLD", "0.95"))
MATCH_THRESHOLD = float(os.environ.get("MATCH_THRESHOLD", "0.90"))
ENABLE_ONLINE_FETCH = os.environ.get("ENABLE_ONLINE_FETCH", "1") == "1"

BOOK_EXTS = {"epub", "pdf", "txt", "mobi", "azw3", "djvu", "chm", "doc", "docx"}
FORMAT_PRIORITY = ["epub", "pdf", "mobi", "azw3", "djvu", "txt", "chm", "doc", "docx"]

# 书库里允许被转换为哪些格式（calibre 支持的目标格式子集）
CONVERT_TARGETS = ["epub", "mobi", "azw3", "pdf", "txt", "docx", "fb2", "rtf", "htmlz"]

# 吉卜力配色偏好，新建书库时按顺序取色
LIB_COLORS = ["#7cb9a8", "#e8a87c", "#85cdca", "#c38d94", "#b8a7d9", "#dfc57b"]

DEFAULT_SETTINGS = {
    "auto_extract_on_sync": True,     # 同步后自动补封面/元数据
    "auto_extract_covers": True,      # 提取时一并抽封面
    "prefer_embedded": True,          # 优先读电子书内嵌元数据（而非文件名）
    "online_fetch": ENABLE_ONLINE_FETCH,
    "calibre_bin": "",                # 留空则自动在 PATH 中查找
    "convert_dir": "",                # 留空则用 data/converted
    "default_convert_target": "epub",
}


# ------------------------------------------------------------------ 书库配置
def _resolve_path(p):
    """相对路径按工程根目录解析；绝对路径原样返回。"""
    p = (p or "").strip()
    if not p:
        return ""
    if not os.path.isabs(p):
        p = os.path.normpath(os.path.join(ROOT_DIR, p))
    return os.path.normpath(os.path.expanduser(p))


def load_config():
    """读取 libraries.yml（不存在时返回空书库列表）。"""
    if not os.path.exists(CONFIG_PATH):
        return {"libraries": [], "auto_apply_threshold": AUTO_APPLY_THRESHOLD,
                "match_threshold": MATCH_THRESHOLD}
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    cfg.setdefault("libraries", [])
    cfg.setdefault("auto_apply_threshold", AUTO_APPLY_THRESHOLD)
    cfg.setdefault("match_threshold", MATCH_THRESHOLD)
    for lib in cfg["libraries"]:
        lib.setdefault("rules", {})
        lib.setdefault("sync_interval", 15)
        lib.setdefault("color", "#7cb9a8")
        # 相对路径按工程根目录解析：仓库克隆下来直接就能跑演示书库，
        # 容器部署时用绝对挂载路径（如 /libraries/main）不受影响。
        lib["path"] = _resolve_path(lib.get("path"))
        lib["raw_path"] = lib.get("path")
    return cfg


def load_config_raw():
    """读取未做路径解析的原始配置，用于回写文件（保留用户写的相对路径）。"""
    if not os.path.exists(CONFIG_PATH):
        return {"libraries": []}
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    cfg.setdefault("libraries", [])
    return cfg


def save_config(cfg):
    """把配置写回 libraries.yml，保留注释块之外的结构。"""
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    out = {
        "auto_apply_threshold": cfg.get("auto_apply_threshold", AUTO_APPLY_THRESHOLD),
        "match_threshold": cfg.get("match_threshold", MATCH_THRESHOLD),
        "libraries": [],
    }
    for lib in cfg.get("libraries", []):
        item = {
            "key": lib.get("key"),
            "name": lib.get("name"),
            "path": lib.get("raw_path") or lib.get("path"),
            "color": lib.get("color") or "#7cb9a8",
            "sync_interval": lib.get("sync_interval", 15),
            "rules": lib.get("rules") or {},
        }
        out["libraries"].append(item)
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("# 书库清单与库级解析规则（由「设置」页面维护，可手工编辑）\n")
        f.write("# path 支持相对工程根目录的路径，也支持 /libraries/main 这类绝对路径\n")
        yaml.safe_dump(out, f, allow_unicode=True, sort_keys=False, default_flow_style=False)
    os.replace(tmp, CONFIG_PATH)
    return out


# ------------------------------------------------------------------ 运行期设置
def load_settings():
    """读取 data/settings.json，缺失项用默认值补齐。"""
    st = dict(DEFAULT_SETTINGS)
    if os.path.exists(SETTINGS_PATH):
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f) or {}
            if isinstance(saved, dict):
                st.update({k: v for k, v in saved.items() if k in DEFAULT_SETTINGS})
        except (OSError, ValueError):
            pass
    return st


def save_settings(patch):
    """局部更新设置并落盘。"""
    st = load_settings()
    for k, v in (patch or {}).items():
        if k in DEFAULT_SETTINGS:
            st[k] = v
    os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
    tmp = SETTINGS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SETTINGS_PATH)
    return st


# ------------------------------------------------------------------ 目录约定
def covers_dir():
    d = os.path.join(DATA_DIR, "covers")
    os.makedirs(d, exist_ok=True)
    return d


def convert_dir():
    st = load_settings()
    d = st.get("convert_dir") or os.path.join(DATA_DIR, "converted")
    d = _resolve_path(d)
    os.makedirs(d, exist_ok=True)
    return d


def find_calibre():
    """定位 calibre 命令行工具，返回 {'ok','bin_dir','convert','meta','version'}。"""
    st = load_settings()
    hint = (st.get("calibre_bin") or os.environ.get("CALIBRE_BIN") or "").strip()
    candidates = []
    if hint:
        if os.path.isdir(hint):
            candidates.append(os.path.join(hint, "ebook-convert"))
        else:
            candidates.append(hint)
    found = shutil.which("ebook-convert")
    if found:
        candidates.append(found)
    for extra in ("/usr/bin/ebook-convert", "/usr/local/bin/ebook-convert",
                  "/opt/calibre/ebook-convert", "/Applications/calibre.app/Contents/MacOS/ebook-convert"):
        candidates.append(extra)
    for c in candidates:
        if c and os.path.exists(c) and os.access(c, os.X_OK):
            bin_dir = os.path.dirname(c)
            meta = os.path.join(bin_dir, "ebook-meta")
            return {"ok": True, "bin_dir": bin_dir, "convert": c,
                    "meta": meta if os.path.exists(meta) else "",
                    "version": _calibre_version(c), "hint": hint}
    return {"ok": False, "bin_dir": "", "convert": "", "meta": "", "version": "",
            "hint": hint}


def calibre_env():
    """给 calibre 子进程准备环境变量。

    calibre 是系统 python 脚本，若机器上另有 pip 装的高版本 lxml（libxml2 版本与
    calibre 的 html5-parser 不一致），ebook-convert 会直接报版本冲突。把发行版
    的 dist-packages 放到 PYTHONPATH 前面，让它优先用系统自带的 lxml。
    """
    env = os.environ.copy()
    for d in ("/usr/lib/python3/dist-packages", "/usr/lib/python3.10/dist-packages",
              "/usr/lib/python3.11/dist-packages"):
        if os.path.isdir(os.path.join(d, "lxml")):
            parts = [p for p in (env.get("PYTHONPATH") or "").split(":") if p]
            if d not in parts:
                env["PYTHONPATH"] = ":".join([d] + parts)
            break
    return env


def _calibre_version(convert_path):
    import subprocess
    try:
        out = subprocess.run([convert_path, "--version"], capture_output=True,
                             timeout=20, text=True, env=calibre_env())
        return (out.stdout or out.stderr or "").strip().splitlines()[0][:40] if (out.stdout or out.stderr) else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def load_seed():
    if not os.path.exists(SEED_PATH):
        return {}
    with open(SEED_PATH, "r", encoding="utf-8") as f:
        return json.load(f)
