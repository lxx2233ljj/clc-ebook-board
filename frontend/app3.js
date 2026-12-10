/* ---------------------------------------------------------------- 设置 / 同步 / 启动
   与 app.js、app2.js 同处全局作用域，必须最后引入。 */
/* ---------------------------------------------------------------- 设置 */
async function loadSettings() {
  const fresh = guard('settings');
  let d;
  try { d = await api('/api/settings'); }
  catch (e) { if (fresh()) toast('加载设置失败：' + e.message, 4200); return; }
  if (!fresh()) return;
  S.settings = d;
  renderSettings();
  await loadJobs(true);
}

function renderSettings() {
  const d = S.settings; if (!d) return;
  const app = d.app || {};
  const cal = d.calibre || {};
  const libRows = d.libraries.map(l => `
    <div class="lib-row" data-key="${esc(l.key)}">
      <div>
        <div class="lr-name"><span class="dot" style="width:10px;height:10px;border-radius:50%;background:${esc(l.color || '#7cb9a8')};display:inline-block"></span>${esc(l.name)}
          ${l.exists ? '<span class="tag ok">可访问</span>' : '<span class="tag err">路径不存在</span>'}</div>
        <div class="lr-path" title="${esc(l.path)}">${esc(shortPath(l.path))}</div>
        <div class="lr-meta">${l.book_count} 本 · 每 ${l.sync_interval || 0} 分钟自动同步${l.last_sync_at ? ' · 最近 ' + esc(fmtTime(l.last_sync_at)) : ''}</div>
      </div>
      <div class="lr-actions">
        <button class="btn tiny" data-edit="${esc(l.key)}">编辑</button>
        <button class="btn tiny ghost" data-rescan="${esc(l.key)}">同步</button>
        <button class="btn tiny danger" data-del="${esc(l.key)}">移除</button>
      </div>
    </div>`).join('');

  $('#settings').innerHTML = `
    <div class="set-sec">
      <header><h2>书库位置</h2><span class="desc">一个书库就是一个文件夹。改完路径会清掉该库的旧索引并自动重新扫描，磁盘上的书不会被动。</span></header>
      <div id="libRows">${libRows || '<div class="muted">还没有书库，先添加一个。</div>'}</div>
      <button class="btn primary small" id="addLib" style="margin-top:6px">＋ 添加书库</button>
    </div>

    <div class="set-sec">
      <header><h2>自动提取</h2><span class="desc">从电子书文件本体里读封面和元数据（epub 读 OPF，pdf 读文档属性，其余交给 calibre）。</span></header>
      <div class="switch-row">
        <div class="sw-label">同步后自动补齐<small>每次同步结束后，自动为缺失封面或元数据的书跑一轮提取</small></div>
        <button class="switch ${app.auto_extract_on_sync ? 'on' : ''}" data-toggle="auto_extract_on_sync"></button>
      </div>
      <div class="switch-row">
        <div class="sw-label">同时抓取封面<small>从文件里抽出封面图，存到 data/covers</small></div>
        <button class="switch ${app.auto_extract_covers ? 'on' : ''}" data-toggle="auto_extract_covers"></button>
      </div>
      <div class="switch-row">
        <div class="sw-label">优先使用内嵌元数据<small>关闭后用文件名解析兜底</small></div>
        <button class="switch ${app.prefer_embedded ? 'on' : ''}" data-toggle="prefer_embedded"></button>
      </div>
      <div style="margin-top:16px;display:flex;gap:10px;flex-wrap:wrap">
        <button class="btn small" id="setExtractAll">立即提取（全库）</button>
        <button class="btn small ghost" id="setExtractForce">重新提取并覆盖现有值</button>
      </div>
    </div>

    <div class="set-sec">
      <header><h2>格式转换</h2><span class="desc">内置转换调用 calibre 的 ebook-convert，支持 epub / mobi / azw3 / pdf / txt / docx 等互转。</span></header>
      <div class="kv">
        <span class="k">引擎状态</span><span>${cal.ok ? `<span class="tag ok">已就绪</span> ${esc(cal.version || '')}` : '<span class="tag err">未检测到 calibre</span>'}</span>
        <span class="k">可执行文件</span><span style="word-break:break-all">${esc(cal.bin_dir || '—')}</span>
        <span class="k">产物目录</span><span>${pathWbr((d.paths || {}).convert_dir || '—')}</span>
      </div>
      ${cal.ok ? '' : `<div class="inline-note" style="margin-top:10px">安装命令：<code>sudo apt-get install -y calibre</code>（macOS：<code>brew install --cask calibre</code>）</div>`}
      <div class="field-row" style="margin-top:16px">
        <div class="field"><label>calibre 路径（留空自动查找）</label><input type="text" id="calBin" value="${esc(app.calibre_bin || '')}" placeholder="/usr/bin 或 /opt/calibre"></div>
        <div class="field"><label>默认转换目标</label><select id="calTarget">${(d.convert_targets || []).map(t => `<option value="${t}" ${app.default_convert_target === t ? 'selected' : ''}>${t.toUpperCase()}</option>`).join('')}</select></div>
        <button class="btn small primary" id="saveCalibre" style="margin-bottom:14px">保存</button>
      </div>
      <h3 style="font-size:15px;margin:20px 0 10px">转换任务</h3>
      <div id="jobList"></div>
    </div>

    <div class="set-sec">
      <header><h2>变更判定阈值</h2><span class="desc">置信度达到自动应用阈值就直接落地，否则进变更中心等人工确认。</span></header>
      <div class="field-row">
        <div class="field"><label>自动应用阈值（${d.thresholds.auto_apply_threshold}）</label>
          <input type="number" step="0.01" min="0.5" max="1" id="thAuto" value="${d.thresholds.auto_apply_threshold}"></div>
        <div class="field"><label>目录匹配阈值（${d.thresholds.match_threshold}）</label>
          <input type="number" step="0.01" min="0.5" max="1" id="thMatch" value="${d.thresholds.match_threshold}"></div>
        <button class="btn small primary" id="saveTh" style="margin-bottom:14px">保存</button>
      </div>
    </div>

    <div class="set-sec">
      <header><h2>系统信息</h2></header>
      <div class="kv">
        <span class="k">数据目录</span><span>${pathWbr((d.paths || {}).data_dir || '')}</span>
        <span class="k">配置文件</span><span>${pathWbr((d.paths || {}).config_path || '')}</span>
        <span class="k">封面目录</span><span>${pathWbr((d.paths || {}).covers_dir || '')}</span>
        <span class="k">封面目录</span><span style="word-break:break-all">${esc((d.paths || {}).covers_dir || '')}</span>
        <span class="k">运行模式</span><span>${READONLY ? '静态快照（只读）' : '本地服务'}</span>
      </div>
    </div>`;

  // 书库行操作
  document.querySelectorAll('#libRows [data-edit]').forEach(b => b.addEventListener('click', () => {
    const l = d.libraries.find(x => x.key === b.dataset.edit); openLibraryDialog(l);
  }));
  document.querySelectorAll('#libRows [data-rescan]').forEach(b => b.addEventListener('click', doSync));
  document.querySelectorAll('#libRows [data-del]').forEach(b => b.addEventListener('click', () => {
    const l = d.libraries.find(x => x.key === b.dataset.del);
    openModal(`<h3>移除书库「${esc(l.name)}」？</h3>
      <div class="sub">只从看板里删掉这个书库的索引，磁盘上的文件不会被删除，随时可以重新添加回来。</div>
      <div class="modal-actions"><button class="btn ghost" id="dCancel">取消</button>
        <button class="btn danger" id="dOk">确认移除</button></div>`, (box) => {
      box.querySelector('#dCancel').addEventListener('click', closeModal);
      box.querySelector('#dOk').addEventListener('click', async () => {
        try {
          await api(`/api/libraries/${l.id}`, {method: 'DELETE'});
          closeModal(); toast('已移除书库');
          await refreshLibs();
          if (!S.libs.length) { S.libId = null; }
          await loadSettings(); await loadDash();
        } catch (e) { toast('移除失败：' + e.message, 4200); }
      });
    });
  }));
  const addBtn = $('#addLib');
  if (addBtn) addBtn.addEventListener('click', () => openLibraryDialog(null));

  // 开关
  document.querySelectorAll('[data-toggle]').forEach(sw => sw.addEventListener('click', async () => {
    const key = sw.dataset.toggle;
    const on = !sw.classList.contains('on');
    sw.classList.toggle('on', on);
    try {
      await api('/api/settings', {method: 'PUT', body: JSON.stringify({app: {[key]: on}})});
      toast('已保存设置');
    } catch (e) { sw.classList.toggle('on', !on); toast('保存失败：' + e.message, 4200); }
  }));

  const se = $('#setExtractAll'); if (se) se.addEventListener('click', () => startExtract({only_missing: true}));
  const sf = $('#setExtractForce'); if (sf) sf.addEventListener('click', () => startExtract({force: true}));

  const sc = $('#saveCalibre'); if (sc) sc.addEventListener('click', async () => {
    try {
      await api('/api/settings', {method: 'PUT', body: JSON.stringify({app: {
        calibre_bin: $('#calBin').value.trim(), default_convert_target: $('#calTarget').value}})});
      toast('已保存'); await loadSettings();
    } catch (e) { toast('保存失败：' + e.message, 4200); }
  });
  const st = $('#saveTh'); if (st) st.addEventListener('click', async () => {
    try {
      await api('/api/settings', {method: 'PUT', body: JSON.stringify({
        auto_apply_threshold: Number($('#thAuto').value),
        match_threshold: Number($('#thMatch').value)})});
      toast('阈值已更新'); await loadSettings();
    } catch (e) { toast('保存失败：' + e.message, 4200); }
  });

  renderJobs();
}

