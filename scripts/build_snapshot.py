#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把正在运行的看板打包成一个可离线打开的单文件静态快照（只读）。

用途：演示实例跑在云主机内网端口上，外部无法直接访问；
快照把当前数据（书库、目录树、图书、统计、变更、整理建议）全部内嵌进一个 HTML，
双击即可浏览，交互与真实系统一致，但写操作（同步 / 编辑 / 下载）不可用。

用法：
  python3 scripts/build_snapshot.py                     # 默认读取 http://127.0.0.1:8090
  API_BASE=http://127.0.0.1:8090 python3 scripts/build_snapshot.py
输出：dist/电子书看板_静态快照.html
"""
import datetime
import json
import os
import re
import urllib.parse
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
API = os.environ.get("API_BASE", "http://127.0.0.1:8090").rstrip("/")
OUT_DIR = os.path.join(ROOT, "dist")
OUT = os.path.join(OUT_DIR, "电子书看板_静态快照.html")


def get(path):
    with urllib.request.urlopen(API + path, timeout=120) as r:
        return json.loads(r.read().decode("utf-8"))


def collect():
    snap = {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "api_base": API,
        "health": get("/api/health"),
        "config": get("/api/config"),
        "libraries": get("/api/libraries"),
        "tree": {}, "facets": {}, "stats": {}, "issues": {}, "changes": {},
        "books": {}, "details": {},
    }
    for lib in snap["libraries"]:
        lid = lib["id"]
        snap["tree"][str(lid)] = get(f"/api/tree?library_id={lid}")
        snap["facets"][str(lid)] = get(f"/api/facets?library_id={lid}")
        snap["stats"][str(lid)] = get(f"/api/stats?library_id={lid}")
        snap["issues"][str(lid)] = get(f"/api/issues?library_id={lid}")
        snap["changes"][str(lid)] = get(f"/api/changes?library_id={lid}&limit=2000")

        items, page = [], 1
        while True:
            r = get(f"/api/books?library_id={lid}&status=all&page_size=500&page={page}")
            items.extend(r["items"])
            if not r["items"] or len(items) >= r["total"]:
                break
            page += 1
        snap["books"][str(lid)] = items
        for b in items:
            snap["details"][str(b["id"])] = get(f"/api/books/{b['id']}")
    return snap


SHIM = r"""
/* ===== 静态快照数据层：拦截 fetch，全部数据来自内嵌快照 ===== */
(function () {
  const SNAP = window.__SNAP__;
  const json = (data, status) => new Response(JSON.stringify(data), {
    status: status || 200, headers: {'Content-Type': 'application/json'}});

  /* 目录树扁平化：id -> 节点，用于按目录筛选 */
  const catById = {};
  const walk = (nodes) => (nodes || []).forEach(n => { catById[n.id] = n; walk(n.children); });
  Object.values(SNAP.tree).forEach(t => walk(t.roots));

  /* 每本书的作者、标签索引（作者筛选按姓名、标签筛选按名称） */
  const authorsOf = {}, tagsOf = {};
  Object.entries(SNAP.details).forEach(([id, d]) => {
    authorsOf[id] = (d.authors || []).map(a => a.name);
    tagsOf[id] = (d.tags || []).map(t => t.name);
  });

  const matchCategory = (book, catId) => {
    const cat = catById[catId];
    if (!cat) return true;
    const rel = cat.rel_path || '';
    if (!rel) return true;
    if (cat.is_virtual) return book.folder_rel_path === rel;
    return book.folder_rel_path === rel || book.folder_rel_path.startsWith(rel + '/');
  };

  /* 与后端 SQLite `COLLATE NOCASE` 一致：按码位比较，避免快照与真实系统排序不同 */
  const cmp = (x, y) => { const a = String(x || ''), b = String(y || ''); return a < b ? -1 : (a > b ? 1 : 0); };
  const SORTS = {
    default: (a, b) => cmp(a.title || a.stem, b.title || b.stem),
    title: (a, b) => cmp(a.title || a.stem, b.title || b.stem),
    author: (a, b) => cmp(a.authors_text, b.authors_text),
    year: (a, b) => (b.pub_year || 0) - (a.pub_year || 0) || cmp(a.title, b.title),
    year_asc: (a, b) => (a.pub_year || 0) - (b.pub_year || 0) || cmp(a.title, b.title),
    created: (a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')),
    updated: (a, b) => String(b.updated_at || '').localeCompare(String(a.updated_at || '')),
  };

  const listBooks = (q) => {
    const lib = q.get('library_id');
    let items = (SNAP.books[lib] || []).slice();
    const status = q.get('status') || 'active';
    if (status !== 'all') items = items.filter(b => b.status === status);
    if (q.get('category_id')) items = items.filter(b => matchCategory(b, Number(q.get('category_id'))));
    if (q.get('format')) items = items.filter(b => (b.formats || []).includes(q.get('format')));
    if (q.get('author')) items = items.filter(b => (authorsOf[b.id] || []).includes(q.get('author')));
    if (q.get('tag')) items = items.filter(b => (tagsOf[b.id] || []).includes(q.get('tag')));
    if (q.get('publisher')) items = items.filter(b => (b.publisher || '') === q.get('publisher'));
    if (q.get('year_from')) items = items.filter(b => (b.pub_year || 0) >= Number(q.get('year_from')));
    if (q.get('year_to')) items = items.filter(b => (b.pub_year || 0) <= Number(q.get('year_to')));
    if (q.get('meta_status')) items = items.filter(b => b.meta_status === q.get('meta_status'));
    const kw = (q.get('q') || '').trim().toLowerCase();
    if (kw) {
      items = items.filter(b => ['title', 'authors_text', 'publisher', 'isbn', 'summary', 'stem']
        .some(k => String(b[k] || '').toLowerCase().includes(kw)));
    }
    items.sort(SORTS[q.get('sort')] || SORTS.default);
    const page = Math.max(1, Number(q.get('page') || 1));
    const size = Math.max(1, Number(q.get('page_size') || 48));
    const start = (page - 1) * size;
    return {items: items.slice(start, start + size), total: items.length, page, page_size: size};
  };

  const listChanges = (q) => {
    const lib = q.get('library_id');
    const all = (SNAP.changes[lib] || {}).events || [];
    let events = all.slice();
    if (q.get('batch_id')) events = events.filter(e => String(e.batch_id) === q.get('batch_id'));
    if (q.get('decision')) events = events.filter(e => e.decision === q.get('decision'));
    const limit = Number(q.get('limit') || 300);
    return {events: events.slice(0, limit), batches: (SNAP.changes[lib] || {}).batches || [],
            total: events.length, limit};
  };

  window.fetch = async function (input, opts) {
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    const p = url.pathname, q = url.searchParams;
    const method = ((opts && opts.method) || 'GET').toUpperCase();
    if (method !== 'GET') {
      return json({ok: false, message: '静态快照为只读模式，该操作不可用'}, 200);
    }
    if (p === '/api/health') return json(SNAP.health);
    if (p === '/api/config') return json(SNAP.config);
    if (p === '/api/libraries') return json(SNAP.libraries);
    if (p === '/api/tree') return json(SNAP.tree[q.get('library_id')] || {roots: []});
    if (p === '/api/facets') return json(SNAP.facets[q.get('library_id')] || {});
    if (p === '/api/stats') return json(SNAP.stats[q.get('library_id')] || {});
    if (p === '/api/issues') return json(SNAP.issues[q.get('library_id')] || {});
    if (p === '/api/changes') return json(listChanges(q));
    if (p === '/api/books') return json(listBooks(q));
    let m = p.match(/^\/api\/books\/(\d+)$/);
    if (m) return json(SNAP.details[m[1]] || {});
    return json({detail: '静态快照未包含该接口：' + p}, 404);
  };

  /* 封面：与后端 /api/cover/{id}.svg 同样的 SVG，直接内联渲染 */
  const escXml = (s) => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  window.__SNAP_COVER__ = (b) => {
    const title = b.title || b.stem || '';
    const lines = [];
    let cur = '';
    for (const ch of title) { cur += ch; if (cur.length >= 7) { lines.push(cur); cur = ''; } }
    if (cur) lines.push(cur);
    const color = b.cover_color || '#4a6fa5';
    let y = 110, texts = '';
    lines.slice(0, 4).forEach(ln => {
      texts += `<text x="120" y="${y}" font-size="26" font-family="sans-serif" fill="#fff" text-anchor="middle" font-weight="600">${escXml(ln)}</text>`;
      y += 36;
    });
    texts += `<text x="120" y="270" font-size="14" font-family="sans-serif" fill="rgba(255,255,255,.85)" text-anchor="middle">${escXml((b.authors_text || '').slice(0, 16))}</text>`;
    texts += `<text x="120" y="294" font-size="11" font-family="sans-serif" fill="rgba(255,255,255,.6)" text-anchor="middle">${escXml((b.primary_format || '').toUpperCase())}</text>`;
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 320" preserveAspectRatio="xMidYMid slice">`
      + `<rect width="240" height="320" fill="${color}"/>`
      + `<rect x="14" y="14" width="212" height="292" fill="none" stroke="rgba(255,255,255,.35)" stroke-width="1.5"/>`
      + texts + `</svg>`;
  };

  /* 顶部提示条 */
  document.addEventListener('DOMContentLoaded', () => {
    const bar = document.createElement('div');
    bar.className = 'snap-banner';
    bar.innerHTML = `<b>静态快照（只读）</b> · 数据生成于 ${SNAP.generated_at} · `
      + `可浏览、筛选、搜索、查看变更与整理建议；同步、编辑、下载等写操作需在部署后的系统里进行。`;
    document.body.insertBefore(bar, document.body.firstChild);
  });
})();
"""


def build():
    snap = collect()
    html = open(os.path.join(ROOT, "frontend", "index.html"), encoding="utf-8").read()
    css = open(os.path.join(ROOT, "frontend", "styles.css"), encoding="utf-8").read()
    js = open(os.path.join(ROOT, "frontend", "app.js"), encoding="utf-8").read()

    payload = json.dumps(snap, ensure_ascii=False, separators=(",", ":"))
    data_js = "window.__SNAP__ = " + payload + ";"

    # 资源链接带版本号（?v=1.5），用正则匹配，避免升级后匹配不到
    html = re.sub(r'<link rel="stylesheet" href="styles\.css[^"]*">',
                  "<style>\n" + css + "\n</style>", html)
    # 去掉对本地 app.js 的引用，改为内联（否则快照目录下没有该文件会报错）
    html = re.sub(r'<script src="app\.js[^"]*"></script>', "", html)
    html = html.replace("</body>",
                        "<script>\n" + data_js + "\n</script>\n"
                        "<script>\n" + SHIM + "\n</script>\n"
                        "<script>\n" + js + "\n</script>\n</body>")

    os.makedirs(OUT_DIR, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(html)

    n_books = sum(len(v) for v in snap["books"].values())
    n_events = sum(len(v.get("events", [])) for v in snap["changes"].values())
    size = os.path.getsize(OUT) / 1024 / 1024
    print(f"快照已生成：{OUT}")
    print(f"  书库 {len(snap['libraries'])} 个 · 图书 {n_books} 本 · 变更事件 {n_events} 条 · 体积 {size:.2f} MB")


if __name__ == "__main__":
    build()
