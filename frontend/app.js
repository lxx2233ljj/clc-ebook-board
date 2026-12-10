/* ============================================================
   中图法电子书看板 · 前端逻辑（原生 JS，无框架、无外部依赖）
   ============================================================ */
const S = {
  libs: [], libId: null, tab: 'dash', dim: 'category', view: 'grid',
  sort: 'default', page: 1, pageSize: 48,
  filters: {category_id: null, format: null, author: null, tag: null, publisher: null,
            year_from: null, year_to: null, status: 'active', meta_status: null, q: ''},
  tree: null, facets: null, books: null, total: 0,
  expanded: new Set(), catMap: {},
  batchId: null, batchChosen: false, evtLimit: 300,
  dash: null, overview: null, changes: null, issues: null, settings: null,
  sel: new Set(), selecting: false, jobs: [], extractTimer: null,
};

/* 静态快照模式：scripts/build_snapshot.py 注入 window.__SNAP__，界面只读 */
const SNAP = window.__SNAP__ || null;
const READONLY = !!SNAP;

const $ = (s) => document.querySelector(s);
const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html !== undefined) e.innerHTML = html; return e; };
const esc = (s) => String(s ?? '').replace(/[&<>\"]/g, c => ({'&': '&amp;','<': '&lt;','>': '&gt;','\"': '&quot;'}[c]));
const fmtSize = (n) => { n = n || 0; if (n < 1024) return n + ' B'; if (n < 1048576) return (n/1024).toFixed(1) + ' KB'; if (n < 1073741824) return (n/1048576).toFixed(1) + ' MB'; return (n/1073741824).toFixed(2) + ' GB'; };
// 长路径只在界面上缩成「…/末三级」，完整路径放 title
const shortPath = (p) => {
  if (!p) return '';
  let s = String(p).replace(/^\/home\/[^/]+/, '~');
  const parts = s.split('/').filter(Boolean);
  if (parts.length > 4) s = '…/' + parts.slice(-3).join('/');
  return s;
};
// 完整路径，斜杠后插入换行机会，避免把数字硬切开
const pathWbr = (p) => esc(p).replace(/\//g, '/<wbr>');
const fmtTime = (s) => { if (!s) return '—'; const m = String(s).match(/^(\d{4})-(\d{2}-\d{2})T(\d{2}:\d{2})/); return m ? `${m[2]} ${m[3]}` : String(s); };

/* 封面：优先真实抽取出来的封面图，没有则回退到后端生成的 SVG 书脊 */
function coverUrl(b) {
  if (SNAP) return null;
  return b.has_cover ? `/api/cover/${b.id}.img?v=${encodeURIComponent(b.updated_at || '')}`
                     : `/api/cover/${b.id}.svg`;
}
const coverHtml = (b) => {
  if (SNAP && window.__SNAP_COVER__) return `<div class="cover-svg">${window.__SNAP_COVER__(b)}</div>`;
  return `<img loading="lazy" src="${coverUrl(b)}" alt="">`;
};
const coverBig = (b) => {
  if (SNAP && window.__SNAP_COVER__) return `<div class="cover cover-svg">${window.__SNAP_COVER__(b)}</div>`;
  return `<img class="cover" src="${coverUrl(b)}" alt="">`;
};

const META_NAMES = {seed: '已补全（种子）', fetched: '已补全（在线）', manual: '人工编辑',
  embedded: '已提取（内嵌）', parsed: '仅文件名解析', pending: '待补全'};
const TYPE_NAMES = {dir_added: '新增目录', dir_removed: '目录消失', dir_renamed: '目录改名',
  dir_moved: '目录移动', dir_restored: '目录恢复', file_added: '新增文件', file_removed: '文件消失',
  file_moved: '文件移动', file_modified: '文件修改', file_restored: '文件恢复'};
const TRIGGER_NAMES = {manual: '手动', timer: '定时', startup: '启动', settings: '改配置'};
const DEC_NAMES = {auto_applied: '自动应用', pending: '待确认', confirmed: '人工确认',
  ignored: '已忽略', rolled_back: '已回滚', stale: '已失效'};
const countsText = (counts) => {
  let c = counts;
  if (typeof c === 'string') { try { c = JSON.parse(c); } catch (e) { c = {}; } }
  const parts = Object.entries(c || {}).map(([k, v]) => `${TYPE_NAMES[k] || k} ${v}`);
  return parts.join('，') || '无变更';
};

/* 请求竞态守卫 */
const _seq = {books: 0, facets: 0, tree: 0, dash: 0, changes: 0, issues: 0, settings: 0};
const guard = (name) => { const n = ++_seq[name]; return () => n === _seq[name]; };

async function api(path, opts) {
  const res = await fetch(path, Object.assign({headers: {'Content-Type': 'application/json'}}, opts));
  if (!res.ok) { let t = await res.text(); try { t = JSON.parse(t).detail || t; } catch (e) {} throw new Error(t || res.statusText); }
  return res.json();
}

function toast(msg, ms = 2800) {
  const t = $('#toast'); t.textContent = msg; t.classList.remove('hidden');
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add('hidden'), ms);
}
const safe = (p) => Promise.resolve(p).catch(e => { console.error(e); toast('操作失败：' + e.message, 4200); });

/* ---------------------------------------------------------------- 弹窗 */
function openModal(html, onMount) {
  const m = $('#modal');
  m.innerHTML = `<div class="modal-box">${html}</div>`;
  m.classList.remove('hidden');
  m.onclick = (e) => { if (e.target === m) closeModal(); };
  if (onMount) onMount(m.querySelector('.modal-box'));
}
function closeModal() { const m = $('#modal'); m.classList.add('hidden'); m.innerHTML = ''; }

/* ---------------------------------------------------------------- 初始化 */
async function init() {
  bindEvents();
  await refreshLibs();
  const saved = Number(localStorage.getItem('libId'));
  S.libId = S.libs.some(l => l.id === saved) ? saved : (S.libs[0] ? S.libs[0].id : null);
  $('#libSelect').value = S.libId;
  if (!S.libId) {
    $('#dash').innerHTML = '<div class="panel">还没有书库。到「设置」里添加一个书库位置就能开始了。</div>';
  }
  await loadSettings();          // 先拿到 calibre 状态与转换格式，详情页按钮据此启用
  await loadDash();
  await Promise.all([loadTree(), loadFacets(), loadBooks()]);
}

async function refreshLibs() {
  S.libs = await api('/api/libraries');
  const sel = $('#libSelect');
  const cur = S.libId;
  sel.innerHTML = '';
  S.libs.forEach(l => {
    const o = el('option'); o.value = l.id;
    o.textContent = `${l.name}（${l.book_count} 本）`;
    sel.appendChild(o);
  });
  if (cur) sel.value = cur;
  refreshBadge();
}

function refreshBadge() {
  const lib = S.libs.find(l => l.id === S.libId);
  const n = lib ? lib.pending : 0;
  const b = $('#pendingBadge');
  b.textContent = n; b.classList.toggle('hidden', !n);
}

function bindEvents() {
  $('#brandHome').addEventListener('click', (e) => { e.preventDefault(); switchTab('dash'); });
  $('#libSelect').addEventListener('change', async (e) => {
    S.libId = Number(e.target.value); localStorage.setItem('libId', S.libId);
    S.evtFilter = null; S.batchId = null; S.batchChosen = false;
    clearSelection(); resetFilters(false);
    await Promise.all([loadTree(), loadFacets(), loadBooks(), loadDash()]);
    if (S.tab === 'changes') await loadChanges();
    if (S.tab === 'issues') await loadIssues();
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
  $('#selectModeBtn').addEventListener('click', () => toggleSelectMode());
  $('#syncBtn').addEventListener('click', doSync);
  $('#heroSync').addEventListener('click', doSync);
  $('#heroExtract').addEventListener('click', () => startExtract({only_missing: true}));
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { closeDrawer(); closeModal(); }
  });
}

function resetFilters(clearQ) {
  S.filters = {category_id: null, format: null, author: null, tag: null, publisher: null,
               year_from: null, year_to: null, status: 'active', meta_status: null, q: ''};
  if (clearQ) $('#q').value = '';
  S.page = 1; S.batchId = null; S.batchChosen = false; S.evtLimit = 300;
}

function switchTab(tab) {
  S.tab = tab;
  document.querySelectorAll('#tabs button').forEach(b => b.classList.toggle('active', b.dataset.tab === tab));
  document.querySelectorAll('.tab').forEach(s => s.classList.toggle('active', s.id === 'tab-' + tab));
  window.scrollTo({top: 0, behavior: 'smooth'});
  if (tab === 'dash') loadDash();
  if (tab === 'changes') loadChanges();
  if (tab === 'issues') loadIssues();
  if (tab === 'settings') loadSettings();
  if (tab !== 'browse') { S.selecting = false; document.body.classList.remove('selecting'); renderBatchBar(); }
}

/* ---------------------------------------------------------------- 数据加载 */
function qs(extra = {}) {
  const f = Object.assign({library_id: S.libId}, S.filters, extra);
  const p = new URLSearchParams();
  Object.entries(f).forEach(([k, v]) => { if (v !== null && v !== undefined && v !== '') p.set(k, v); });
  return p.toString();
}

async function loadTree() {
  if (!S.libId) return;
  const fresh = guard('tree');
  let d;
  try { d = await api(`/api/tree?library_id=${S.libId}&only_filled=1`); }
  catch (e) { if (fresh()) toast('加载目录树失败：' + e.message, 4200); return; }
  if (!fresh()) return;
  S.tree = d.roots;
  S.catMap = {};
  const walk = (n, parent) => { n._parent = parent; S.catMap[n.id] = n; (n.children || []).forEach(c => walk(c, n)); };
  S.tree.forEach(n => walk(n, null));
  // 默认只展开第一层，避免一屏全是树
  S.expanded = new Set(S.tree.map(n => n.id));
  if (S.filters.category_id && S.catMap[S.filters.category_id]) expandTo(S.filters.category_id);
  renderDimPanel();
}

/* 展开到某个节点：只保留祖先链展开，其他全部收起 */
function expandTo(catId) {
  const chain = [];
  let n = S.catMap[catId];
  while (n) { chain.push(n.id); n = n._parent; }
  S.expanded = new Set(chain);   // 选中节点本身保持展开，方便继续下钻
}

async function loadFacets() {
  if (!S.libId) return;
  const fresh = guard('facets');
  let d;
  try { d = await api('/api/facets?' + qs()); }
  catch (e) { if (fresh()) toast('加载筛选项失败：' + e.message, 4200); return; }
  if (!fresh()) return;
  S.facets = d;
  renderDimPanel();
  renderChips();
}

async function loadBooks() {
  if (!S.libId) return;
  const fresh = guard('books');
  $('#list').classList.add('loading');
  try {
    const d = await api('/api/books?' + qs({sort: S.sort, page: S.page, page_size: S.pageSize}));
    if (!fresh()) return;
    S.books = d.items; S.total = d.total;
    renderCrumbs(); renderChips(); renderList(); renderPager();
    $('#resultCount').textContent = `共 ${d.total} 本`;
  } catch (e) {
    if (fresh()) toast('加载图书失败：' + e.message, 4200);
  } finally {
    if (fresh()) $('#list').classList.remove('loading');
  }
}

/* ---------------------------------------------------------------- 侧栏 */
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
      const d = el('div', 'dim-item' + (S.filters.meta_status === it.name ? ' active' : ''));
      d.innerHTML = `<span class="nm">${META_NAMES[it.name] || it.name}</span><span class="cnt">${it.count}</span>`;
      d.addEventListener('click', () => {
        S.filters.meta_status = S.filters.meta_status === it.name ? null : it.name;
        S.page = 1; loadFacets(); loadBooks();
      });
      p.appendChild(d);
    });
  }
}