function openLibraryDialog(lib) {
  const isNew = !lib;
  const colors = (S.settings && S.settings.colors) || ['#7cb9a8', '#e8a87c', '#85cdca', '#c38d94'];
  openModal(`<h3>${isNew ? '添加书库' : '编辑书库'}</h3>
    <div class="sub">选择一个装着电子书的文件夹。可用下面的「浏览」逐级挑选，也可以直接粘贴绝对路径。</div>
    <div class="field"><label>名称</label><input type="text" id="lName" value="${esc(lib ? lib.name : '')}" placeholder="如 中图法主库"></div>
    <div class="field"><label>书库位置</label>
      <div class="field-row" style="gap:8px">
        <div class="field" style="margin:0"><input type="text" id="lPath" value="${esc(lib ? lib.path : '')}" placeholder="/volume1/books/main"></div>
        <button class="btn small ghost" id="lBrowse" style="margin-bottom:0">浏览…</button>
      </div>
      <div class="inline-note" id="lPathNote"></div>
    </div>
    <div class="switch-row">
      <div class="sw-label">目录不存在时自动创建<small>新建书库时常用；已有目录则忽略</small></div>
      <button class="switch" id="lCreate" type="button"></button>
    </div>
    <div class="field-row" style="margin-top:14px">
      <div class="field"><label>主题色</label>
        <select id="lColor">${colors.map(c => `<option value="${c}" ${lib && lib.color === c ? 'selected' : ''}>${c}</option>`).join('')}</select></div>
      <div class="field"><label>自动同步间隔（分钟，0=仅手动）</label>
        <input type="number" id="lInterval" value="${lib ? (lib.sync_interval || 0) : 15}"></div>
    </div>
    <div class="modal-actions">
      <button class="btn ghost" id="lCancel">取消</button>
      <button class="btn primary" id="lSave">${isNew ? '添加' : '保存'}</button>
    </div>`, (box) => {
    const sw = box.querySelector('#lCreate');
    sw.addEventListener('click', () => sw.classList.toggle('on'));
    box.querySelector('#lCancel').addEventListener('click', closeModal);
    box.querySelector('#lBrowse').addEventListener('click', () => {
      openDirBrowser(box.querySelector('#lPath').value, (p) => { box.querySelector('#lPath').value = p; });
    });
    box.querySelector('#lSave').addEventListener('click', async () => {
      const name = box.querySelector('#lName').value.trim();
      const path = box.querySelector('#lPath').value.trim();
      if (!name || !path) { toast('名称和位置都要填'); return; }
      const body = {name, path, color: box.querySelector('#lColor').value,
        sync_interval: Number(box.querySelector('#lInterval').value || 0),
        create_dir: sw.classList.contains('on')};
      try {
        if (isNew) await api('/api/libraries', {method: 'POST', body: JSON.stringify(body)});
        else await api(`/api/libraries/${lib.id}`, {method: 'PATCH', body: JSON.stringify(body)});
        closeModal();
        toast(isNew ? '已添加书库，正在后台扫描' : '已保存，路径变化会自动重新扫描', 4200);
        await refreshLibs();
        await loadSettings();
        await loadDash();
      } catch (e) { toast('保存失败：' + e.message, 5000); }
    });
  });
}

