/* 电子书看板前端（无框架、无外部依赖） */
const S = {
  libs: [], libId: null, tab: 'browse', dim: 'category', view: 'grid',
  sort: 'default', page: 1, pageSize: 48,
  filters: {category_id: null, format: null, author: null, tag: null, publisher: null,
            year_from: null, year_to: null, status: 'active', meta_status: null, q: ''},
  tree: null, facets: null, books: null, total: 0, collapsed: new Set(), catMap: {},
  batchId: null, batchChosen: false, evtLimit: 300, dash: null, changes: null, issues: null,
};

/* 静态快照模式：scripts/build_snapshot.py 会注入 window.__SNAP__，
   此时所有数据来自内嵌快照，界面只读（不提供同步、编辑、下载等写操作）。 */
const SNAP = window.__SNAP__ || null;
const READONLY = !!SNAP;
const coverHtml = (b) => (SNAP && window.__SNAP_COVER__)
  ? `<div class="cover-svg">${window.__SNAP_COVER__(b)}</div>`
  : `<img loading="lazy" src="/api/cover/${b.id}.svg" alt="">`;
const coverHtmlBig = (b) => (SNAP && window.__SNAP_COVER__)
  ? `<div class="cover cover-svg">${window.__SNAP_COVER__(b)}</div>`
  : `<img class="cover" src="/api/cover/${b.id}.svg" alt="">`;

const $ = (s) => document.querySelector(s);
const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html !== undefined) e.innerHTML = html; return e; };
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmtSize = (n) => { n = n || 0; if (n < 1024) return n + ' B'; if (n < 1048576) return (n/1024).toFixed(1) + ' KB'; if (n < 1073741824) return (n/1048576).toFixed(1) + ' MB'; return (n/1073741824).toFixed(2) + ' GB'; };

/* 元数据状态的中文名（侧栏、面包屑、筛选标签共用） */
const META_NAMES = {seed: '已补全（种子）', fetched: '已补全（在线）', manual: '人工编辑',
  parsed: '仅文件名解析', pending: '待补全'};

/* 请求竞态守卫：同一类数据并发请求时，只让最后一次请求的结果落地，
   避免「先发出的旧响应后到达」把界面刷回旧状态（例如点年份后列表不刷新）。 */
const _seq = {books: 0, facets: 0, tree: 0, dash: 0, changes: 0, issues: 0};
const guard = (name) => { const n = ++_seq[name]; return () => n === _seq[name]; };

/* 变更类型的中文名（数据看板、变更中心共用） */
const TYPE_NAMES = {dir_added: '新增目录', dir_removed: '目录消失', dir_renamed: '目录改名',
  dir_moved: '目录移动', dir_restored: '目录恢复', file_added: '新增文件', file_removed: '文件消失',
  file_moved: '文件移动', file_modified: '文件修改', file_restored: '文件恢复'};
const TRIGGER_NAMES = {manual: '手动', timer: '定时', startup: '启动'};
const DEC_NAMES = {auto_applied: '自动应用', pending: '待确认', confirmed: '人工确认',
  ignored: '已忽略', rolled_back: '已回滚', stale: '已失效'};
/* 后端时间戳形如 2026-12-10T00:34:39，统一显示成 12-10 00:34 */
const fmtTime = (s) => { if (!s) return '—'; const m = String(s).match(/^(\d{4})-(\d{2}-\d{2})T(\d{2}:\d{2})/); return m ? `${m[2]} ${m[3]}` : String(s); };
/* 批次变更计数：兼容对象与 JSON 字符串两种形态 */
const countsText = (counts) => {
  let c = counts;
  if (typeof c === 'string') { try { c = JSON.parse(c); } catch (e) { c = {}; } }
  const parts = Object.entries(c || {}).map(([k, v]) => `${TYPE_NAMES[k] || k} ${v}`);
  return parts.join('，') || '无变更';
};

async function api(path, opts) {
  const res = await fetch(path, Object.assign({headers: {'Content-Type': 'application/json'}}, opts));
  if (!res.ok) { const t = await res.text(); throw new Error(t || res.statusText); }
  return res.json();
}

function toast(msg, ms = 2600) {
  const t = $('#toast'); t.textContent = msg; t.classList.remove('hidden');
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add('hidden'), ms);
}

/* 事件回调里的异步流程统一兜底：出错时给用户提示，而不是静默失败 */
const safe = (p) => Promise.resolve(p).catch(e => { console.error(e); toast('操作失败：' + e.message, 4000); });

/* ---------------------------------------------------------------- 初始化 */
async function init() {
  bindEvents();
  await refreshLibs();
  const sel = $('#libSelect');
  const saved = Number(localStorage.getItem('libId'));
  S.libId = S.libs.some(l => l.id === saved) ? saved : (S.libs[0] ? S.libs[0].id : null);
  sel.value = S.libId;
  if (!S.libId) { $('#list').innerHTML = '<div class="empty">未配置书库，请检查 data/libraries.yml</div>'; return; }
  await reloadAll();
}

/* 重新拉取书库列表并刷新下拉框与待确认角标（册数、待确认数会随同步/处置变化） */
async function refreshLibs() {
  S.libs = await api('/api/libraries');
  const sel = $('#libSelect');
  const cur = S.libId;
  sel.innerHTML = '';
  S.libs.forEach(l => {
    const o = el('option'); o.value = l.id;
    o.textContent = `${l.name}（${l.book_count} 本${l.pending ? ' · ' + l.pending + ' 待确认' : ''}）`;
    sel.appendChild(o);
  });
  if (cur) sel.value = cur;
  refreshBadge();
}

