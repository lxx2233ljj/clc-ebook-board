/* ---------------------------------------------------------------- 看板 / 提取 / 批量 / 转换 / 变更 / 建议
   与 app.js 同处全局作用域，按顺序在 index.html 里引入即可。 */
/* ---------------------------------------------------------------- 数据看板 */
function bars(items, labelKey = 'name', valKey = 'count', top = 12) {
  const list = items.slice(0, top);
  if (!list.length) return '<div class="muted">暂无数据</div>';
  const max = Math.max(1, ...list.map(i => i[valKey]));
  return `<div class="bars">${list.map(i => `<div class="bar"><span class="nm" title="${esc(i[labelKey])}">${esc(i[labelKey])}</span>
    <span class="track"><span class="fill" style="width:${i[valKey] / max * 100}%"></span></span>
    <span class="val">${i[valKey]}</span></div>`).join('')}</div>`;
}

const DONUT_COLORS = ['#7cb9a8', '#85cdca', '#e8a87c', '#dfc57b', '#c38d94', '#b8a7d9', '#a8c9a0'];

function donut(items, size = 150) {
  const total = items.reduce((s, i) => s + i.count, 0) || 1;
  const colors = DONUT_COLORS;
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
    <circle cx="${cx}" cy="${cy}" r="${r * 0.58}" fill="#fffdf6"/>
    <text x="${cx}" y="${cy + 6}" text-anchor="middle" font-size="18" font-weight="600" fill="#5a4a3a">${total}</text></svg>`;
}

function columns(items, labelKey = 'name') {
  if (!items.length) return '<div class="muted">暂无年份数据</div>';
  const max = Math.max(1, ...items.map(i => i.count));
  return `<div class="cols">${items.map(i => `<div class="col" title="${esc(i[labelKey])}：${i.count}">
    <span>${i.count}</span>
    <span class="b" style="height:${Math.max(3, i.count / max * 78)}px"></span>
    <span class="l">${esc(i[labelKey])}</span></div>`).join('')}</div>`;
}

async function loadDash() {
  const fresh = guard('dash');
  let ov = null, st = null;
  try {
    ov = await api('/api/overview');
    if (S.libId) st = await api(`/api/stats?library_id=${S.libId}`);
  } catch (e) { if (fresh()) toast('加载看板失败：' + e.message, 4200); return; }
  if (!fresh()) return;
  S.overview = ov; S.dash = st;
  renderDash();
}

function renderDash() {
  const ov = S.overview; if (!ov) return;
  const t = ov.totals;
  const lib = S.libs.find(l => l.id === S.libId);
  const st = S.dash;
  const c = st ? st.cards : null;

  const kpi = (v, k, cls) => `<div class="kpi ${cls || ''}"><div class="v">${v}</div><div class="k">${k}</div></div>`;
  const libCards = ov.libraries.map(l => `
    <div class="lib-card" data-lib="${l.id}">
      <div class="lc-name"><span class="dot" style="background:${esc(l.color || '#7cb9a8')}"></span>${esc(l.name)}
        ${l.path_ok ? '' : '<span class="tag err">路径不可用</span>'}</div>
      <div class="lc-meta" title="${esc(l.path)}">${esc(shortPath(l.path))}</div>
      <div class="lc-nums">
        <div><b>${l.books}</b><span>图书</span></div>
        <div><b>${l.files}</b><span>文件</span></div>
        <div><b>${fmtSize(l.size_bytes)}</b><span>占用</span></div>
        <div><b>${l.covers}</b><span>封面</span></div>
      </div>
      <div class="lc-bar">
        <div class="progress"><i style="width:${l.meta_rate}%"></i></div>
        <div class="inline-note" style="margin-top:6px">元数据 ${l.meta_rate}% · 封面 ${l.cover_rate}%${l.pending ? ' · ' + l.pending + ' 条待确认' : ''}</div>
      </div>
      <div class="lc-foot">
        <button class="btn tiny" data-goto="${l.id}">进入书库</button>
        <span class="inline-note">最近同步 ${esc(fmtTime(l.last_sync_at))}</span>
      </div>
    </div>`).join('');

  const detail = st ? `
    <div class="sec-head"><h2>${esc(lib ? lib.name : '当前书库')}</h2>
      <span class="muted">${c.books} 本 · ${c.dirs} 个分类目录 · 最近同步 ${esc(fmtTime(st.library.last_sync_at))}</span></div>
    <div class="grid2">
      <div class="panel"><h3>顶层分类分布 <span class="hint">中图法大类</span></h3>${bars(st.cat_dist, 'name', 'count', 14)}</div>
      <div class="panel"><h3>格式分布</h3><div class="donut-wrap">${donut(st.fmt_dist)}
        <div class="legend">${st.fmt_dist.map((f, i) => `<span><i style="background:${DONUT_COLORS[i % 7]}"></i>${esc(f.name)} · ${f.count} 个 · ${fmtSize(f.bytes)}</span>`).join('') || '<span class="muted">暂无文件</span>'}</div></div></div>
      <div class="panel"><h3>作者 TOP 10</h3>${bars(st.author_top)}</div>
      <div class="panel"><h3>出版年份分布</h3>${columns(st.year_dist)}</div>
      <div class="panel"><h3>元数据与封面覆盖</h3>
        <div class="kv">
          <span class="k">元数据完整度</span><span>${c.meta_rate}%（${c.meta_filled}/${c.books}）</span>
          <span class="k">已提取封面</span><span>${c.covers} 本（${c.cover_rate}%）</span>
        </div>
        <div class="progress" style="margin-top:10px"><i style="width:${c.meta_rate}%"></i></div>
        <div class="inline-note" style="margin-top:8px">${st.meta_dist.map(m => `${META_NAMES[m.name] || m.name} ${m.count}`).join(' · ') || '暂无数据'}</div>
        <div style="margin-top:16px;display:flex;gap:8px;flex-wrap:wrap">
          <button class="btn small primary" id="dashExtract">补齐封面与元数据</button>
          <button class="btn small ghost" id="dashIssues">查看整理建议</button>
        </div>
      </div>
      <div class="panel"><h3>目录结构体检</h3>
        <div class="kv">
          <span class="k">层级深度</span><span>${st.depth_dist.map(x => `第${x.name}层 ${x.count} 个`).join('，') || '—'}</span>
          <span class="k">散落未分类</span><span>${c.loose} 本</span>
          <span class="k">空目录</span><span>${c.empty_dirs} 个</span>
          <span class="k">重复内容组</span><span>${c.duplicates} 组</span>
          <span class="k">藏书最多目录</span><span>${st.biggest_dirs.map(x => `${esc(x.name)}(${x.count})`).join('、') || '—'}</span>
        </div></div>
      <div class="panel"><h3>同步健康度</h3>
        <div class="kv">
          <span class="k">变更事件</span><span>${st.evt_types.map(e => `${TYPE_NAMES[e.name] || esc(e.name)} ${e.count}`).join('，') || '无'}</span>
          <span class="k">处置分布</span><span>${st.decisions.map(x => `${DEC_NAMES[x.name] || x.name} ${x.count}`).join('，') || '无'}</span>
        </div>
        <table style="margin-top:12px"><thead><tr><th>批次</th><th>触发</th><th>时间</th><th>变更</th></tr></thead><tbody>
        ${st.batches.map(b => `<tr><td>#${b.id}</td><td>${esc(TRIGGER_NAMES[b.trigger] || b.trigger)}</td>
          <td class="muted">${esc(fmtTime(b.started_at))}</td><td class="muted">${esc(countsText(b.counts))}</td></tr>`).join('') || '<tr><td colspan="4" class="muted">还没有同步记录</td></tr>'}
        </tbody></table></div>
    </div>` : '<div class="panel">还没有可展示的书库数据，先去「设置」添加书库并同步一次。</div>';

  const ex = ov.running || {};
  const runningNote = ex.running
    ? `<div class="panel" style="background:linear-gradient(160deg,#fff6e6,#f8ecd4)">
         <h3>正在提取封面与元数据 <span class="hint">${ex.done}/${ex.total}</span></h3>
         <div class="progress"><i style="width:${ex.total ? ex.done / ex.total * 100 : 0}%"></i></div>
         <div class="inline-note" style="margin-top:8px">成功 ${ex.ok} · 失败 ${ex.failed}${ex.message ? ' · ' + esc(ex.message) : ''}</div>
       </div>` : '';

  $('#dash').innerHTML = `
    <div class="kpis">
      ${kpi(t.books, '总藏书（册）')}
      ${kpi(t.files, '文件数')}
      ${kpi(fmtSize(t.size_bytes), '占用空间', 'calm')}
      ${kpi(t.covers + ' / ' + t.books, '已提取封面', 'calm')}
      ${kpi(t.meta_rate + '%', '元数据完整度', 'accent')}
      ${kpi(t.pending, '待确认变更', t.pending ? 'accent' : '')}
      ${kpi(t.missing, '已丢失', t.missing ? 'rose' : '')}
      ${kpi(ov.calibre && ov.calibre.ok ? '可用' : '未装', 'calibre 转换引擎', ov.calibre && ov.calibre.ok ? 'calm' : 'rose')}
    </div>
    ${runningNote}
    <div>
      <div class="sec-head"><h2>书库总览</h2><span class="muted">${ov.libraries.length} 个书库 · 共 ${t.books} 本</span></div>
      <div class="lib-cards">${libCards || '<div class="panel">还没有书库</div>'}</div>
    </div>
    <div>${detail}</div>`;

  document.querySelectorAll('#dash [data-goto]').forEach(btn => btn.addEventListener('click', () => {
    S.libId = Number(btn.dataset.goto);
    localStorage.setItem('libId', S.libId);
    $('#libSelect').value = S.libId;
    clearSelection();
    Promise.all([loadTree(), loadFacets(), loadBooks(), loadDash()]);
    switchTab('browse');
  }));
  const de = $('#dashExtract'); if (de) de.addEventListener('click', () => startExtract({only_missing: true}));
  const di = $('#dashIssues'); if (di) di.addEventListener('click', () => switchTab('issues'));
}

/* ---------------------------------------------------------------- 提取封面/元数据 */
async function startExtract(body) {
  if (READONLY) { toast('静态快照为只读模式'); return; }
  try {
    const r = await api('/api/extract', {method: 'POST', body: JSON.stringify(body)});
    if (!r.ok) { toast(r.message || '提取任务未能启动'); return; }
    if (!r.queued) { toast(r.message || '没有需要补全的书'); return; }
    toast(`已开始提取 ${r.queued} 本，可在看板查看进度`, 4000);
    pollExtract();
  } catch (e) { toast('提取失败：' + e.message, 4200); }
}

function pollExtract() {
  clearInterval(S.extractTimer);
  S.extractTimer = setInterval(async () => {
    let st;
    try { st = await api('/api/extract/status'); } catch (e) { clearInterval(S.extractTimer); return; }
    if (st.running) {
      if (S.tab === 'dash') renderDash();
      return;
    }
    clearInterval(S.extractTimer);
    toast(`提取完成：成功 ${st.ok} 本，失败 ${st.failed} 本`, 4200);
    await Promise.all([loadBooks(), loadFacets(), refreshLibs()]);
    if (S.tab === 'dash') loadDash();
  }, 1600);
}

/* ---------------------------------------------------------------- 批量编辑 */
function openBatchEdit() {
  const n = S.sel.size;
  openModal(`
    <h3>批量修改元数据</h3>
    <div class="sub">将作用于已选的 ${n} 本书。留空的字段不会改动。</div>
    <div class="field"><label>填写方式</label>
      <select id="bMode">
        <option value="overwrite">覆盖：用下面的值替换原有内容</option>
        <option value="fill">只填空值：原有内容保留</option>
      </select>
    </div>
    <div class="field"><label>书名</label><input type="text" id="bTitle" placeholder="不修改"></div>
    <div class="field"><label>作者（顿号或逗号分隔）</label><input type="text" id="bAuthors" placeholder="不修改"></div>
    <div class="field-row">
      <div class="field"><label>出版社</label><input type="text" id="bPublisher" placeholder="不修改"></div>
      <div class="field"><label>出版年份</label><input type="number" id="bYear" placeholder="不修改"></div>
    </div>
    <div class="field"><label>ISBN</label><input type="text" id="bIsbn" placeholder="不修改"></div>
    <div class="field"><label>简介</label><textarea id="bSummary" rows="3" placeholder="不修改"></textarea></div>
    <div class="field"><label>新增标签（逗号分隔）</label><input type="text" id="bTagsAdd" placeholder="如 计算机, 教材"></div>
    <div class="field"><label>移除标签（逗号分隔）</label><input type="text" id="bTagsDel" placeholder="如 待整理"></div>
    <div class="switch-row">
      <div class="sw-label">同时写回电子书文件
        <small>用 calibre 的 ebook-meta 把元数据写进 epub/pdf/mobi 本体，原文件会被修改</small></div>
      <button class="switch" id="bWrite" type="button"></button>
    </div>
    <div class="modal-actions">
      <button class="btn ghost" id="bCancel">取消</button>
      <button class="btn primary" id="bApply">应用到 ${n} 本</button>
    </div>`, (box) => {
    const sw = box.querySelector('#bWrite');
    sw.addEventListener('click', () => sw.classList.toggle('on'));
    box.querySelector('#bCancel').addEventListener('click', closeModal);
    box.querySelector('#bApply').addEventListener('click', async () => {
      const val = (id) => box.querySelector(id).value.trim();
      const body = {ids: [...S.sel], mode: box.querySelector('#bMode').value, write_back: sw.classList.contains('on')};
      if (val('#bTitle')) body.title = val('#bTitle');
      if (val('#bAuthors')) body.authors = val('#bAuthors');
      if (val('#bPublisher')) body.publisher = val('#bPublisher');
      if (val('#bYear')) body.pub_year = Number(val('#bYear'));
      if (val('#bIsbn')) body.isbn = val('#bIsbn');
      if (val('#bSummary')) body.summary = val('#bSummary');
      const add = val('#bTagsAdd').split(/[,，、]/).map(s => s.trim()).filter(Boolean);
      const del = val('#bTagsDel').split(/[,，、]/).map(s => s.trim()).filter(Boolean);
      if (add.length) body.tags_add = add;
      if (del.length) body.tags_remove = del;
      if (Object.keys(body).length <= 2) { toast('没有填写要修改的内容'); return; }
      try {
        const r = await api('/api/books/batch-update', {method: 'POST', body: JSON.stringify(body)});
        closeModal();
        toast(`已更新 ${r.updated} 本${r.write_back ? `（写回文件 ${r.write_back} 本）` : ''}${r.failed && r.failed.length ? '，失败 ' + r.failed.length + ' 本' : ''}`, 4200);
        clearSelection(); await loadBooks(); await loadFacets(); refreshLibs();
      } catch (e) { toast('批量更新失败：' + e.message, 5000); }
    });
  });
}

/* ---------------------------------------------------------------- 格式转换 */
function openConvertDialog(ids) {
  if (READONLY) { toast('静态快照为只读模式'); return; }
  const targets = (S.settings && S.settings.convert_targets) || ['epub', 'mobi', 'azw3', 'pdf', 'txt'];
  const cal = S.settings && S.settings.calibre;
  if (cal && !cal.ok) {
    openModal(`<h3>还没有可用的转换引擎</h3>
      <div class="sub">格式转换调用 calibre 的 ebook-convert，请先在服务器上安装：</div>
      <div class="modal-list"><div class="it"><span class="path">sudo apt-get install -y calibre</span></div></div>
      <div class="modal-actions"><button class="btn primary" id="cOk">知道了</button></div>`,
      (box) => box.querySelector('#cOk').addEventListener('click', closeModal));
    return;
  }
  openModal(`<h3>转换格式</h3>
    <div class="sub">${ids.length} 本 · 由 calibre 的 ebook-convert 完成，产物保存在服务器的 data/converted 目录，可随时下载。</div>
    <div class="field"><label>目标格式</label>
      <select id="cTarget">${targets.map(t => `<option value="${t}">${t.toUpperCase()}</option>`).join('')}</select>
    </div>
    <div class="modal-actions">
      <button class="btn ghost" id="cCancel">取消</button>
      <button class="btn primary" id="cGo">开始转换</button>
    </div>`, (box) => {
    box.querySelector('#cCancel').addEventListener('click', closeModal);
    box.querySelector('#cGo').addEventListener('click', async () => {
      const target = box.querySelector('#cTarget').value;
      closeModal();
      let ok = 0, queued = 0, fail = 0;
      for (const id of ids) {
        try {
          const r = await api('/api/convert', {method: 'POST', body: JSON.stringify({book_id: id, target})});
          if (r.ok) { ok += 1; if (r.queued) queued += 1; } else fail += 1;
        } catch (e) { fail += 1; }
      }
      toast(`已提交转换：${ok} 个任务${fail ? '，跳过 ' + fail : ''}`, 4200);
      pollJobs();
    });
  });
}

function openBatchConvert() { openConvertDialog([...S.sel]); }

function pollJobs(times = 12) {
  let n = 0;
  const tick = async () => {
    n += 1;
    try { await loadJobs(true); } catch (e) {}
    if (n < times) setTimeout(tick, 2500);
  };
  tick();
}

async function loadJobs(silent) {
  try {
    const d = await api('/api/convert/jobs?limit=30');
    S.jobs = d.items || [];
    if (S.tab === 'settings' && $('#jobList')) renderJobs();
  } catch (e) { if (!silent) toast('加载转换任务失败：' + e.message); }
}

function renderJobs() {
  const box = $('#jobList'); if (!box) return;
  if (!S.jobs.length) { box.innerHTML = '<div class="muted">还没有转换任务</div>'; return; }
  const statusText = {queued: '排队中', running: '转换中', done: '已完成', failed: '失败'};
  box.innerHTML = `<table><thead><tr><th>图书</th><th>转换</th><th>状态</th><th>产物</th><th></th></tr></thead><tbody>
    ${S.jobs.map(j => `<tr>
      <td>${esc(j.book_title || ('#' + j.book_id))}</td>
      <td class="muted">${esc((j.source_format || '').toUpperCase())} → ${esc((j.target || '').toUpperCase())}</td>
      <td><span class="decision ${j.status === 'done' ? 'confirmed' : (j.status === 'failed' ? 'rolled_back' : 'pending')}">${statusText[j.status] || j.status}</span>
        ${j.status === 'failed' ? `<div class="evidence">${esc(j.message || '')}</div>` : ''}</td>
      <td class="muted">${j.out_size ? fmtSize(j.out_size) : '—'}</td>
      <td style="text-align:right">
        ${j.status === 'done' ? `<a class="btn tiny" href="/api/convert/jobs/${j.id}/download">下载</a>
          <button class="btn tiny ghost" data-del="${j.id}">删除</button>` : ''}
      </td></tr>`).join('')}
  </tbody></table>`;
  box.querySelectorAll('[data-del]').forEach(b => b.addEventListener('click', async () => {
    try { await api(`/api/convert/jobs/${b.dataset.del}`, {method: 'DELETE'}); await loadJobs(); } catch (e) { toast(e.message); }
  }));
}

/* ---------------------------------------------------------------- 变更中心 */
// 有待确认事件时默认只看待确认，避免首次导入的历史事件淹没重点
function defFilterOf(d, pending) {
  const f = S.evtFilter || (pending.length ? 'pending' : '');
  if (f === 'pending' && !d.events.some(e => e.decision === 'pending')) return '';
  return f;
}

async function loadChanges() {
  if (!S.libId) return;
  const fresh = guard('changes');
  const q = new URLSearchParams({library_id: S.libId, limit: S.evtLimit});
  if (S.batchId) q.set('batch_id', S.batchId);
  let d;
  try { d = await api('/api/changes?' + q.toString()); }
  catch (e) { if (fresh()) toast('加载变更失败：' + e.message, 4200); return; }
  // 默认落在「全部变更」，配合默认的「待确认」筛选，先看到真正要处理的事
  S.batchChosen = true;
  if (!fresh()) return;
  S.changes = d;
  const bl = $('#batches'); bl.innerHTML = '<h3 style="margin:0 0 4px;font-size:14px">同步批次</h3>';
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
      <h3 style="margin:0;font-size:15px">变更事件（${shown}${truncated ? ' / 共 ' + totalEv : ''}）</h3>
      <span class="muted">待确认 ${pending.length} 条</span>
      <div class="spacer"></div>
      ${READONLY ? '' : `<button class="btn small primary" id="confirmAll" ${pending.length ? '' : 'disabled'}>批量确认（${pending.length}）</button>`}
      <select id="decFilter" class="mini"><option value="">全部状态</option><option value="pending">待确认</option>
        <option value="auto_applied">自动应用</option><option value="confirmed">人工确认</option>
        <option value="ignored">已忽略</option><option value="rolled_back">已回滚</option><option value="stale">已失效</option></select>
    </div>
    ${truncated ? `<div class="evt-more"><span class="muted">仅显示最近 ${shown} 条，共 ${totalEv} 条。</span>
      <button class="btn small" id="moreEvt">再加载 ${Math.min(300, totalEv - shown)} 条</button></div>` : ''}
    <table><thead><tr><th>类型</th><th>路径</th><th>书库</th><th class="num">置信度</th><th>状态</th><th>操作</th></tr></thead>
    <tbody id="evtBody"></tbody></table>`;
  const moreBtn = ev.querySelector('#moreEvt');
  if (moreBtn) moreBtn.addEventListener('click', () => { S.evtLimit += 300; loadChanges(); });
  const body = ev.querySelector('#evtBody');
  const renderRows = (filter) => {
    body.innerHTML = '';
    d.events.filter(e => !filter || e.decision === filter).forEach(e => {
      const tr = el('tr');
      const showPath = (p) => (p || '').replace('__uncategorized__', '未分类');
      const pathTxt = showPath(e.old_path) + (e.new_path && e.new_path !== e.old_path ? ' → ' + showPath(e.new_path) : '');
      const evd = e.evidence || {};
      const matchNames = {fingerprint: '目录指纹一致', quick_hash: '文件指纹一致', similarity: '子树内容相似',
        name_and_overlap: '目录同名且内容部分重合', name_only: '文件名相同但内容已变', ambiguous: '存在多个候选'};
      const evTxt = evd.match ? `匹配依据：${matchNames[evd.match] || evd.match}${evd.similarity ? '（相似度 ' + evd.similarity + '）' : ''}` +
        (evd.candidates ? '；候选：' + evd.candidates.join('、') : '') : (evd.reason || evd.error || '');
      tr.innerHTML = `<td>${TYPE_NAMES[e.type] || e.type}</td>
        <td><div class="evt-path">${esc(pathTxt)}</div><div class="evidence">${esc(evTxt)}</div></td>
        <td class="muted">${esc(e.old_lib_name || '')}${e.new_lib_name && e.new_lib_name !== e.old_lib_name ? ' → ' + esc(e.new_lib_name) : ''}</td>
        <td class="num">${e.confidence ? e.confidence.toFixed(2) : '—'}</td>
        <td><span class="decision ${e.decision}">${DEC_NAMES[e.decision] || e.decision}</span></td>
        <td></td>`;
      const td = tr.lastElementChild;
      const btn = (label, decision, cls) => {
        const b = el('button', 'btn tiny ' + (cls || ''), label);
        b.addEventListener('click', async () => {
          try {
            await api(`/api/changes/${e.id}/decide`, {method: 'POST', body: JSON.stringify({decision})});
            toast('已执行：' + label);
            if (decision === 'confirm') await syncAfterConfirm();
            await reloadAll(); await loadChanges();
          } catch (err) { toast('操作失败：' + err.message, 4200); }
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
  renderRows(defFilterOf(d, pending));
  ev.querySelector('#decFilter').value = defFilterOf(d, pending);
  ev.querySelector('#decFilter').addEventListener('change', (e) => { S.evtFilter = e.target.value; renderRows(S.evtFilter); });
  const ca = ev.querySelector('#confirmAll');
  if (ca && !READONLY) ca.addEventListener('click', async () => {
    const ids = pending.map(e => e.id);
    try {
      const r = await api('/api/changes/batch-decide', {method: 'POST', body: JSON.stringify({ids, decision: 'confirm'})});
      toast(`已确认 ${r.applied} 条${r.failed.length ? '，失败 ' + r.failed.length + ' 条' : ''}`);
      await syncAfterConfirm();
      await reloadAll(); await loadChanges();
    } catch (err) { toast('批量确认失败：' + err.message, 4200); }
  });
}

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
  if (!S.libId) return;
  const fresh = guard('issues');
  let d;
  try { d = await api(`/api/issues?library_id=${S.libId}`); }
  catch (e) { if (fresh()) toast('加载整理建议失败：' + e.message, 4200); return; }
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
      ${d.pending_meta.length ? `<table><thead><tr><th>文件名</th><th>目录</th><th>格式</th></tr></thead><tbody>${d.pending_meta.map(b => `<tr class="clickable" data-book="${b.id}"><td>${esc(b.stem)}</td><td class="muted">${esc(dirText(b.folder_rel_path))}</td><td><span class="tag fmt">${esc(b.primary_format || '')}</span></td></tr>`).join('')}</tbody></table>
      ${READONLY ? '' : '<button class="btn small primary" id="fixMeta" style="margin-top:12px">自动提取内嵌元数据</button>'}` : '<div class="muted">全部图书已有元数据</div>'}</div>
    <div class="panel"><div class="issue-head"><h3>仅文件名解析（建议核对）</h3><span class="tag ${d.parsed_meta.length ? 'warn' : 'ok'}">${d.parsed_meta.length}</span></div>
      ${d.parsed_meta.length ? `<table><thead><tr><th>书名</th><th>作者</th><th>格式</th></tr></thead><tbody>${d.parsed_meta.map(b => `<tr class="clickable" data-book="${b.id}"><td>${esc(b.title)}</td><td>${esc(b.authors_text || '')}</td><td><span class="tag fmt">${esc(b.primary_format || '')}</span></td></tr>`).join('')}</tbody></table>` : '<div class="muted">无</div>'}</div>
    <div class="panel"><div class="issue-head"><h3>已丢失（文件被移走或删除）</h3><span class="tag ${d.missing.length ? 'err' : 'ok'}">${d.missing.length}</span></div>
      ${d.missing.length ? `<table><thead><tr><th>书名</th><th>原目录</th><th>丢失时间</th></tr></thead><tbody>${d.missing.map(b => `<tr class="clickable" data-book="${b.id}"><td>${esc(b.title)}</td><td class="muted">${esc(b.folder_rel_path || '')}</td><td class="muted">${esc(fmtTime(b.missing_since))}</td></tr>`).join('')}</tbody></table>` : '<div class="muted">没有丢失条目</div>'}</div>
    <div class="panel"><div class="issue-head"><h3>重复内容（同指纹）</h3><span class="tag ${d.duplicates.length ? 'warn' : 'ok'}">${d.duplicates.length} 组</span></div>
      ${dupRows || '<div class="muted">没有发现重复内容</div>'}</div>`;
  document.querySelectorAll('#issues tr.clickable').forEach(tr => tr.addEventListener('click', () => openDrawer(Number(tr.dataset.book))));
  const fm = $('#fixMeta');
  if (fm) fm.addEventListener('click', () => startExtract({only_missing: true}));
}