/* 目录浏览器：逐级点进去选一个文件夹 */
function openDirBrowser(startPath, onPick) {
  const state = {path: startPath || ''};
  openModal(`<h3>选择文件夹</h3>
    <div class="sub">点文件夹进入下一级，找到书库根目录后点「选用此目录」。</div>
    <div class="field-row" style="gap:8px">
      <div class="field" style="margin:0"><input type="text" id="dbPath" value="${esc(state.path)}"></div>
      <button class="btn small ghost" id="dbGo" style="margin-bottom:0">前往</button>
    </div>
    <div class="modal-list" id="dbList" style="margin-top:14px"></div>
    <div class="modal-actions">
      <button class="btn ghost" id="dbUp">上一级</button>
      <button class="btn ghost" id="dbCancel">取消</button>
      <button class="btn primary" id="dbPick">选用此目录</button>
    </div>`, (box) => {
    const list = box.querySelector('#dbList');
    const pathInput = box.querySelector('#dbPath');
    let cur = null;
    const load = async (p) => {
      list.innerHTML = '<div class="it muted">读取中…</div>';
      let d;
      try { d = await api('/api/fs/list' + (p ? '?path=' + encodeURIComponent(p) : '')); }
      catch (e) { list.innerHTML = `<div class="it muted">读取失败：${esc(e.message)}</div>`; return; }
      if (!d.ok) { list.innerHTML = `<div class="it muted">${esc(d.error || '无法读取')}</div>`; return; }
      cur = d;
      pathInput.value = d.path;
      list.innerHTML = '';
      (d.dirs || []).forEach(it => {
        const row = el('div', 'it');
        row.innerHTML = `<span>📁</span><span style="flex:1">${esc(it.name)}</span>${it.has_books ? '<span class="tag ok">有电子书</span>' : ''}`;
        row.addEventListener('click', () => load(it.path));
        list.appendChild(row);
      });
      if (!(d.dirs || []).length) list.innerHTML = '<div class="it muted">这个目录下没有子文件夹</div>';
      if (d.has_books) list.insertAdjacentHTML('afterbegin',
        `<div class="it" style="background:rgba(124,185,168,.14)"><span>📚</span><span style="flex:1">当前目录里已经有电子书</span></div>`);
    };
    box.querySelector('#dbGo').addEventListener('click', () => load(pathInput.value.trim()));
    box.querySelector('#dbUp').addEventListener('click', () => { if (cur && cur.parent) load(cur.parent); });
    box.querySelector('#dbCancel').addEventListener('click', closeModal);
    box.querySelector('#dbPick').addEventListener('click', () => {
      const p = pathInput.value.trim();
      if (!p) { toast('请先选择目录'); return; }
      onPick(p); closeModal();
    });
    load(state.path);
  });
}