function bindEvents() {
  $('#libSelect').addEventListener('change', async (e) => {
    S.libId = Number(e.target.value); localStorage.setItem('libId', S.libId);
    resetFilters(false); await reloadAll();
  });
  $('#searchBtn').addEventListener('click', () => { S.filters.q = $('#q').value.trim(); S.page = 1; loadFacets(); loadBooks(); });
  $('#q').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#searchBtn').click(); });
  $('#clearBtn').addEventListener('click', () => { resetFilters(true); renderDimPanel(); loadFacets(); loadBooks(); });
  $('#tabs').addEventListener('click', (e) => {
    const b = e.target.closest('button[data-tab]'); if (!b) return;
    switchTab(b.dataset.tab);
  });
  $('#dimTabs').addEventListener('click', (e) => {
    const b = e.target.closest('button[data-dim]'); if (!b) return;
    S.dim = b.dataset.dim;
    document.querySelectorAll('#dimTabs button').forEach(x => x.classList.toggle('active', x === b));
    renderDimPanel();
  });
  $('#sortSelect').addEventListener('change', (e) => { S.sort = e.target.value; S.page = 1; loadBooks(); });
  $('#viewToggle').addEventListener('click', (e) => {
    const b = e.target.closest('button[data-view]'); if (!b) return;
    S.view = b.dataset.view;
    document.querySelectorAll('#viewToggle button').forEach(x => x.classList.toggle('active', x === b));
    renderList();
  });
  $('#syncBtn').addEventListener('click', doSync);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeDrawer(); });
}

function resetFilters(clearQ) {
  S.filters = {category_id: null, format: null, author: null, tag: null, publisher: null,
               year_from: null, year_to: null, status: 'active', meta_status: null, q: ''};
  if (clearQ) $('#q').value = '';
  S.page = 1; S.batchId = null; S.batchChosen = false; S.evtLimit = 300;
}

async function reloadAll() {
  await refreshLibs();
  await Promise.all([loadTree(), loadFacets()]);
  await loadBooks();
  if (S.tab === 'dash') await loadDash();
  if (S.tab === 'changes') await loadChanges();
  if (S.tab === 'issues') await loadIssues();
}

function switchTab(tab) {
  S.tab = tab;
  document.querySelectorAll('#tabs button').forEach(b => b.classList.toggle('active', b.dataset.tab === tab));
  document.querySelectorAll('.tab').forEach(s => s.classList.toggle('active', s.id === 'tab-' + tab));
  if (tab === 'dash') loadDash();
  if (tab === 'changes') loadChanges();
  if (tab === 'issues') loadIssues();
}

async function refreshBadge() {
  const lib = S.libs.find(l => l.id === S.libId);
  const n = lib ? lib.pending : 0;
  const b = $('#pendingBadge');
  b.textContent = n; b.classList.toggle('hidden', !n);
}

/* ---------------------------------------------------------------- 数据加载 */
function qs(extra = {}) {
  const f = Object.assign({library_id: S.libId}, S.filters, extra);
  const p = new URLSearchParams();
  Object.entries(f).forEach(([k, v]) => { if (v !== null && v !== undefined && v !== '') p.set(k, v); });
  return p.toString();
}

async function loadTree() {
  const fresh = guard('tree');
  let d;
  try { d = await api(`/api/tree?library_id=${S.libId}`); }
  catch (e) { if (fresh()) toast('加载目录树失败：' + e.message, 4000); return; }
  if (!fresh()) return;
  S.tree = d.roots;
  S.catMap = {};
  const walk = (n, parent) => { n._parent = parent; S.catMap[n.id] = n; (n.children || []).forEach(c => walk(c, n)); };
  S.tree.forEach(n => walk(n, null));
  // 默认展开前两层
  S.collapsed = new Set();
  Object.values(S.catMap).forEach(n => { if (n.depth >= 2 && n.children.length) S.collapsed.add(n.id); });
  renderDimPanel();
}

async function loadFacets() {
  const fresh = guard('facets');
  let d;
  try { d = await api('/api/facets?' + qs()); }
  catch (e) { if (fresh()) toast('加载筛选项失败：' + e.message, 4000); return; }
  if (!fresh()) return;
  S.facets = d;
  renderDimPanel();
  renderChips();
}

async function loadBooks() {
  const fresh = guard('books');
  $('#list').classList.add('loading');
  try {
    const d = await api('/api/books?' + qs({sort: S.sort, page: S.page, page_size: S.pageSize}));
    if (!fresh()) return;
    S.books = d.items; S.total = d.total;
    renderCrumbs(); renderChips(); renderList(); renderPager();
    $('#resultCount').textContent = `共 ${d.total} 本`;
  } catch (e) {
    if (fresh()) toast('加载图书失败：' + e.message, 4000);
  } finally {
    if (fresh()) $('#list').classList.remove('loading');
  }
}