/* 目录树：只渲染有书的节点；选中一个目录后自动收起其它分支 */
function renderTreePanel(p) {
  if (!S.tree) { p.appendChild(el('div', 'dim-empty', '暂无目录')); return; }
  const all = el('div', 'dim-item' + (S.filters.category_id ? '' : ' active'));
  all.innerHTML = `<span class="nm">全部目录</span><span class="cnt">${S.total || ''}</span>`;
  all.addEventListener('click', () => {
    S.filters.category_id = null; S.page = 1;
    S.expanded = new Set(S.tree.map(n => n.id));
    renderDimPanel(); loadFacets(); loadBooks();
  });
  p.appendChild(all);

  const build = (nodes, container) => {
    nodes.forEach(n => {
      const wrap = el('div', 'tree-node');
      const hasKids = n.children && n.children.length;
      const open = S.expanded.has(n.id);
      const row = el('div', 'tree-row' + (S.filters.category_id === n.id ? ' active' : '') +
        (n.status === 'missing' ? ' missing' : ''));
      row.innerHTML = `<span class="tw">${hasKids ? (open ? '▾' : '▸') : '·'}</span><span class="nm"></span><span class="cnt">${n.total_count}</span>`;
      row.querySelector('.nm').textContent = n.display_name || n.name;
      row.addEventListener('click', (e) => {
        const onTwist = e.target.classList.contains('tw');
        if (onTwist && hasKids) {
          if (open) S.expanded.delete(n.id); else S.expanded.add(n.id);
          renderDimPanel(); return;
        }
        const same = S.filters.category_id === n.id;
        S.filters.category_id = same ? null : n.id;
        if (!same) { expandTo(n.id); if (hasKids) S.expanded.add(n.id); }
        else { S.expanded = new Set(S.tree.map(x => x.id)); }
        S.page = 1; renderDimPanel(); loadFacets(); loadBooks();
      });
      wrap.appendChild(row);
      if (hasKids && open) {
        const kids = el('div', 'tree-children');
        build(n.children, kids);
        wrap.appendChild(kids);
      }
      container.appendChild(wrap);
    });
  };
  const box = el('div');
  build(S.tree, box);
  p.appendChild(box);
}