/* ---------------------------------------------------------------- 同步 */
async function doSync() {
  if (READONLY) { toast('静态快照为只读模式，无法触发同步', 3200); return; }
  const btns = [$('#syncBtn'), $('#heroSync')].filter(Boolean);
  btns.forEach(b => { b.disabled = true; });
  const old = $('#syncBtn').textContent;
  $('#syncBtn').textContent = '同步中…';
  try {
    const r = await api('/api/sync', {method: 'POST', body: JSON.stringify({})});
    if (!r.ok) { toast(r.message || '同步被跳过'); return; }
    const libs = r.summary.libraries || [];
    const total = libs.reduce((n, l) => n + Object.values(l.counts || {}).reduce((a, b) => a + b, 0), 0);
    const pend = libs.reduce((n, l) => n + (l.pending || 0), 0);
    toast(`同步完成：${total} 条变更，自动应用 ${r.summary.applied} 条，待确认 ${pend} 条`, 4600);
    await reloadAll();
    if (r.auto_extract && r.auto_extract.queued) pollExtract();
  } catch (e) { toast('同步失败：' + e.message, 4200); }
  finally { btns.forEach(b => { b.disabled = false; }); $('#syncBtn').textContent = old; }
}

async function reloadAll() {
  await refreshLibs();
  await Promise.all([loadTree(), loadFacets(), loadBooks()]);
  if (S.tab === 'dash') await loadDash();
  if (S.tab === 'changes') await loadChanges();
  if (S.tab === 'issues') await loadIssues();
  if (S.tab === 'settings') await loadSettings();
}

init().catch(e => { console.error(e); toast('初始化失败：' + e.message, 6000); });