/* ---------------------------------------------------------------- 侧栏渲染 */
function renderDimPanel() {
  const p = $('#dimPanel'); p.innerHTML = '';
  if (!S.facets && S.dim !== 'category') return;
  if (S.dim === 'category') return renderTreePanel(p);
  const f = S.facets;
  const mk = (items, key, label) => {
    if (!items.length) { p.appendChild(el('div', 'dim-empty', '暂无数据')); return; }
    items.forEach(it => {
      const d = el('div', 'dim-item' + (key && S.filters[key] === it.name ? ' active' : ''));
      d.innerHTML = `<span class="nm"></span><span class="cnt">${it.count}</span>`;
      d.querySelector('.nm').textContent = label ? label(it) : it.name;
      // key 为空表示由调用方自行绑定点击行为（例如年份维度），这里不能再绑一个
      if (key) {
        d.addEventListener('click', () => {
          S.filters[key] = S.filters[key] === it.name ? null : it.name;
          S.page = 1; loadFacets(); loadBooks();
        });
      }
      p.appendChild(d);
    });
  };
  if (S.dim === 'format') mk(f.formats, 'format');
  else if (S.dim === 'author') mk(f.authors, 'author');
  else if (S.dim === 'tag') mk(f.tags, 'tag');
  else if (S.dim === 'publisher') mk(f.publishers, 'publisher');
  else if (S.dim === 'year') {
    const box = el('div'); box.style.padding = '4px 6px 10px';
    box.innerHTML = `<div class="field"><label>起始</label><input type="number" id="yf" placeholder="如 1990" value="${S.filters.year_from || ''}"></div>
                     <div class="field"><label>结束</label><input type="number" id="yt" placeholder="如 2020" value="${S.filters.year_to || ''}"></div>
                     <button class="btn small" id="yApply">应用年份区间</button>`;
    p.appendChild(box);
    box.querySelector('#yApply').addEventListener('click', () => {
      S.filters.year_from = box.querySelector('#yf').value || null;
      S.filters.year_to = box.querySelector('#yt').value || null;
      S.page = 1; loadFacets(); loadBooks();
    });
    mk(f.years, null, it => it.name + ' 年');
    p.querySelectorAll('.dim-item').forEach((d, i) => {
      const y = f.years[i].name;
      d.classList.toggle('active', Number(S.filters.year_from) === y && Number(S.filters.year_to) === y);
      d.addEventListener('click', () => {
        if (Number(S.filters.year_from) === y && Number(S.filters.year_to) === y) { S.filters.year_from = S.filters.year_to = null; }
        else { S.filters.year_from = y; S.filters.year_to = y; }
        S.page = 1; loadFacets(); loadBooks();
      });
    });
  } else if (S.dim === 'status') {
    p.appendChild(el('div', 'muted', '馆藏状态')).style.cssText = 'padding:6px 8px;font-size:12px';
    (f.status || []).forEach(it => {
      const d = el('div', 'dim-item' + (S.filters.status === it.name ? ' active' : ''));
      d.innerHTML = `<span class="nm">${it.name === 'active' ? '正常' : '已丢失'}</span><span class="cnt">${it.count}</span>`;
      d.addEventListener('click', () => { S.filters.status = S.filters.status === it.name ? 'active' : it.name; S.page = 1; loadFacets(); loadBooks(); });
      p.appendChild(d);
    });
    p.appendChild(el('div', 'muted', '元数据状态')).style.cssText = 'padding:10px 8px 6px;font-size:12px';
    (f.meta || []).forEach(it => {
      const names = META_NAMES;
      const d = el('div', 'dim-item' + (S.filters.meta_status === it.name ? ' active' : ''));
      d.innerHTML = `<span class="nm">${names[it.name] || it.name}</span><span class="cnt">${it.count}</span>`;
      d.addEventListener('click', () => {
        S.filters.meta_status = S.filters.meta_status === it.name ? null : it.name;
        S.page = 1; loadFacets(); loadBooks();
      });
      p.appendChild(d);
    });
  }
}

function renderTreePanel(p) {
  if (!S.tree) return;
  const build = (nodes, container) => {
    nodes.forEach(n => {
      const wrap = el('div', 'tree-node');
      const row = el('div', 'tree-row' + (S.filters.category_id === n.id ? ' active' : '') +
        (n.status === 'missing' ? ' missing' : '') + (n.is_virtual ? ' virtual' : ''));
      const hasKids = n.children && n.children.length;
      const collapsed = S.collapsed.has(n.id);
      row.innerHTML = `<span class="tw">${hasKids ? (collapsed ? '▸' : '▾') : '·'}</span><span class="nm"></span><span class="cnt">${n.total_count}</span>`;
      row.querySelector('.nm').textContent = n.display_name || n.name;
      row.addEventListener('click', (e) => {
        if (e.target.classList.contains('tw') && hasKids) {
          if (collapsed) S.collapsed.delete(n.id); else S.collapsed.add(n.id);
          renderDimPanel(); return;
        }
        S.filters.category_id = S.filters.category_id === n.id ? null : n.id;
        S.page = 1; renderDimPanel(); loadFacets(); loadBooks();
      });
      wrap.appendChild(row);
      if (hasKids && !collapsed) {
        const kids = el('div', 'tree-children');
        build(n.children, kids);
        wrap.appendChild(kids);
      }
      container.appendChild(wrap);
    });
  };
  build(S.tree, p);
}

/* ---------------------------------------------------------------- 内容区渲染 */
function renderCrumbs() {
  const lib = S.libs.find(l => l.id === S.libId);
  const parts = [`<b>${esc(lib ? lib.name : '')}</b>`];
  const f = S.filters;
  if (f.category_id && S.catMap[f.category_id]) {
    const chain = []; let n = S.catMap[f.category_id];
    while (n) { chain.unshift(n.display_name || n.name); n = n._parent; }
    parts.push(chain.map(esc).join(' / '));
  }
  if (f.format) parts.push('格式：' + esc(f.format));
  if (f.author) parts.push('作者：' + esc(f.author));
  if (f.tag) parts.push('标签：' + esc(f.tag));
  if (f.publisher) parts.push('出版社：' + esc(f.publisher));
  if (f.year_from || f.year_to) parts.push(`年份：${f.year_from || '不限'} ~ ${f.year_to || '不限'}`);
  if (f.meta_status) parts.push('元数据：' + esc(META_NAMES[f.meta_status] || f.meta_status));
  if (f.status && f.status !== 'active') parts.push('状态：' + (f.status === 'missing' ? '已丢失' : esc(f.status)));
  if (f.q) parts.push('搜索：' + esc(f.q));
  $('#crumbs').innerHTML = parts.join(' <span class="muted">›</span> ');
}

function renderChips() {
  const box = $('#chips'); box.innerHTML = '';
  const add = (label, clear) => {
    const c = el('span', 'chip'); c.innerHTML = `<span></span><span class="x">×</span>`;
    c.querySelector('span').textContent = label;
    c.querySelector('.x').addEventListener('click', () => { clear(); S.page = 1; loadFacets(); loadBooks(); });
    box.appendChild(c);
  };
  const f = S.filters;
  if (f.category_id && S.catMap[f.category_id]) add('目录：' + (S.catMap[f.category_id].display_name || S.catMap[f.category_id].name), () => { f.category_id = null; renderDimPanel(); });
  if (f.format) add('格式：' + f.format, () => { f.format = null; });
  if (f.author) add('作者：' + f.author, () => { f.author = null; });
  if (f.tag) add('标签：' + f.tag, () => { f.tag = null; });
  if (f.publisher) add('出版社：' + f.publisher, () => { f.publisher = null; });
  if (f.year_from || f.year_to) add(`年份 ${f.year_from || '*'}~${f.year_to || '*'}`, () => { f.year_from = f.year_to = null; });
  if (f.meta_status) add('元数据：' + (META_NAMES[f.meta_status] || f.meta_status), () => { f.meta_status = null; });
  if (f.status && f.status !== 'active') add('状态：' + (f.status === 'missing' ? '已丢失' : f.status), () => { f.status = 'active'; });
  if (f.q) add('搜索：' + f.q, () => { f.q = ''; $('#q').value = ''; });
}

