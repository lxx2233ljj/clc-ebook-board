# -*- coding: utf-8 -*-
"""SQLite 连接与表结构。"""
import os
import sqlite3

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS libraries(
  id INTEGER PRIMARY KEY,
  key TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  root_path TEXT NOT NULL,
  color TEXT DEFAULT '#7cb9a8',
  sort_order INTEGER DEFAULT 0,
  sync_interval INTEGER DEFAULT 15,
  last_sync_at TEXT,
  book_count INTEGER DEFAULT 0,
  created_at TEXT
);

CREATE TABLE IF NOT EXISTS categories(
  id INTEGER PRIMARY KEY,
  uid TEXT UNIQUE NOT NULL,
  library_id INTEGER NOT NULL,
  parent_id INTEGER,
  name TEXT NOT NULL,
  display_name TEXT,
  rel_path TEXT NOT NULL,
  depth INTEGER DEFAULT 0,
  fingerprint TEXT,
  clc_code TEXT,
  is_virtual INTEGER DEFAULT 0,
  sort_order INTEGER DEFAULT 0,
  book_count INTEGER DEFAULT 0,
  status TEXT DEFAULT 'active',
  last_seen_at TEXT,
  missing_since TEXT,
  UNIQUE(library_id, rel_path)
);
CREATE INDEX IF NOT EXISTS idx_cat_lib ON categories(library_id, status);
CREATE INDEX IF NOT EXISTS idx_cat_fp ON categories(fingerprint);

CREATE TABLE IF NOT EXISTS books(
  id INTEGER PRIMARY KEY,
  uid TEXT UNIQUE NOT NULL,
  library_id INTEGER NOT NULL,
  category_id INTEGER,
  folder_rel_path TEXT,
  stem TEXT,
  title TEXT,
  subtitle TEXT,
  authors_text TEXT,
  isbn TEXT,
  publisher TEXT,
  pub_year INTEGER,
  language TEXT,
  summary TEXT,
  cover_color TEXT,
  cover_path TEXT,
  cover_source TEXT,
  has_cover INTEGER DEFAULT 0,
  primary_format TEXT,
  series TEXT,
  meta_status TEXT DEFAULT 'pending',
  meta_source TEXT,
  meta_checked_at TEXT,
  status TEXT DEFAULT 'active',
  missing_since TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_book_lib ON books(library_id, status);
CREATE INDEX IF NOT EXISTS idx_book_cat ON books(category_id);

CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY,
  book_id INTEGER,
  library_id INTEGER NOT NULL,
  rel_path TEXT NOT NULL,
  dir_rel TEXT,
  format TEXT,
  size_bytes INTEGER,
  quick_hash TEXT,
  mtime REAL,
  is_primary INTEGER DEFAULT 0,
  status TEXT DEFAULT 'active',
  missing_since TEXT,
  UNIQUE(library_id, rel_path)
);
CREATE INDEX IF NOT EXISTS idx_file_book ON files(book_id);
CREATE INDEX IF NOT EXISTS idx_file_hash ON files(quick_hash);

CREATE TABLE IF NOT EXISTS authors(
  id INTEGER PRIMARY KEY,
  name TEXT UNIQUE NOT NULL,
  book_count INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS book_authors(
  book_id INTEGER NOT NULL,
  author_id INTEGER NOT NULL,
  sort_order INTEGER DEFAULT 0,
  PRIMARY KEY(book_id, author_id)
);
CREATE TABLE IF NOT EXISTS tags(
  id INTEGER PRIMARY KEY,
  name TEXT UNIQUE NOT NULL,
  color TEXT,
  type TEXT DEFAULT 'manual',
  book_count INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS book_tags(
  book_id INTEGER NOT NULL,
  tag_id INTEGER NOT NULL,
  PRIMARY KEY(book_id, tag_id)
);

CREATE TABLE IF NOT EXISTS sync_batches(
  id INTEGER PRIMARY KEY,
  library_id INTEGER,
  trigger TEXT,
  started_at TEXT,
  finished_at TEXT,
  status TEXT DEFAULT 'running',
  counts TEXT,
  note TEXT
);

CREATE TABLE IF NOT EXISTS change_events(
  id INTEGER PRIMARY KEY,
  batch_id INTEGER,
  library_id INTEGER,
  type TEXT,
  old_path TEXT,
  new_path TEXT,
  old_library_id INTEGER,
  new_library_id INTEGER,
  affected_books INTEGER DEFAULT 0,
  confidence REAL DEFAULT 0,
  evidence TEXT,
  decision TEXT DEFAULT 'pending',
  plan TEXT,
  before_state TEXT,
  detected_at TEXT,
  decided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_evt_batch ON change_events(batch_id);
CREATE INDEX IF NOT EXISTS idx_evt_decision ON change_events(decision);

CREATE TABLE IF NOT EXISTS meta_cache(
  key TEXT PRIMARY KEY,
  payload TEXT,
  source TEXT,
  fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS settings(
  key TEXT PRIMARY KEY,
  value TEXT
);

-- 被用户"忽略"的变更：后续同步不再重复提示同一组变更
CREATE TABLE IF NOT EXISTS ignored_changes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT NOT NULL,
  old_path TEXT,
  new_path TEXT,
  old_library_id INTEGER,
  new_library_id INTEGER,
  created_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ignored_key ON ignored_changes(
  type, IFNULL(old_path,''), IFNULL(new_path,''), IFNULL(old_library_id,0), IFNULL(new_library_id,0));

-- 内置转换任务（calibre ebook-convert）
CREATE TABLE IF NOT EXISTS convert_jobs(
  id INTEGER PRIMARY KEY,
  book_id INTEGER,
  file_id INTEGER,
  library_id INTEGER,
  title TEXT,
  source_format TEXT,
  target TEXT,
  status TEXT DEFAULT 'queued',
  message TEXT,
  out_path TEXT,
  out_size INTEGER,
  engine TEXT,
  created_at TEXT,
  finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_conv_status ON convert_jobs(status);
"""

# 老库升级：新增列（ALTER TABLE 幂等处理）
BOOK_COLUMNS = [
    ("cover_path", "TEXT"),
    ("cover_source", "TEXT"),
    ("has_cover", "INTEGER DEFAULT 0"),
    ("meta_checked_at", "TEXT"),
]


def get_conn():
    os.makedirs(config.DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db():
    conn = get_conn()
    try:
        conn.executescript(SCHEMA)
        migrate(conn)
        conn.commit()
    finally:
        conn.close()


def migrate(conn):
    """给早于本版本创建的库补列，重复执行安全。"""
    have = {r["name"] for r in conn.execute("PRAGMA table_info(books)").fetchall()}
    for name, decl in BOOK_COLUMNS:
        if name not in have:
            conn.execute(f"ALTER TABLE books ADD COLUMN {name} {decl}")


def rows(conn, sql, params=()):
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def one(conn, sql, params=()):
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None