/* ---------------------------------------------------------------- 内容区 */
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
  if (f.status && f.status !== 'active') parts.push('状态：已丢失');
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
  if (f.status && f.status !== 'active') add('状态：已丢失', () => { f.status = 'active'; });
  if (f.q) add('搜索：' + f.q, () => { f.q = ''; $('#q').value = ''; });
}

function metaTag(b) {
  const map = {seed: ['已补全', 'ok'], fetched: ['已补全', 'ok'], manual: ['人工编辑', 'ok'],
               embedded: ['内嵌元数据', 'ok'], parsed: ['仅解析', 'warn'], pending: ['待补全', 'err']};
  const m = map[b.meta_status] || [b.meta_status, ''];
  return `<span class="tag ${m[1]}">${m[0]}</span>`;
}

function toggleSelectMode(on) {
  S.selecting = on === undefined ? !S.selecting : !!on;
  if (!S.selecting) S.sel.clear();
  document.body.classList.toggle('selecting', S.selecting);
  $('#selectModeBtn').classList.toggle('primary', S.selecting);
  $('#selectModeBtn').textContent = S.selecting ? '退出多选' : '多选';
  renderList(); renderBatchBar();
}

function clearSelection() { S.sel.clear(); renderList(); renderBatchBar(); }

function togglePick(id) {
  if (S.sel.has(id)) S.sel.delete(id); else S.sel.add(id);
  const card = document.querySelector(`.card[data-id="${id}"]`);
  if (card) card.classList.toggle('picked', S.sel.has(id));
  renderBatchBar();
}