function metaTag(b) {
  const map = {seed: ['已补全', 'ok'], fetched: ['已补全', 'ok'], manual: ['人工编辑', 'ok'],
               parsed: ['仅解析', 'warn'], pending: ['待补全', 'err']};
  const m = map[b.meta_status] || [b.meta_status, ''];
  return `<span class="tag ${m[1]}">${m[0]}</span>`;
}

function renderList() {
  const box = $('#list');
  box.className = 'list ' + S.view;
  box.innerHTML = '';
  if (!S.books || !S.books.length) { box.innerHTML = '<div class="empty">没有符合条件的图书</div>'; return; }
  if (S.view === 'grid') {
    S.books.forEach(b => {
      const c = el('div', 'card');
      c.innerHTML = `${coverHtml(b)}
        <div class="t"></div><div class="a"></div>
        <div class="m">${(b.formats || []).map(f => `<span class="tag fmt">${esc(f)}</span>`).join('')}
        ${b.pub_year ? `<span class="tag">${b.pub_year}</span>` : ''}${metaTag(b)}
        ${b.status === 'missing' ? '<span class="tag err">已丢失</span>' : ''}</div>`;
      c.querySelector('.t').textContent = b.title || b.stem;
      c.querySelector('.a').textContent = b.authors_text || '—';
      c.addEventListener('click', () => openDrawer(b.id));
      box.appendChild(c);
    });
  } else {
    const t = el('table');
    t.innerHTML = `<thead><tr><th>书名</th><th>作者</th><th>出版社</th><th class="num">年份</th>
      <th>格式</th><th>目录</th><th>元数据</th></tr></thead><tbody></tbody>`;
    const tb = t.querySelector('tbody');
    S.books.forEach(b => {
      const tr = el('tr', 'clickable');
      tr.innerHTML = `<td></td><td></td><td></td><td class="num">${b.pub_year || '—'}</td>
        <td>${(b.formats || []).map(f => `<span class="tag fmt">${esc(f)}</span>`).join(' ')}</td>
        <td class="muted"></td><td>${metaTag(b)}${b.status === 'missing' ? ' <span class="tag err">已丢失</span>' : ''}</td>`;
      tr.children[0].textContent = b.title || b.stem;
      tr.children[1].textContent = b.authors_text || '—';
      tr.children[2].textContent = b.publisher || '—';
      tr.children[5].textContent = (b.folder_rel_path || '').split('/').slice(-2).join(' / ');
      tr.addEventListener('click', () => openDrawer(b.id));
      tb.appendChild(tr);
    });
    box.appendChild(t);
  }
}

function renderPager() {
  const p = $('#pager'); p.innerHTML = '';
  const pages = Math.max(1, Math.ceil(S.total / S.pageSize));
  if (pages <= 1) return;
  const mk = (label, page, disabled) => {
    const b = el('button', '', label); b.disabled = disabled;
    b.addEventListener('click', () => { S.page = page; loadBooks(); window.scrollTo(0, 0); });
    p.appendChild(b);
  };
  mk('上一页', S.page - 1, S.page <= 1);
  p.appendChild(el('span', 'muted', `第 ${S.page} / ${pages} 页`));
  mk('下一页', S.page + 1, S.page >= pages);
}

