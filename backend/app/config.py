# -*- coding: utf-8 -*-
"""全局配置与书库配置加载。"""
import json
import os

import yaml

APP_DIR = os.path.dirname(os.path.abspath(__file__))          # backend/app
BACKEND_DIR = os.path.dirname(APP_DIR)                        # backend
ROOT_DIR = os.path.dirname(BACKEND_DIR)                       # 工程根目录

DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(ROOT_DIR, "data")
CONFIG_PATH = os.environ.get("CONFIG_PATH") or os.path.join(DATA_DIR, "libraries.yml")
SEED_PATH = os.path.join(DATA_DIR, "seed_metadata.json")
DB_PATH = os.path.join(DATA_DIR, "library.db")
FRONTEND_DIR = os.environ.get("FRONTEND_DIR") or os.path.join(ROOT_DIR, "frontend")

AUTO_APPLY_THRESHOLD = float(os.environ.get("AUTO_APPLY_THRESHOLD", "0.95"))
MATCH_THRESHOLD = float(os.environ.get("MATCH_THRESHOLD", "0.90"))
ENABLE_ONLINE_FETCH = os.environ.get("ENABLE_ONLINE_FETCH", "1") == "1"

BOOK_EXTS = {"epub", "pdf", "txt", "mobi", "azw3", "djvu", "chm", "doc", "docx"}
FORMAT_PRIORITY = ["epub", "pdf", "mobi", "azw3", "djvu", "txt", "chm", "doc", "docx"]


def load_config():
    """读取 libraries.yml（不存在时返回空书库列表）。"""
    if not os.path.exists(CONFIG_PATH):
        return {"libraries": []}
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    cfg.setdefault("libraries", [])
    for lib in cfg["libraries"]:
        lib.setdefault("rules", {})
        lib.setdefault("sync_interval", 15)
        lib.setdefault("color", "#409EFF")
        # 相对路径按工程根目录解析：仓库克隆下来直接就能跑演示书库，
        # 容器部署时用绝对挂载路径（如 /libraries/main）不受影响。
        p = lib.get("path") or ""
        if p and not os.path.isabs(p):
            lib["path"] = os.path.normpath(os.path.join(ROOT_DIR, p))
    return cfg


def load_seed():
    if not os.path.exists(SEED_PATH):
        return {}
    with open(SEED_PATH, "r", encoding="utf-8") as f:
        return json.load(f)