function renderBatchBar() {
  const bar = $('#batchbar');
  if (!S.selecting || !S.sel.size) { bar.classList.add('hidden'); bar.innerHTML = ''; return; }
  bar.classList.remove('hidden');
  bar.innerHTML = `<span class="cnt">已选 ${S.sel.size} 本</span>
    <button class="btn small primary" id="bEdit">批量改元数据</button>
    <button class="btn small ghost" id="bExtract">提取封面/元数据</button>
    <button class="btn small ghost" id="bConvert">转换格式</button>
    <button class="btn small ghost" id="bClear">清空</button>`;
  bar.querySelector('#bEdit').addEventListener('click', openBatchEdit);
  bar.querySelector('#bExtract').addEventListener('click', () => startExtract({ids: [...S.sel]}));
  bar.querySelector('#bConvert').addEventListener('click', openBatchConvert);
  bar.querySelector('#bClear').addEventListener('click', clearSelection);
}

function renderList() {
  const box = $('#list');
  box.className = 'list ' + S.view + (S.selecting ? ' selecting' : '');
  box.innerHTML = '';
  if (!S.books || !S.books.length) { box.innerHTML = '<div class="empty">没有符合条件的图书</div>'; return; }
  if (S.view === 'grid') {
    S.books.forEach(b => {
      const c = el('div', 'card' + (S.sel.has(b.id) ? ' picked' : ''));
      c.dataset.id = b.id;
      c.innerHTML = `<div class="pick"></div><div class="cover-wrap">${coverHtml(b)}</div>
        <div class="t"></div><div class="a"></div>
        <div class="m">${(b.formats || []).map(f => `<span class="tag fmt">${esc(f)}</span>`).join('')}
        ${b.pub_year ? `<span class="tag">${b.pub_year}</span>` : ''}${metaTag(b)}
        ${b.status === 'missing' ? '<span class="tag err">已丢失</span>' : ''}</div>`;
      c.querySelector('.t').textContent = b.title || b.stem;
      c.querySelector('.a').textContent = b.authors_text || '—';
      c.addEventListener('click', (e) => {
        if (S.selecting) { e.preventDefault(); togglePick(b.id); return; }
        openDrawer(b.id);
      });
      box.appendChild(c);
    });
  } else {
    const wrap = el('div', 'data-table');
    const t = el('table');
    t.innerHTML = `<thead><tr>${S.selecting ? '<th></th>' : ''}<th>书名</th><th>作者</th><th>出版社</th>
      <th class="num">年份</th><th>格式</th><th>目录</th><th>元数据</th></tr></thead><tbody></tbody>`;
    const tb = t.querySelector('tbody');
    S.books.forEach(b => {
      const tr = el('tr', 'clickable');
      tr.innerHTML = `${S.selecting ? `<td><input type="checkbox" ${S.sel.has(b.id) ? 'checked' : ''}></td>` : ''}
        <td></td><td></td><td></td><td class="num">${b.pub_year || '—'}</td>
        <td>${(b.formats || []).map(f => `<span class="tag fmt">${esc(f)}</span>`).join(' ')}</td>
        <td class="muted"></td><td>${metaTag(b)}${b.status === 'missing' ? ' <span class="tag err">已丢失</span>' : ''}</td>`;
      const off = S.selecting ? 1 : 0;
      tr.children[off].textContent = b.title || b.stem;
      tr.children[off + 1].textContent = b.authors_text || '—';
      tr.children[off + 2].textContent = b.publisher || '—';
      tr.children[off + 5].textContent = (b.folder_rel_path || '').split('/').slice(-2).join(' / ');
      const cb = tr.querySelector('input[type=checkbox]');
      if (cb) cb.addEventListener('click', (e) => { e.stopPropagation(); togglePick(b.id); });
      tr.addEventListener('click', () => { if (S.selecting) togglePick(b.id); else openDrawer(b.id); });
      tb.appendChild(tr);
    });
    wrap.appendChild(t);
    box.appendChild(wrap);
  }
}