/* ---------------------------------------------------------------- 详情抽屉 */
async function openDrawer(id) {
  let d;
  try { d = await api(`/api/books/${id}`); }
  catch (e) { toast('打开图书详情失败：' + e.message, 4000); return; }
  const b = d.book, dr = $('#drawer');
  const tagsHtml = d.tags.map(t => `<span class="chip">${esc(t.name)}${READONLY ? '' : `<span class="x" data-tag="${esc(t.name)}">×</span>`}</span>`).join('');
  dr.innerHTML = `<span class="close" id="closeDrawer">×</span>
    ${coverHtmlBig(b)}
    <h2></h2>
    <div class="muted" id="dAuthor"></div>
    <div style="margin-top:8px">${metaTag(b)}${b.status === 'missing' ? ' <span class="tag err">已丢失</span>' : ''}</div>
    <div class="sec"><h4>基本信息</h4>
      <div class="kv">
        <span class="k">出版社</span><span>${esc(b.publisher || '—')}</span>
        <span class="k">出版年份</span><span>${b.pub_year || '—'}</span>
        <span class="k">ISBN</span><span>${esc(b.isbn || '—')}</span>
        <span class="k">元数据来源</span><span>${esc(b.meta_source || '—')}</span>
        <span class="k">所在书库</span><span>${esc(d.library ? d.library.name : '')}</span>
        <span class="k">所在目录</span><span style="word-break:break-all">${esc(b.folder_rel_path || '（库根目录）')}</span>
      </div>
      <div style="margin-top:8px" class="muted">${esc(b.summary || '暂无简介')}</div>
    </div>
    <div class="sec"><h4>标签</h4>
      <div class="chips" id="dTags">${tagsHtml || '<span class="muted">暂无标签</span>'}</div>
      ${READONLY ? '' : '<div class="field"><input type="text" id="newTag" placeholder="新增标签，回车确认"><button class="btn small" id="addTag">添加</button></div>'}
    </div>
    <div class="sec"><h4>文件（${d.files.length}）</h4>
      ${d.files.map(f => `<div class="file-row"><span class="tag fmt">${esc(f.format)}</span>
        <span style="word-break:break-all">${esc(f.rel_path)}</span>
        <span class="sz">${fmtSize(f.size_bytes)}${f.status === 'missing' ? ' · 已丢失' : ''}</span>
        ${f.status === 'active' && !READONLY ? `<a class="btn small" href="/api/files/${f.id}/download">下载</a>` : ''}</div>`).join('')}
    </div>
    ${READONLY ? '<div class="sec"><h4>操作</h4><div class="muted">静态快照为只读模式：编辑、标签、抓取元数据、下载文件需在部署后的系统里操作。</div></div>' : `<div class="sec"><h4>操作</h4>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn small" id="editBtn">编辑信息</button>
        <button class="btn small" id="fetchBtn">在线抓取元数据</button>
      </div>
      <div id="editBox" class="hidden" style="margin-top:10px">
        <div class="field"><label>书名</label><input id="eTitle" value="${esc(b.title || '')}"></div>
        <div class="field"><label>作者</label><input id="eAuthors" value="${esc(b.authors_text || '')}"></div>
        <div class="field"><label>出版社</label><input id="ePub" value="${esc(b.publisher || '')}"></div>
        <div class="field"><label>年份</label><input type="number" id="eYear" value="${b.pub_year || ''}"></div>
        <div class="field"><label>ISBN</label><input id="eIsbn" value="${esc(b.isbn || '')}"></div>
        <div class="field"><label>简介</label><textarea id="eSummary" rows="3">${esc(b.summary || '')}</textarea></div>
        <button class="btn primary small" id="saveBtn">保存</button>
      </div>
    </div>`}
    ${d.events && d.events.length ? `<div class="sec"><h4>相关变更记录</h4>
      ${d.events.map(e => `<div class="file-row"><span class="decision ${e.decision}">${DEC_NAMES[e.decision] || e.decision}</span>
        <span class="evt-path">${esc(TYPE_NAMES[e.type] || e.type)}：${esc(e.old_path || '')}${e.new_path ? ' → ' + esc(e.new_path) : ''}</span></div>`).join('')}</div>` : ''}`;
  dr.querySelector('h2').textContent = b.title || b.stem;
  dr.querySelector('#dAuthor').textContent = b.authors_text || '—';
  dr.classList.remove('hidden');
  dr.scrollTop = 0;   // 换一本书时回到顶部，避免沿用上一本的滚动位置

  dr.querySelector('#closeDrawer').addEventListener('click', closeDrawer);
  if (READONLY) return;
  dr.querySelectorAll('#dTags .x').forEach(x => x.addEventListener('click', async () => {
    const names = d.tags.map(t => t.name).filter(n => n !== x.dataset.tag);
    try {
      await api(`/api/books/${b.id}`, {method: 'PATCH', body: JSON.stringify({tags: names})});
      toast('已移除标签'); openDrawer(b.id); loadFacets();
    } catch (e) { toast('移除标签失败：' + e.message, 4000); }
  }));
  const addTag = async () => {
    const v = dr.querySelector('#newTag').value.trim(); if (!v) return;
    if (d.tags.some(t => t.name === v)) { toast('标签已存在：' + v); return; }
    const names = d.tags.map(t => t.name).concat([v]);
    try {
      await api(`/api/books/${b.id}`, {method: 'PATCH', body: JSON.stringify({tags: names})});
      toast('已添加标签'); openDrawer(b.id); loadFacets();
    } catch (e) { toast('添加标签失败：' + e.message, 4000); }
  };
  dr.querySelector('#addTag').addEventListener('click', addTag);
  dr.querySelector('#newTag').addEventListener('keydown', (e) => { if (e.key === 'Enter') addTag(); });
  dr.querySelector('#editBtn').addEventListener('click', () => dr.querySelector('#editBox').classList.toggle('hidden'));
  dr.querySelector('#saveBtn').addEventListener('click', async () => {
    const body = {title: dr.querySelector('#eTitle').value, publisher: dr.querySelector('#ePub').value,
      summary: dr.querySelector('#eSummary').value, isbn: dr.querySelector('#eIsbn').value,
      authors: dr.querySelector('#eAuthors').value.split(/[、,，]/).map(s => s.trim()).filter(Boolean)};
    const y = dr.querySelector('#eYear').value; if (y) body.pub_year = Number(y);
    try {
      await api(`/api/books/${b.id}`, {method: 'PATCH', body: JSON.stringify(body)});
      toast('已保存'); openDrawer(b.id); loadBooks(); loadFacets();
    } catch (e) { toast('保存失败：' + e.message, 4000); }
  });
  dr.querySelector('#fetchBtn').addEventListener('click', async () => {
    toast('正在请求数据源…');
    try {
      const r = await api(`/api/books/${b.id}/fetch-meta`, {method: 'POST'});
      if (r.ok) { toast('抓取成功：' + r.source); openDrawer(b.id); loadBooks(); }
      else toast('抓取失败：' + (r.errors || []).join('；'), 5000);
    } catch (e) { toast('抓取失败：' + e.message, 5000); }
  });
}

function closeDrawer() { $('#drawer').classList.add('hidden'); }

/* ---------------------------------------------------------------- 数据看板 */
function bars(items, labelKey = 'name', valKey = 'count', top = 12) {
  const list = items.slice(0, top);
  const max = Math.max(1, ...list.map(i => i[valKey]));
  return `<div class="bars">${list.map(i => `<div class="bar"><span class="nm" title="${esc(i[labelKey])}">${esc(i[labelKey])}</span>
    <span class="track"><span class="fill" style="width:${i[valKey] / max * 100}%"></span></span>
    <span class="val">${i[valKey]}</span></div>`).join('')}</div>`;
}