function renderPager() {
  const p = $('#pager'); p.innerHTML = '';
  const pages = Math.max(1, Math.ceil(S.total / S.pageSize));
  if (pages <= 1) return;
  const mk = (label, page, disabled) => {
    const b = el('button', '', label); b.disabled = disabled;
    b.addEventListener('click', () => { S.page = page; loadBooks(); window.scrollTo({top: 0, behavior: 'smooth'}); });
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
  catch (e) { toast('打开图书详情失败：' + e.message, 4200); return; }
  const b = d.book, dr = $('#drawer');
  const tagsHtml = d.tags.map(t => `<span class="chip">${esc(t.name)}${READONLY ? '' : `<span class="x" data-tag="${esc(t.name)}">×</span>`}</span>`).join('');
  const calOk = !READONLY && S.settings && S.settings.calibre && S.settings.calibre.ok;
  dr.innerHTML = `<span class="close" id="closeDrawer">×</span>
    ${coverBig(b)}
    <h2></h2>
    <div class="muted" id="dAuthor"></div>
    <div style="margin-top:10px">${metaTag(b)}${b.status === 'missing' ? ' <span class="tag err">已丢失</span>' : ''}
      ${b.has_cover ? '<span class="tag ok">有封面</span>' : '<span class="tag warn">无封面</span>'}</div>
    <div class="sec"><h4>基本信息</h4>
      <div class="kv">
        <span class="k">出版社</span><span>${esc(b.publisher || '—')}</span>
        <span class="k">出版年份</span><span>${b.pub_year || '—'}</span>
        <span class="k">ISBN</span><span>${esc(b.isbn || '—')}</span>
        <span class="k">语言</span><span>${esc(b.language || '—')}</span>
        <span class="k">元数据来源</span><span>${esc(b.meta_source || '—')}</span>
        <span class="k">所在书库</span><span>${esc(d.library ? d.library.name : '')}</span>
        <span class="k">所在目录</span><span style="word-break:break-all">${esc(b.folder_rel_path || '（库根目录）')}</span>
        <span class="k">主格式</span><span>${esc((b.primary_format || '').toUpperCase() || '—')}</span>
      </div>
      <div style="margin-top:10px" class="muted">${esc(b.summary || '暂无简介')}</div>
    </div>
    <div class="sec"><h4>标签</h4>
      <div class="chips" id="dTags">${tagsHtml || '<span class="muted">暂无标签</span>'}</div>
      ${READONLY ? '' : '<div class="field-row" style="margin-top:10px"><div class="field" style="margin:0"><input type="text" id="newTag" placeholder="新增标签，回车确认"></div><button class="btn small" id="addTag">添加</button></div>'}
    </div>
    <div class="sec"><h4>文件（${d.files.length}）</h4>
      ${d.files.map(f => `<div class="file-row"><span class="tag fmt">${esc(f.format)}</span>
        <span style="word-break:break-all">${esc(f.rel_path)}</span>
        <span class="sz">${fmtSize(f.size_bytes)}${f.status === 'missing' ? ' · 已丢失' : ''}</span>
        ${f.status === 'active' && !READONLY ? `<a class="btn tiny" href="/api/files/${f.id}/download">下载</a>` : ''}</div>`).join('')}
    </div>
    ${READONLY ? '<div class="sec"><h4>操作</h4><div class="muted">静态快照为只读模式：编辑、提取封面、格式转换需在部署后的系统里操作。</div></div>' : `<div class="sec"><h4>操作</h4>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn small" id="editBtn">编辑信息</button>
        <button class="btn small" id="extractBtn">提取封面与元数据</button>
        <button class="btn small" id="convertBtn" ${calOk ? '' : 'disabled'}>转换为…</button>
        <button class="btn small ghost" id="fetchBtn">在线抓取</button>
      </div>
      <div id="editBox" class="hidden" style="margin-top:14px">
        <div class="field"><label>书名</label><input id="eTitle" value="${esc(b.title || '')}"></div>
        <div class="field"><label>作者（顿号分隔）</label><input id="eAuthors" value="${esc(b.authors_text || '')}"></div>
        <div class="field-row">
          <div class="field"><label>出版社</label><input id="ePub" value="${esc(b.publisher || '')}"></div>
          <div class="field"><label>年份</label><input type="number" id="eYear" value="${b.pub_year || ''}"></div>
        </div>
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
  dr.scrollTop = 0;

  dr.querySelector('#closeDrawer').addEventListener('click', closeDrawer);
  if (READONLY) return;
  dr.querySelectorAll('#dTags .x').forEach(x => x.addEventListener('click', async () => {
    const names = d.tags.map(t => t.name).filter(n => n !== x.dataset.tag);
    try {
      await api(`/api/books/${b.id}`, {method: 'PATCH', body: JSON.stringify({tags: names})});
      toast('已移除标签'); openDrawer(b.id); loadFacets(); loadBooks();
    } catch (e) { toast('移除标签失败：' + e.message, 4200); }
  }));
  const addTag = async () => {
    const v = dr.querySelector('#newTag').value.trim(); if (!v) return;
    const names = d.tags.map(t => t.name).concat([v]);
    try {
      await api(`/api/books/${b.id}`, {method: 'PATCH', body: JSON.stringify({tags: names})});
      toast('已添加标签'); openDrawer(b.id); loadFacets(); loadBooks();
    } catch (e) { toast('添加标签失败：' + e.message, 4200); }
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
    } catch (e) { toast('保存失败：' + e.message, 4200); }
  });
  dr.querySelector('#extractBtn').addEventListener('click', async () => {
    toast('正在读取电子书内嵌信息…', 6000);
    try {
      const r = await api(`/api/books/${b.id}/extract?force=1&cover=1`, {method: 'POST'});
      if (r.ok) toast('已提取：' + (r.fields || []).join('、') + (r.cover ? '（含封面）' : ''), 4000);
      else toast('未取到内嵌信息：' + (r.error || '未知原因'), 4200);
      openDrawer(b.id); loadBooks();
    } catch (e) { toast('提取失败：' + e.message, 4200); }
  });
  const cbtn = dr.querySelector('#convertBtn');
  if (cbtn) cbtn.addEventListener('click', () => openConvertDialog([b.id]));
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