function donut(items, size = 150) {
  const total = items.reduce((s, i) => s + i.count, 0) || 1;
  const colors = ['#2f6fed', '#67C23A', '#E6A23C', '#F56C6C', '#909399', '#5470C6', '#91CC75', '#FAC858'];
  const r = size / 2 - 6, cx = size / 2, cy = size / 2;
  let acc = 0, paths = '';
  if (items.length === 1) paths = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="${colors[0]}"/>`;
  else items.forEach((it, idx) => {
    const a0 = acc / total * 2 * Math.PI - Math.PI / 2; acc += it.count;
    const a1 = acc / total * 2 * Math.PI - Math.PI / 2;
    const large = (a1 - a0) > Math.PI ? 1 : 0;
    const x0 = cx + r * Math.cos(a0), y0 = cy + r * Math.sin(a0);
    const x1 = cx + r * Math.cos(a1), y1 = cy + r * Math.sin(a1);
    paths += `<path d="M${cx},${cy} L${x0},${y0} A${r},${r} 0 ${large} 1 ${x1},${y1} Z" fill="${colors[idx % colors.length]}"/>`;
  });
  return `<svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">${paths}
    <circle cx="${cx}" cy="${cy}" r="${r * 0.58}" fill="#fff"/>
    <text x="${cx}" y="${cy + 5}" text-anchor="middle" font-size="18" font-weight="700">${total}</text></svg>`;
}

function columns(items, labelKey = 'name') {
  const max = Math.max(1, ...items.map(i => i.count));
  return `<div class="cols">${items.map(i => `<div class="col" title="${esc(i[labelKey])}：${i.count}">
    <span class="muted" style="font-size:10px">${i.count}</span>
    <span class="b" style="height:${Math.max(2, i.count / max * 90)}px"></span>
    <span class="l">${esc(i[labelKey])}</span></div>`).join('')}</div>`;
}

async function loadDash() {
  const fresh = guard('dash');
  let d;
  try { d = await api(`/api/stats?library_id=${S.libId}`); }
  catch (e) { if (fresh()) toast('加载看板失败：' + e.message, 4000); return; }
  if (!fresh()) return;
  S.dash = d;
  const c = d.cards;
  const metaNames = META_NAMES;
  const decNames = DEC_NAMES;
  $('#dash').innerHTML = `
    <div class="cards">
      <div class="stat"><div class="v">${c.books}</div><div class="k">图书（当前库）</div></div>
      <div class="stat"><div class="v">${c.files}</div><div class="k">文件</div></div>
      <div class="stat"><div class="v">${fmtSize(c.size_bytes)}</div><div class="k">占用空间</div></div>
      <div class="stat"><div class="v">${c.dirs}</div><div class="k">分类目录</div></div>
      <div class="stat"><div class="v">${c.meta_rate}%</div><div class="k">元数据完整度</div></div>
      <div class="stat ${c.pending ? 'warn' : ''}"><div class="v">${c.pending}</div><div class="k">待确认变更</div></div>
      <div class="stat ${c.missing ? 'err' : ''}"><div class="v">${c.missing}</div><div class="k">已丢失</div></div>
      <div class="stat ${c.duplicates ? 'warn' : ''}"><div class="v">${c.duplicates}</div><div class="k">重复内容组</div></div>
    </div>
    <div class="grid2">
      <div class="panel"><h3>顶层分类分布（中图法大类）</h3>${bars(d.cat_dist, 'name', 'count', 14)}</div>
      <div class="panel"><h3>格式分布</h3><div class="donut-wrap">${donut(d.fmt_dist)}
        <div class="legend">${d.fmt_dist.map((f, i) => `<span><i style="background:${['#2f6fed','#67C23A','#E6A23C','#F56C6C','#909399','#5470C6','#91CC75','#FAC858'][i % 8]}"></i>${esc(f.name)} · ${f.count} 个 · ${fmtSize(f.bytes)}</span>`).join('')}</div></div></div>
      <div class="panel"><h3>作者 TOP 10</h3>${bars(d.author_top)}</div>
      <div class="panel"><h3>出版社 TOP 10</h3>${bars(d.pub_top)}</div>
      <div class="panel"><h3>出版年份分布</h3>${d.year_dist.length ? columns(d.year_dist) : '<div class="muted">暂无年份数据</div>'}</div>
      <div class="panel"><h3>标签 TOP</h3><div class="pills">${d.tag_top.map(t => `<span class="pill">${esc(t.name)} · ${t.count}</span>`).join('') || '<span class="muted">暂无标签</span>'}</div>
        <h3 style="margin-top:14px">元数据完整度</h3>
        <div class="progress"><i style="width:${c.meta_rate}%"></i></div>
        <div class="muted" style="margin-top:6px;font-size:12px">${d.meta_dist.map(m => `${metaNames[m.name] || m.name} ${m.count}`).join(' · ')}</div></div>
      <div class="panel"><h3>目录结构体检</h3>
        <div class="kv">
          <span class="k">层级深度分布</span><span>${d.depth_dist.map(x => `第${x.name}层 ${x.count} 个`).join('，')}</span>
          <span class="k">散落未分类</span><span>${c.loose} 本</span>
          <span class="k">空目录</span><span>${c.empty_dirs} 个</span>
          <span class="k">藏书最多目录</span><span>${d.biggest_dirs.map(x => `${esc(x.name)}(${x.count})`).join('、') || '—'}</span>
        </div></div>
      <div class="panel"><h3>同步健康度</h3>
        <div class="kv">
          <span class="k">最近同步</span><span>${esc(fmtTime(d.library.last_sync_at))}</span>
          <span class="k">变更事件</span><span>${d.evt_types.map(e => `${TYPE_NAMES[e.name] || esc(e.name)} ${e.count}`).join('，') || '无'}</span>
          <span class="k">处置分布</span><span>${d.decisions.map(x => `${decNames[x.name] || x.name} ${x.count}`).join('，') || '无'}</span>
        </div>
        <h3 style="margin-top:12px">最近同步批次</h3>
        <table><thead><tr><th>批次</th><th>触发</th><th>时间</th><th>变更</th></tr></thead><tbody>
        ${d.batches.map(b => `<tr><td>#${b.id}</td><td>${esc(TRIGGER_NAMES[b.trigger] || b.trigger)}</td><td class="muted">${esc(fmtTime(b.started_at))}</td>
          <td class="muted">${esc(countsText(b.counts))}</td></tr>`).join('')}
        </tbody></table></div>
    </div>`;
}

/* ---------------------------------------------------------------- 变更中心 */
async function loadChanges() {
  const fresh = guard('changes');
  const q = new URLSearchParams({library_id: S.libId, limit: S.evtLimit});
  if (S.batchId) q.set('batch_id', S.batchId);
  let d;
  try { d = await api('/api/changes?' + q.toString()); }
  catch (e) { if (fresh()) toast('加载变更失败：' + e.message, 4000); return; }
  if (!S.batchChosen && d.batches.length) {
    // 首次进入默认只看最近一个批次，避免被首次全量导入的数百条事件淹没
    S.batchChosen = true;
    S.batchId = d.batches[0].id;
    try {
      d = await api('/api/changes?' + new URLSearchParams(
        {library_id: S.libId, limit: S.evtLimit, batch_id: S.batchId}).toString());
    } catch (e) { if (fresh()) toast('加载变更失败：' + e.message, 4000); return; }
  }
  if (!fresh()) return;
  S.changes = d;
  const bl = $('#batches'); bl.innerHTML = '<h3 style="margin:0 0 8px;font-size:14px">同步批次</h3>';
  const all = el('div', 'batch' + (S.batchId ? '' : ' active'));
  all.innerHTML = '<div class="t">全部变更</div><div class="s">当前书库</div>';
  all.addEventListener('click', () => { S.batchId = null; S.batchChosen = true; loadChanges(); });
  bl.appendChild(all);
  d.batches.forEach(b => {
    const e = el('div', 'batch' + (S.batchId === b.id ? ' active' : ''));
    e.innerHTML = `<div class="t">#${b.id} · ${esc(TRIGGER_NAMES[b.trigger] || b.trigger)}</div>
      <div class="s">${esc(fmtTime(b.started_at))}</div>
      <div class="s">${esc(countsText(b.counts))}</div>`;
    e.addEventListener('click', () => { S.batchId = b.id; S.batchChosen = true; loadChanges(); });
    bl.appendChild(e);
  });

  const ev = $('#events');
  const pending = d.events.filter(e => e.decision === 'pending');
  const shown = d.events.length;
  const totalEv = d.total || shown;
  const truncated = totalEv > shown;
  ev.innerHTML = `<div class="evt-toolbar">
      <h3 style="margin:0;font-size:14px">变更事件（${shown}${truncated ? ' / 共 ' + totalEv : ''}）</h3>
      <span class="muted">待确认 ${pending.length} 条</span>
      <div class="spacer"></div>
      ${READONLY ? '' : `<button class="btn small primary" id="confirmAll" ${pending.length ? '' : 'disabled'}>批量确认待确认（${pending.length}）</button>`}
      <select id="decFilter"><option value="">全部状态</option><option value="pending">待确认</option>
        <option value="auto_applied">自动应用</option><option value="confirmed">人工确认</option>
        <option value="ignored">已忽略</option><option value="rolled_back">已回滚</option><option value="stale">已失效</option></select>
    </div>
    ${truncated ? `<div class="evt-more"><span class="muted">仅显示最近 ${shown} 条，共 ${totalEv} 条。可按批次或状态筛选缩小范围。</span>
      <button class="btn small" id="moreEvt">再加载 ${Math.min(300, totalEv - shown)} 条</button></div>` : ''}
    <table><thead><tr><th>类型</th><th>路径</th><th>书库</th><th class="num">置信度</th><th>状态</th><th>操作</th></tr></thead>
    <tbody id="evtBody"></tbody></table>`;
  const moreBtn = ev.querySelector('#moreEvt');
  if (moreBtn) moreBtn.addEventListener('click', () => { S.evtLimit += 300; loadChanges(); });
  const body = ev.querySelector('#evtBody');
  const typeNames = TYPE_NAMES;
  const decNames = DEC_NAMES;
  const renderRows = (filter) => {
    body.innerHTML = '';
    d.events.filter(e => !filter || e.decision === filter).forEach(e => {
      const tr = el('tr');
      const showPath = (p) => (p || '').replace('__uncategorized__', '未分类');
      const pathTxt = showPath(e.old_path) + (e.new_path && e.new_path !== e.old_path ? ' → ' + showPath(e.new_path) : '');
      const ev = e.evidence || {};
      const matchNames = {fingerprint: '目录指纹一致', quick_hash: '文件指纹一致', similarity: '子树内容相似',
        name_and_overlap: '目录同名且内容部分重合', name_only: '文件名相同但内容已变', ambiguous: '存在多个候选'};
      const evTxt = ev.match ? `匹配依据：${matchNames[ev.match] || ev.match}${ev.similarity ? '（相似度 ' + ev.similarity + '）' : ''}` +
        (ev.candidates ? '；候选：' + ev.candidates.join('、') : '') : (ev.reason || ev.error || '');
      tr.innerHTML = `<td>${typeNames[e.type] || e.type}</td>
        <td><div class="evt-path">${esc(pathTxt)}</div><div class="evidence">${esc(evTxt)}</div></td>
        <td class="muted">${esc(e.old_lib_name || '')}${e.new_lib_name && e.new_lib_name !== e.old_lib_name ? ' → ' + esc(e.new_lib_name) : ''}</td>
        <td class="num">${e.confidence ? e.confidence.toFixed(2) : '—'}</td>
        <td><span class="decision ${e.decision}">${decNames[e.decision] || e.decision}</span></td>
        <td></td>`;
      const td = tr.lastElementChild;
      const btn = (label, decision, cls) => {
        const b = el('button', 'btn small ' + (cls || ''), label);
        b.addEventListener('click', async () => {
          try { await api(`/api/changes/${e.id}/decide`, {method: 'POST', body: JSON.stringify({decision})});
            toast('已执行：' + label);
            if (decision === 'confirm') await syncAfterConfirm();
            await reloadAll(); await loadChanges(); }
          catch (err) { toast('操作失败：' + err.message, 4000); }
        });
        td.appendChild(b);
      };
      if (READONLY) { /* 只读快照不提供处置按钮 */ }
      else if (e.decision === 'pending') { btn('确认', 'confirm', 'primary'); btn('忽略', 'ignore'); }
      else if (e.decision === 'auto_applied' || e.decision === 'confirmed') btn('撤销', 'rollback', 'danger');
      body.appendChild(tr);
    });
    if (!body.children.length) body.innerHTML = '<tr><td colspan="6" class="muted" style="text-align:center;padding:24px">无变更事件</td></tr>';
  };
  renderRows('');
  ev.querySelector('#decFilter').addEventListener('change', (e) => renderRows(e.target.value));
  const ca = ev.querySelector('#confirmAll');
  if (ca && !READONLY) ca.addEventListener('click', async () => {
    const ids = pending.map(e => e.id);
    try {
      const r = await api('/api/changes/batch-decide', {method: 'POST', body: JSON.stringify({ids, decision: 'confirm'})});
      toast(`已确认 ${r.applied} 条${r.failed.length ? '，失败 ' + r.failed.length + ' 条' : ''}`);
      await syncAfterConfirm();
      await reloadAll(); await loadChanges();
    } catch (err) { toast('批量确认失败：' + err.message, 4000); }
  });
}

/* 确认「移动 + 新增」这类变更后，被扣住的新文件要等下一次同步才会入库。
   这里在确认后自动补一次同步，让目录树与磁盘立刻一致。 */
async function syncAfterConfirm() {
  try {
    const r = await api('/api/sync', {method: 'POST', body: JSON.stringify({})});
    if (r && r.ok) {
      const libs = r.summary.libraries || [];
      const total = libs.reduce((n, l) => n + Object.values(l.counts || {}).reduce((a, b) => a + b, 0), 0);
      if (total) toast(`已确认，并补同步：新增 ${total} 条变更`, 3600);
    }
  } catch (e) { /* 补同步失败不阻断确认结果 */ }
}

/* ---------------------------------------------------------------- 整理建议 */
async function loadIssues() {
  const fresh = guard('issues');
  let d;
  try { d = await api(`/api/issues?library_id=${S.libId}`); }
  catch (e) { if (fresh()) toast('加载整理建议失败：' + e.message, 4000); return; }
  if (!fresh()) return;
  S.issues = d;
  const dirText = (p) => (p || '').replace('__uncategorized__', '未分类') || '（库根目录）';
  const bookLink = (b) => `<tr class="clickable" data-book="${b.id}"><td>${esc(b.title || b.stem || '')}</td>
    <td class="muted">${esc(dirText(b.folder_rel_path))}</td>
    <td>${b.primary_format ? `<span class="tag fmt">${esc(b.primary_format)}</span>` : ''}</td></tr>`;
  const dupRows = d.duplicates.map(g => `<div style="margin-bottom:10px">
      <div class="muted" style="font-size:12px">指纹 ${esc(g.quick_hash.slice(0, 12))}…${g.cross_library ? ' · <span class="tag warn">跨库</span>' : ''}</div>
      ${g.files.map(f => `<div class="file-row"><span class="tag fmt">${esc(f.format)}</span>
        <span style="word-break:break-all">${esc(f.lib_name)}：${esc(f.rel_path)}</span>
        <span class="sz">${fmtSize(f.size_bytes)}</span></div>`).join('')}</div>`).join('');
  $('#issues').innerHTML = `
    <div class="panel"><div class="issue-head"><h3>散落未分类文件</h3><span class="tag ${d.loose.length ? 'warn' : 'ok'}">${d.loose.length}</span></div>
      ${d.loose.length ? `<table><thead><tr><th>书名</th><th>位置</th><th>格式</th></tr></thead><tbody>${d.loose.map(bookLink).join('')}</tbody></table>` : '<div class="muted">没有散落文件</div>'}</div>
    <div class="panel"><div class="issue-head"><h3>待补全元数据</h3><span class="tag ${d.pending_meta.length ? 'err' : 'ok'}">${d.pending_meta.length}</span></div>
      ${d.pending_meta.length ? `<table><thead><tr><th>文件名</th><th>目录</th><th>格式</th></tr></thead><tbody>${d.pending_meta.map(b => `<tr class="clickable" data-book="${b.id}"><td>${esc(b.stem)}</td><td class="muted">${esc(dirText(b.folder_rel_path))}</td><td><span class="tag fmt">${esc(b.primary_format || '')}</span></td></tr>`).join('')}</tbody></table>` : '<div class="muted">全部图书已有元数据</div>'}</div>
    <div class="panel"><div class="issue-head"><h3>仅文件名解析（建议核对）</h3><span class="tag ${d.parsed_meta.length ? 'warn' : 'ok'}">${d.parsed_meta.length}</span></div>
      ${d.parsed_meta.length ? `<table><thead><tr><th>书名</th><th>作者</th><th>格式</th></tr></thead><tbody>${d.parsed_meta.map(b => `<tr class="clickable" data-book="${b.id}"><td>${esc(b.title)}</td><td>${esc(b.authors_text || '')}</td><td><span class="tag fmt">${esc(b.primary_format || '')}</span></td></tr>`).join('')}</tbody></table>` : '<div class="muted">无</div>'}</div>
    <div class="panel"><div class="issue-head"><h3>已丢失（文件被移走或删除）</h3><span class="tag ${d.missing.length ? 'err' : 'ok'}">${d.missing.length}</span></div>
      ${d.missing.length ? `<table><thead><tr><th>书名</th><th>原目录</th><th>丢失时间</th></tr></thead><tbody>${d.missing.map(b => `<tr class="clickable" data-book="${b.id}"><td>${esc(b.title)}</td><td class="muted">${esc(b.folder_rel_path || '')}</td><td class="muted">${esc(fmtTime(b.missing_since))}</td></tr>`).join('')}</tbody></table>` : '<div class="muted">没有丢失条目</div>'}</div>
    <div class="panel"><div class="issue-head"><h3>重复内容（同指纹）</h3><span class="tag ${d.duplicates.length ? 'warn' : 'ok'}">${d.duplicates.length} 组</span></div>
      ${dupRows || '<div class="muted">没有发现重复内容</div>'}</div>`;
  document.querySelectorAll('#issues tr.clickable').forEach(tr => tr.addEventListener('click', () => openDrawer(Number(tr.dataset.book))));
}

/* ---------------------------------------------------------------- 同步 */
async function doSync() {
  if (READONLY) { toast('静态快照为只读模式，无法触发同步', 3200); return; }
  const btn = $('#syncBtn'); btn.disabled = true; btn.textContent = '同步中…';
  try {
    const r = await api('/api/sync', {method: 'POST', body: JSON.stringify({library_id: S.libId})});
    if (!r.ok) { toast(r.message || '同步被跳过'); return; }
    const libs = r.summary.libraries || [];
    const total = libs.reduce((n, l) => n + Object.values(l.counts || {}).reduce((a, b) => a + b, 0), 0);
    const pend = libs.reduce((n, l) => n + (l.pending || 0), 0);
    toast(`同步完成：${total} 条变更，自动应用 ${r.summary.applied} 条，待确认 ${pend} 条`, 4200);
    await reloadAll();
  } catch (e) { toast('同步失败：' + e.message, 4000); }
  finally { btn.disabled = false; btn.textContent = '立即同步'; }
}

init().catch(e => { console.error(e); toast('初始化失败：' + e.message, 6000); });
