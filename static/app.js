/* =====================================================================
   墨案 · 本地 AI 长篇写作台 · 前端逻辑（原生 JavaScript，无任何外部依赖）
   ===================================================================== */
(() => {
  'use strict';

  // ------------------------------------------------------------------
  // 工具
  // ------------------------------------------------------------------
  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function fmt(n) { return Number(n || 0).toLocaleString('zh-CN'); }
  function pad2(n) { return String(n || 0).padStart(2, '0'); }
  function nowHM() { const d = new Date(); return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'); }
  function countWordsClient(text) {
    return String(text || '')
      .replace(/```[\s\S]*?```/g, '')
      .replace(/[#>*`_\-\[\]()|~]/g, '')
      .replace(/\s+/g, '').length;
  }

  async function api(path, opts = {}) {
    const init = { method: opts.method || 'GET', headers: {} };
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    let res;
    try {
      res = await fetch(path, init);
    } catch (e) {
      const err = new Error('连不上本地服务了，请确认「墨案」还开着，然后刷新页面。');
      err.status = 0; throw err;
    }
    let data = null;
    try { data = await res.json(); } catch (e) { /* 忽略非 JSON */ }
    if (!res.ok) {
      const err = new Error((data && data.error) || `请求失败（${res.status}）`);
      err.status = res.status; throw err;
    }
    return data;
  }

  const modal = $('#modal');
  const modalCard = $('#modalCard');
  let modalCleanup = null;

  function runModalCleanup() {
    const fn = modalCleanup;
    modalCleanup = null;
    if (fn) { try { fn(); } catch (e) { /* 忽略 */ } }
  }
  function openModal(html, onMount, opts = {}) {
    hideSelectionSlip(true);
    if (modal.open) runModalCleanup();
    modalCard.className = 'modal-card' + (opts.className ? ' ' + opts.className : '');
    modalCard.innerHTML = html;
    modal.setAttribute('aria-label', opts.ariaLabel || '对话框');
    if (!modal.open) modal.showModal();
    modalCleanup = opts.onClose || null;
    $$('[data-close]', modalCard).forEach(b => b.addEventListener('click', () => modal.close()));
    if (onMount) onMount(modalCard);
    if (opts.focusFirst !== false) {
      const first = modalCard.querySelector('input:not([type=hidden]), textarea');
      if (first) setTimeout(() => { if (modal.open && first.isConnected) { try { first.focus(); } catch (e) {} } }, 40);
    }
  }
  function closeModal() { if (modal.open) modal.close(); }
  modal.addEventListener('close', () => {
    if (!modal.open) {
      runModalCleanup();
      modalCard.className = 'modal-card';
    }
  });
  modal.addEventListener('click', (e) => { if (state.updateBusy) return; if (e.target === modal) modal.close(); });
  modal.addEventListener('cancel', (e) => { if (state.updateBusy) e.preventDefault(); });

  function toast(msg, opts = {}) {
    const root = $('#toastRoot');
    const el = document.createElement('div');
    el.className = 'toast' + (opts.type === 'error' ? ' error' : '');
    const text = document.createElement('span');
    text.textContent = msg;
    el.appendChild(text);
    if (opts.action && opts.action.label) {
      const b = document.createElement('button');
      b.type = 'button'; b.textContent = opts.action.label;
      b.addEventListener('click', () => { el.remove(); opts.action.onClick(); });
      el.appendChild(b);
    }
    root.appendChild(el);
    const ms = opts.duration != null ? opts.duration : (opts.action ? 10000 : 3800);
    setTimeout(() => { el.classList.add('leaving'); setTimeout(() => el.remove(), 240); }, ms);
  }

  // ------------------------------------------------------------------
  // 主题
  // ------------------------------------------------------------------
  const THEMES = ['paper', 'bamboo', 'night'];
  const THEME_NAMES = { paper: '宣纸', bamboo: '竹青', night: '夜灯' };
  function applyTheme(t) {
    if (!THEMES.includes(t)) t = 'paper';
    state.theme = t;
    document.documentElement.dataset.theme = t;
    try { localStorage.setItem('mn-theme', t); } catch (e) {}
  }
  function cycleTheme() {
    const idx = THEMES.indexOf(state.theme);
    const next = THEMES[(idx + 1) % THEMES.length];
    applyTheme(next);
    toast(`已换成「${THEME_NAMES[next]}」纸色`);
  }

  // ------------------------------------------------------------------
  // 状态
  // ------------------------------------------------------------------
  const state = {
    view: 'shelf',
    books: [],
    ai: { engines: [], default: null },
    book: null,
    doc: null,
    dirty: false,
    saving: false,
    saveTimer: null,
    updateBusy: false,
    theme: 'paper',
    sidebarOpen: true,
    outlineOpen: true,
    aiEngine: null,
    lastPack: null,
    lastApply: null,
    lastRun: null,
    rewrite: null,
    selection: null,
    sectionCache: new Map(),
    sectionTarget: null,
    outlineHeadings: [],
    outlineTimer: null,
    assistant: {
      kind: 'outline',
      open: typeof window !== 'undefined' ? window.innerWidth > 1180 : true,
      busy: false,
      lastChapterKind: 'outline',
    },
  };
  const docScrollMemo = new Map();
  try { state.theme = localStorage.getItem('mn-theme') || 'paper'; } catch (e) {}
  try { state.sidebarOpen = localStorage.getItem('mn-sidebar-open') !== '0'; } catch (e) {}
  try { state.outlineOpen = localStorage.getItem('mn-outline-open') !== '0'; } catch (e) {}
  try { state.aiEngine = localStorage.getItem('mn-ai-engine') || null; } catch (e) {}
  try {
    const v = localStorage.getItem('mn-assistant-open');
    if (v === '1' || v === '0') state.assistant.open = v === '1' && (typeof window === 'undefined' || window.innerWidth > 860);
  } catch (e) {}

  const ASSISTANT_COPY = {
    outline: { apply: '存进《当前进度》' },
    section: { apply: '对比并采纳' },
    continue: { apply: '追加到本章末尾' },
    polish: { apply: '替换本章正文' },
    review: { apply: '存进《当前进度》', confirm: { title: '把审稿意见存进《当前进度》？', text: '审稿意见不会改动正文，只会作为「AI 审稿意见」附在《当前进度》末尾，方便你对照修改。', ok: '存进《当前进度》' } },
    summary: { apply: '存进《章节摘要》', confirm: { title: '把章节摘要存进《章节摘要》？', text: '会写入《章节摘要》里对应这一章的卡片，下次写后续章节时写作包会自动带上最近几章。', ok: '存进《章节摘要》' } },
    archive: { apply: '存进《当前进度》', confirm: { title: '把档案变更候选存进《当前进度》？', text: '只会保存为「AI 档案变更候选」清单，不会自动改你的档案；你看过再手动更新。', ok: '存进《当前进度》' } },
    resume: { apply: '存进《当前进度》', confirm: { title: '把续写恢复包存进《当前进度》？', text: '会作为「AI 续写恢复包」附在《当前进度》末尾，方便下次开新对话时直接粘贴。', ok: '存进《当前进度》' } },
    volume: { apply: '存进《卷章规划》', confirm: { title: '把卷纲存进《卷章规划》？', text: '会写入《卷章规划》里对应卷的「卷纲」段落，写后续章节时写作包会自动带上。', ok: '存进《卷章规划》' } },
    planning: { apply: '写进书稿档案', confirm: { title: '用这份策划案生成书稿档案？', text: '会把策划案写进《总纲与世界观》的「AI 策划案」，并把里面的人物关系、伏笔账本、故事时间线、分卷规划四张表分别填进《人物状态卡》《伏笔与时间线》《卷章规划》。对应表格原有的行会被替换，修改前会自动留历史快照。如果 AI 没有按表头输出这四张表，只会写进《总纲与世界观》。', ok: '写进书稿档案' } },
  };
  const REWRITE_LABELS = { expand: '扩写', compress: '压缩', rewrite: '改写', deai: '去 AI 腔', custom: '按要求改', row: '重写表格行' };
  const KIND_LABELS = { outline: '出细纲', continue: '续写', polish: '润色', review: '审稿', rewrite: '改写', planning: '策划案', inspiration: '灵感方向', section: '微调', summary: '章节摘要', archive: '档案变更候选', resume: '续写恢复包', volume: '卷纲' };
  const QUICK_KINDS = new Set(['section', 'planning', 'summary', 'archive', 'resume', 'volume']);

  // ------------------------------------------------------------------
  // 书架
  // ------------------------------------------------------------------
  function coverClass(name) {
    let h = 0;
    for (const ch of String(name || '')) h = (h * 31 + ch.codePointAt(0)) >>> 0;
    return 'cover-' + (h % 6);
  }

  function renderShelf() {
    state.view = 'shelf';
    document.body.dataset.view = 'shelf';
    $('#shelfView').hidden = false;
    $('#workspaceView').hidden = true;
    $('#topbarMid').innerHTML = '';
    $('#saveState').hidden = true;
    $('#assistantBtn').hidden = true;
    $('#menuBtn').hidden = true;
    const sbtn = $('#searchBtn');
    if (sbtn) sbtn.hidden = true;
    document.title = '墨案 · 本地 AI 长篇写作台';
    closeMobileSidebar();

    let html = '';
    for (const b of state.books) {
      html += `
      <article class="book-card">
        <button class="cover-btn ${coverClass(b.name)}" data-book="${esc(b.name)}" aria-label="打开《${esc(b.title)}》">
          <span class="cover-genre">${esc(b.genre)}</span>
          <span class="cover-title">${esc(b.title)}</span>
          <span class="cover-bottom">
            <span class="cover-info">${b.chapter_count ? `${b.chapter_count} 章 · ${fmt(b.total_words)} 字` : '还没有章节'}</span>
            <span class="cover-seal" aria-hidden="true">稿</span>
          </span>
        </button>
        <button class="cover-del" data-del="${esc(b.name)}" title="删除这本书" aria-label="删除《${esc(b.title)}》">
          <svg class="icon"><use href="#i-trash"/></svg>
        </button>
        <div class="book-meta">
          <span>${b.chapter_count} 章</span><span class="dot">·</span>
          <span>${fmt(b.total_words)} 字</span><span class="dot">·</span>
          <span>${esc(b.updated_text)}</span>
        </div>
      </article>`;
    }
    html += `
      <button class="new-card" id="newBookCard" type="button">
        <span class="new-plus"><svg class="icon"><use href="#i-plus"/></svg></span>
        <span class="new-title">新建一本书</span>
        <span class="new-sub">想个名字，就能开写</span>
      </button>`;
    $('#shelfGrid').innerHTML = html;
  }

  async function refreshBootstrap() {
    const data = await api('/api/bootstrap');
    state.books = data.books;
    state.ai = data.ai;
    initAiEngineSelect();
    applyAssistantOpen();
  }

  // ------------------------------------------------------------------
  // 打开 / 关闭作品
  // ------------------------------------------------------------------
  function renderWorkspaceShell() {
    const b = state.book;
    document.title = `《${b.title}》 · 墨案`;
    $('#sideTitle').textContent = b.title;
    $('#sideGenre').textContent = b.genre;
    renderNav();
  }

  function renderNav() {
    const book = state.book;
    if (!book) return;
    const active = state.doc ? state.doc.path : '';
    const pending = book.pending_foreshadows_list || [];
    const iconFor = (p) => p.startsWith('00') ? 'book' : p.startsWith('01') ? 'users' : p.startsWith('02') ? 'thread' : p.startsWith('03') ? 'progress' : p.startsWith('05') ? 'rules' : p.startsWith('06') ? 'thread' : 'book';

    let html = `<p class="side-label">书稿档案</p>`;
    for (const c of book.core) {
      html += `<button type="button" class="nav-item ${c.path === active ? 'active' : ''}" data-path="${esc(c.path)}">
        <svg class="icon"><use href="#i-${iconFor(c.path)}"/></svg>
        <span class="nav-text">${esc(c.label)}</span>
        ${c.path.startsWith('02-') && pending.length ? `<span class="nav-badge">${pending.length}</span>` : ''}
      </button>`;
    }
    html += `<div class="side-label-row"><p class="side-label">正文</p>
      <button type="button" class="mini-add" id="newChapterBtn"><svg class="icon"><use href="#i-plus"/></svg>新章节</button></div>`;
    if (!book.chapters.length) {
      html += `<p class="side-empty">还没有正文。点上面「新章节」，写下第一章吧。</p>`;
    } else {
      html += `<div class="chapter-list">`;
      for (const c of book.chapters) {
        html += `<button type="button" class="nav-item chapter ${c.path === active ? 'active' : ''}" data-path="${esc(c.path)}" title="${esc(c.title)}">
          <span class="ch-num">${c.num ? pad2(c.num) : '·'}</span>
          <span class="ch-title">${esc(c.title)}</span>
          ${c.status === '定稿' ? `<span class="ch-done" title="已定稿"><svg class="icon"><use href="#i-check"/></svg></span>` : ''}
          <span class="ch-words">${c.words ? fmt(c.words) : ''}</span>
        </button>`;
      }
      html += `</div>`;
    }
    $('#sideNav').innerHTML = html;

    const fs = $('#sideForeshadow');
    if (pending.length) {
      fs.innerHTML = `<div class="fs-head"><span>待回收伏笔</span><b>${pending.length}</b></div>` +
        pending.slice(0, 3).map(r => `<div class="fs-item"><b>${esc(r.id)}</b><span>${esc(r.content)}</span></div>`).join('') +
        (pending.length > 3 ? `<p class="fs-more">还有 ${pending.length - 3} 条，点开《伏笔与时间线》查看</p>` : '');
      fs.style.cursor = 'pointer';
      fs.title = '点开《伏笔与时间线》';
    } else {
      fs.innerHTML = '';
      fs.style.cursor = 'default';
      fs.title = '';
    }
    $('#sideFoot').innerHTML = `<span>共 ${book.chapter_count} 章</span><span>${fmt(book.total_words)} 字</span>`;
  }

  /** 自动保存后只更新本章字数与左下角总计，不重建整栏目录。 */
  function updateNavWords(path, words) {
    const item = Array.from(document.querySelectorAll('#sideNav .nav-item.chapter')).find(el => el.dataset.path === path);
    if (item) {
      const el = item.querySelector('.ch-words');
      if (el) el.textContent = words ? fmt(words) : '';
    }
  }

  function updateSideFoot() {
    const foot = $('#sideFoot');
    if (foot && state.book) foot.innerHTML = `<span>共 ${state.book.chapter_count} 章</span><span>${fmt(state.book.total_words)} 字</span>`;
  }

  async function openBook(name) {
    if (state.doc && state.dirty) await saveNow();
    try {
      const data = await api('/api/books/' + encodeURIComponent(name));
      state.book = data.book;
      state.doc = null;
      state.dirty = false;
      state.lastPack = null;
      state.lastApply = null;
      state.sectionCache = new Map();
      state.view = 'workspace';
      try { localStorage.setItem('mn-last-book', name); } catch (e) {}

      document.body.dataset.view = 'workspace';
      $('#shelfView').hidden = true;
      $('#workspaceView').hidden = false;
      $('#topbarMid').innerHTML = `<span class="topbar-book">《${esc(state.book.title)}》</span>`;
      $('#saveState').hidden = false;
      $('#assistantBtn').hidden = false;
      $('#menuBtn').hidden = false;
      const sbtn = $('#searchBtn');
      if (sbtn) sbtn.hidden = false;
      $('#packMeta').textContent = '';
      renderWorkspaceShell();

      const all = [...state.book.core.map(c => c.path), ...state.book.chapters.map(c => c.path)];
      let saved = null;
      try { saved = localStorage.getItem('mn-doc:' + name); } catch (e) {}
      const target = (saved && all.includes(saved)) ? saved : all[0];
      if (target) await openDoc(target);
      applyAssistantOpen();
      applySidebarOpen();
      setFocusMode(false);
      refreshDailyGoal(true);
    } catch (e) {
      toast(e.message, { type: 'error' });
    }
  }

  async function goShelf() {
    if (state.doc && state.dirty) await saveNow();
    if (state.doc && state.book && $('#paperWrap')) {
      docScrollMemo.set(state.book.name + '::' + state.doc.path, $('#paperWrap').scrollTop);
    }
    setFocusMode(false);
    try { await refreshBootstrap(); } catch (e) {}
    state.book = null; state.doc = null; state.dirty = false;
    renderShelf();
  }

  // ------------------------------------------------------------------
  // 文档
  // ------------------------------------------------------------------
  function stripHeadingTitle(heading) {
    const h = String(heading || '').replace(/^#\s*/, '').trim();
    const m = h.match(/^第\s*\d+\s*章[\s·\-—:：]*/);
    return m ? h.slice(m[0].length).trim() : h;
  }

  function updateDocHeader() {
    const doc = state.doc;
    if (!doc) { $('#docKind').textContent = ''; $('#docTitle').textContent = ''; $('#docActions').innerHTML = ''; return; }
    const actions = $('#docActions');
    if (doc.is_chapter) {
      const chapter = state.book.chapters.find(c => c.path === doc.path);
      const num = chapter ? chapter.num : 0;
      const status = chapter ? chapter.status : '草稿';
      const title = (chapter && chapter.title) || stripHeadingTitle(doc.heading) || '未命名';
      const chapters = state.book.chapters || [];
      const chIdx = chapters.findIndex(c => c.path === doc.path);
      const hasPrev = chIdx > 0;
      const hasNext = chIdx >= 0 && chIdx < chapters.length - 1;
      $('#docKind').textContent = `第 ${pad2(num)} 章 · ${status}`;
      $('#docTitle').textContent = title;
      actions.innerHTML = `
        <button type="button" class="btn btn-ghost btn-sm doc-nav-btn" id="prevDocBtn" ${hasPrev ? '' : 'disabled'} title="上一章（⌘[ / Ctrl+[）" aria-label="上一章"><svg class="icon"><use href="#i-back"/></svg></button>
        <button type="button" class="btn btn-ghost btn-sm doc-nav-btn" id="nextDocBtn" ${hasNext ? '' : 'disabled'} title="下一章（⌘] / Ctrl+]）" aria-label="下一章"><svg class="icon"><use href="#i-arrow"/></svg></button>
        <button type="button" class="btn btn-ghost btn-sm" id="historyBtn" title="查看并恢复历史版本"><svg class="icon"><use href="#i-progress"/></svg><span class="long-label">历史</span></button>
        <button type="button" class="btn btn-ghost btn-sm" id="candidatesBtn" title="查看保存过的候选稿"><svg class="icon"><use href="#i-copy"/></svg><span class="long-label">候选稿</span></button>
        <button type="button" class="btn btn-ghost btn-sm" id="renameBtn"><svg class="icon"><use href="#i-pencil"/></svg><span class="long-label">改标题</span></button>
        <button type="button" class="btn btn-ghost btn-sm" id="focusBtn" title="专注模式：隐藏侧栏和写作助手（Esc 退出）"><svg class="icon"><use href="#i-eye"/></svg><span class="long-label">专注</span></button>
        <button type="button" class="btn btn-ghost btn-sm" id="exportBtn" title="导出成品或备份整库"><svg class="icon"><use href="#i-folder"/></svg><span class="long-label">导出</span></button>
        <button type="button" class="btn ${status === '定稿' ? 'btn-ghost' : 'btn-primary'} btn-sm" id="completeBtn" ${status === '定稿' ? 'disabled' : ''}><svg class="icon"><use href="#i-check"/></svg>${status === '定稿' ? '已定稿' : '完成本章'}</button>`;
    } else {
      const core = state.book.core.find(c => c.path === doc.path);
      // $('#docKind').textContent = '书稿档案 · 直接改字就行';
      // $('#docTitle').textContent = core ? core.label : String(doc.path).replace(/^.*\//, '').replace(/\.md$/i, '');
      actions.innerHTML = `
        <button type="button" class="btn btn-ghost btn-sm" id="planningBoardBtn" title="分卷、章节节拍与进度看板"><svg class="icon"><use href="#i-progress"/></svg><span class="long-label">卷章看板</span></button>
        <button type="button" class="btn btn-ghost btn-sm" id="storyMapBtn" title="人物关系图与故事时间线"><svg class="icon"><use href="#i-users"/></svg><span class="long-label">人物与时间线</span></button>
        <button type="button" class="btn btn-ghost btn-sm" id="archiveOverviewBtn" title="把档案里的表格整理成表单来改"><svg class="icon"><use href="#i-thread"/></svg><span class="long-label">档案总览</span></button>
        <button type="button" class="btn btn-ghost btn-sm" id="consistencyBtn" title="检查过期伏笔、状态落后和缺失摘要"><svg class="icon"><use href="#i-check"/></svg><span class="long-label">一致性检查</span></button>
        <button type="button" class="btn btn-ghost btn-sm" id="historyBtn" title="查看并恢复历史版本"><svg class="icon"><use href="#i-progress"/></svg><span class="long-label">历史版本</span></button>
        <button type="button" class="btn btn-ghost btn-sm" id="exportBtn" title="导出成品或备份整库"><svg class="icon"><use href="#i-folder"/></svg><span class="long-label">导出</span></button>`;
    }
  }

  /** 把文档内容装进对应的编辑器：章节用纯文本稿纸，档案用所见即所得排版。 */
  function showDocContent(doc) {
    const ed = $('#editor'), rich = $('#richEditor'), tb = $('#richToolbar');
    if (doc.is_chapter) {
      ed.value = doc.body || '';
      ed.hidden = false;
      rich.hidden = true;
      rich.innerHTML = '';
      tb.hidden = true;
      autoGrow();
    } else {
      rich.innerHTML = renderMarkdown(doc.body || '');
      rich.hidden = false;
      tb.hidden = false;
      ed.hidden = true;
    }
    state.selection = null;
    hideSelectionSlip(true);
    updateRewriteNotice();
    updateDocOutline(true);
  }

  async function openDoc(path, preloaded = null) {
    if (state.doc && state.dirty) await saveNow();
    const prevWasChapter = state.doc ? !!state.doc.is_chapter : null;
    if (state.doc && state.book && $('#paperWrap')) {
      docScrollMemo.set(state.book.name + '::' + state.doc.path, $('#paperWrap').scrollTop);
    }
    try {
      const doc = preloaded || (await api(`/api/books/${encodeURIComponent(state.book.name)}/file?path=${encodeURIComponent(path)}`)).doc;
      state.doc = doc;
      state.dirty = false;
      try { localStorage.setItem('mn-doc:' + state.book.name, doc.path); } catch (e) {}

      showDocContent(doc);
      updateDocHeader();
      updateWordStatus();
      setSaveState('saved', doc.updated_at);
      renderNav();
      syncAssistantKindForDoc(prevWasChapter);
      updateAssistantState();
      refreshSectionHint();
      resetPackGuide();
      $('#paperWrap').scrollTop = docScrollMemo.get(state.book.name + '::' + doc.path) || 0;
      closeMobileSidebar();
    } catch (e) {
      toast(e.message, { type: 'error' });
    }
  }

  async function gotoAdjacentChapter(dir) {
    if (!state.book || !state.doc) return;
    if (!state.doc.is_chapter) { toast('先在左边打开一章正文', { type: 'error' }); return; }
    const chapters = state.book.chapters || [];
    const idx = chapters.findIndex(c => c.path === state.doc.path);
    if (idx < 0) return;
    const target = chapters[idx + dir];
    if (!target) { toast(dir > 0 ? '已经是最后一章了' : '已经是第一章了'); return; }
    await openDoc(target.path);
  }

  function autoGrow() {
    const ed = $('#editor');
    if (!ed || ed.hidden) return;
    ed.style.height = 'auto';
    const min = Math.max(420, window.innerHeight - 270);
    ed.style.height = Math.max(ed.scrollHeight + 6, min) + 'px';
  }

  function updateWordStatus() {
    if (!state.doc) return;
    const wc = countWordsClient(currentBodyText());
    $('#wordCount').textContent = `约 ${fmt(wc)} 字`;
    const sb = $('.statusbar');
    if (state.doc.is_chapter) {
      sb.classList.remove('no-goal');
      const target = state.book.target_words || 3000;
      const pct = Math.min(100, Math.round(wc / target * 100));
      $('#goalText').textContent = `目标 ${fmt(target)} 字`;
      $('#goalFill').style.width = pct + '%';
      $('#goalBar').classList.toggle('done', wc >= target);
    } else {
      sb.classList.add('no-goal');
    }
  }

  // ------------------------------------------------------------------
  // 保存
  // ------------------------------------------------------------------
  function composeRaw() {
    const d = state.doc;
    const pre = d.prefix ? d.prefix.replace(/\n*$/, '\n\n') : '';
    if (d.is_chapter) {
      const head = d.heading || '';
      return pre + (head ? head + '\n\n' : '') + $('#editor').value;
    }
    return pre + editableToMarkdown($('#richEditor'));
  }

  function setSaveState(kind, detail) {
    const el = $('#saveState');
    if (!el) return;
    el.hidden = false;
    el.className = 'save-state ' + kind;
    if (kind === 'saving') el.textContent = '保存中…';
    else if (kind === 'saved') el.textContent = '已保存 ' + (detail && /\d{2}:\d{2}/.test(detail) && !/[年月]/.test(detail) ? detail : nowHM());
    else if (kind === 'dirty') el.textContent = '还没保存…';
    else if (kind === 'error') el.textContent = '保存失败，点这里重试';
  }

  function scheduleSave() {
    clearTimeout(state.saveTimer);
    state.saveTimer = setTimeout(() => { saveNow(); }, 900);
  }

  async function saveNow(force = false) {
    if (!state.doc) return true;
    if (state.saving) return true;
    if (!state.dirty && !force) return true;
    const d = state.doc;
    const text = composeRaw();
    clearTimeout(state.saveTimer); state.saveTimer = null;
    state.saving = true;
    setSaveState('saving');
    try {
      const res = await api(`/api/books/${encodeURIComponent(state.book.name)}/file`, {
        method: 'PUT',
        body: { path: d.path, text, base_version: force ? null : d.version },
      });
      // 只更新当前文档的版本信息（期间可能切换了文档，但保存请求是串行的）
      if (state.doc && state.doc.path === d.path) {
        state.doc.version = res.doc.version;
        state.doc.text = res.doc.text;
        state.doc.prefix = res.doc.prefix;
        state.doc.heading = res.doc.heading;
        state.doc.words = res.doc.words;
        state.doc.cn = res.doc.cn;
        state.dirty = false;
        setSaveState('saved');
      }
      state.sectionCache = new Map();
      const chapter = state.book && state.book.chapters.find(c => c.path === d.path);
      if (chapter) { chapter.words = res.doc.words; chapter.cn = res.doc.cn; }
      if (state.book) state.book.total_words = state.book.chapters.reduce((s, c) => s + (c.words || 0), 0);
      if (chapter) updateNavWords(d.path, res.doc.words);
      if (state.book) updateSideFoot();
      updateWordStatus();
      refreshDailyGoal();
      return true;
    } catch (e) {
      if (e.status === 409) { showConflictModal(); return false; }
      setSaveState('error');
      toast(e.message || '保存失败', { type: 'error' });
      return false;
    } finally {
      state.saving = false;
    }
  }

  function showConflictModal() {
    openModal(`<h2>这个文件刚在别处被改过了</h2>
      <p class="modal-text">可能是你在别的窗口或别的地方动过它。为了不弄丢稿子，自动保存已经先停下来了。你想怎么办？</p>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost" data-close>先不处理</button>
        <button type="button" class="btn btn-ghost" id="conflictReload">看最新的内容</button>
        <button type="button" class="btn btn-primary" id="conflictOverwrite">用我这里的覆盖</button>
      </div>`, (root) => {
      root.querySelector('#conflictReload').addEventListener('click', () => { closeModal(); state.dirty = false; openDoc(state.doc.path); });
      root.querySelector('#conflictOverwrite').addEventListener('click', () => { closeModal(); saveNow(true); });
    });
  }

  // ------------------------------------------------------------------
  // 实时排版：Markdown ⇄ 可编辑 HTML（档案页所见即所得，直接改文字）
  // ------------------------------------------------------------------
  function renderMarkdown(src) {
    const lines = String(src || '').replace(/\r\n?/g, '\n').split('\n');
    const out = [];
    let i = 0;
    let para = [];
    const inline = (s) => esc(s)
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/`([^`]+)`/g, '<code>$1</code>');
    const flushPara = () => { if (para.length) { out.push('<p>' + para.map(inline).join('<br>') + '</p>'); para = []; } };

    const listLine = (l) => {
      const m = l.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
      if (!m) return null;
      return { indent: m[1].replace(/\t/g, '  ').length, ordered: /\d/.test(m[2]), text: m[3] };
    };
    const buildList = (items) => {
      let html = '';
      const stack = [];
      const closeLi = () => {
        const top = stack[stack.length - 1];
        if (top && top.openLi) { html += '</li>'; top.openLi = false; }
      };
      for (const it of items) {
        while (stack.length && it.indent < stack[stack.length - 1].indent) {
          closeLi(); html += '</' + stack.pop().tag + '>';
        }
        if (!stack.length || it.indent > stack[stack.length - 1].indent) {
          const tag = it.ordered ? 'ol' : 'ul';
          stack.push({ indent: it.indent, tag, openLi: false });
          html += '<' + tag + '>';
        } else {
          closeLi();
        }
        html += '<li>' + inline(it.text);
        stack[stack.length - 1].openLi = true;
      }
      while (stack.length) { closeLi(); html += '</' + stack.pop().tag + '>'; }
      return html;
    };

    while (i < lines.length) {
      const line = lines[i];
      if (/^```/.test(line.trim())) {
        flushPara(); const buf = []; i++;
        while (i < lines.length && !/^```/.test(lines[i].trim())) { buf.push(lines[i]); i++; }
        i++; out.push('<pre><code>' + esc(buf.join('\n')) + '</code></pre>'); continue;
      }
      if (!line.trim()) { flushPara(); i++; continue; }
      let m;
      if ((m = line.match(/^(#{1,3})\s+(.*)$/))) {
        flushPara(); const lvl = m[1].length;
        out.push(`<h${lvl}>${inline(m[2])}</h${lvl}>`); i++; continue;
      }
      if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { flushPara(); out.push('<hr>'); i++; continue; }
      if (/^\s*>/.test(line)) {
        flushPara(); const buf = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) { buf.push(lines[i].replace(/^\s*>\s?/, '')); i++; }
        out.push('<blockquote>' + buf.map(inline).join('<br>') + '</blockquote>'); continue;
      }
      if (line.includes('|') && i + 1 < lines.length && lines[i + 1].includes('-') && /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1])) {
        flushPara();
        const parseRow = (l) => l.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
        const head = parseRow(line); i += 2; const rows = [];
        while (i < lines.length && lines[i].includes('|') && lines[i].trim()) { rows.push(parseRow(lines[i])); i++; }
        out.push('<table><thead><tr>' + head.map(c => `<th>${inline(c)}</th>`).join('') + '</tr></thead><tbody>' +
          rows.map(r => '<tr>' + r.map(c => `<td>${inline(c)}</td>`).join('') + '</tr>').join('') + '</tbody></table>');
        continue;
      }
      if (listLine(line)) {
        flushPara();
        const items = [];
        while (i < lines.length) {
          const it = listLine(lines[i]);
          if (it) { items.push(it); i++; continue; }
          let j = i;
          while (j < lines.length && !lines[j].trim()) j++;
          const next = j < lines.length ? listLine(lines[j]) : null;
          const prev = items[items.length - 1];
          if (next && prev && next.ordered === prev.ordered && next.indent === prev.indent) {
            i = j;
            continue;
          }
          break;
        }
        out.push(buildList(items)); continue;
      }
      para.push(line); i++;
    }
    flushPara();
    return out.join('\n');
  }

  function markdownLooksLikeBlock(text) {
    return /(^|\n)\s{0,3}(?:#{1,3}\s+|[-*+]\s+|\d+[.)]\s+|>\s?|```|\|.+\|)/m.test(text);
  }

  function setCaretToEnd(el) {
    const sel = window.getSelection();
    if (!sel) return;
    const r = document.createRange();
    r.selectNodeContents(el);
    r.collapse(false);
    sel.removeAllRanges();
    sel.addRange(r);
  }

  /** 某些浏览器会把整段 Markdown 塞进当前标题/段落里，这里把空壳块拆开。 */
  function normalizeRichBlocks(root) {
    if (!root) return;
    const blockTag = /^(H[1-6]|P|DIV|UL|OL|LI|BLOCKQUOTE|PRE|TABLE|HR)$/;
    const wrappers = 'h1,h2,h3,h4,h5,h6,p,div,li,blockquote';
    let changed = true;
    while (changed) {
      changed = false;
      for (const el of Array.from(root.querySelectorAll(wrappers))) {
        if (!el.parentNode) continue;
        if (!Array.from(el.children).some(c => blockTag.test(c.tagName))) continue;
        const clone = el.cloneNode(true);
        for (const c of Array.from(clone.children)) if (blockTag.test(c.tagName)) c.remove();
        if (clone.textContent.trim() || clone.querySelector('strong,em,code,a,br,img')) continue;
        const frag = document.createDocumentFragment();
        while (el.firstChild) frag.appendChild(el.firstChild);
        el.replaceWith(frag);
        changed = true;
      }
    }
  }

  /** 粘贴纯文本时识别 Markdown，并转成安全的所见即所得 HTML；普通单行文字仍按原样插入。 */
  function insertRichText(text) {
    const raw = String(text || '').replace(/\r\n?/g, '\n');
    if (!raw) return;
    const block = raw.includes('\n') || markdownLooksLikeBlock(raw);
    let html;
    if (block) {
      html = renderMarkdown(raw);
    } else {
      html = esc(raw)
        .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
        .replace(/`([^`]+)`/g, '<code>$1</code>');
    }
    if (!html) return;
    if (!block && html === esc(raw)) {
      document.execCommand('insertText', false, raw);
      return;
    }

    const editor = $('#richEditor');
    if (block && editor) {
      const sel = window.getSelection();
      const range = sel && sel.rangeCount ? sel.getRangeAt(0) : null;
      const inside = !!(range && editor.contains(range.commonAncestorContainer));
      const compact = (val) => String(val || '').replace(/[\s\u200b\ufeff]+/g, '');
      const editorEmpty = !compact(editor.innerText) && !editor.querySelector('img,hr,table,ul,ol,blockquote,pre');
      const wholeSelected = !!(inside && range && !range.collapsed && compact(range.toString()) === compact(editor.innerText));
      if (inside && (editorEmpty || wholeSelected)) {
        editor.innerHTML = html;
        setCaretToEnd(editor);
        return;
      }
    }

    const ok = document.execCommand('insertHTML', false, html);
    if (!ok) {
      document.execCommand('insertText', false, raw);
    } else if (block) {
      normalizeRichBlocks($('#richEditor'));
    }
  }

  /** 把 contenteditable 里的排版结果转回 Markdown（只支持档案用到的那些格式）。 */
  function editableToMarkdown(root) {
    const lines = [];
    const childrenToMd = (node) => Array.from(node.childNodes).map(nodeToMd).join('');
    const nodeToMd = (node) => {
      if (node.nodeType === 3) return node.nodeValue.replace(/\u00a0/g, ' ');
      if (node.nodeType !== 1) return '';
      const tag = node.tagName.toLowerCase();
      if (tag === 'br') return '\n';
      if (tag === 'strong' || tag === 'b') { const t = childrenToMd(node).trim(); return t ? '**' + t + '**' : ''; }
      if (tag === 'em' || tag === 'i') { const t = childrenToMd(node).trim(); return t ? '*' + t + '*' : ''; }
      if (tag === 'code') return '`' + node.textContent + '`';
      return childrenToMd(node);
    };
    const inlineOf = (node) => childrenToMd(node).replace(/\n+$/g, '');
    const escapeCell = (s) => String(s || '').replace(/\n+/g, ' ').replace(/\|/g, '｜').trim();

    const serializeList = (listEl, depth) => {
      const ordered = listEl.tagName.toLowerCase() === 'ol';
      let idx = 1;
      for (const li of Array.from(listEl.children)) {
        if (li.tagName.toLowerCase() !== 'li') continue;
        let text = '';
        const nested = [];
        for (const cn of Array.from(li.childNodes)) {
          if (cn.nodeType === 1 && ['ul', 'ol'].includes(cn.tagName.toLowerCase())) nested.push(cn);
          else text += nodeToMd(cn);
        }
        text = text.replace(/\n+/g, ' ').trim();
        lines.push('  '.repeat(depth) + (ordered ? (idx + '.') : '-') + ' ' + text);
        for (const n of nested) serializeList(n, depth + 1);
        idx++;
      }
    };

    const serializeTable = (table) => {
      const rows = Array.from(table.querySelectorAll('tr'));
      if (!rows.length) return;
      const cellsOf = (tr) => Array.from(tr.children).map(c => escapeCell(childrenToMd(c)));
      const head = cellsOf(rows[0]);
      if (!head.length) return;
      const width = head.length;
      const pad = (cells) => { while (cells.length < width) cells.push(''); return cells.slice(0, width); };
      lines.push('| ' + pad(head).join(' | ') + ' |');
      lines.push('| ' + head.map(() => ':---').join(' | ') + ' |');
      for (let r = 1; r < rows.length; r++) lines.push('| ' + pad(cellsOf(rows[r])).join(' | ') + ' |');
    };

    const walkBlocks = (container) => {
      for (const node of Array.from(container.childNodes)) {
        if (node.nodeType === 3) {
          const t = node.nodeValue.replace(/\u00a0/g, ' ').trim();
          if (t) lines.push(t, '');
          continue;
        }
        if (node.nodeType !== 1) continue;
        const tag = node.tagName.toLowerCase();
        if (tag === 'h1') lines.push('# ' + inlineOf(node).trim(), '');
        else if (tag === 'h2') lines.push('## ' + inlineOf(node).trim(), '');
        else if (tag === 'h3' || tag === 'h4') lines.push('### ' + inlineOf(node).trim(), '');
        else if (tag === 'ul' || tag === 'ol') { serializeList(node, 0); lines.push(''); }
        else if (tag === 'blockquote') { inlineOf(node).split('\n').forEach(l => lines.push('> ' + l.trim())); lines.push(''); }
        else if (tag === 'hr') lines.push('---', '');
        else if (tag === 'table') { serializeTable(node); lines.push(''); }
        else if (tag === 'pre') lines.push('```', node.textContent.replace(/\n$/, ''), '```', '');
        else if (tag === 'p' || tag === 'div') {
          const hasBlock = Array.from(node.children).some(c => ['p', 'div', 'h1', 'h2', 'h3', 'ul', 'ol', 'table', 'blockquote'].includes(c.tagName.toLowerCase()));
          if (hasBlock) walkBlocks(node);
          else lines.push(inlineOf(node), '');
        }
        else if (tag === 'br') { /* 顶层 br 忽略 */ }
        else lines.push(inlineOf(node), '');
      }
    };
    walkBlocks(root);
    return lines.join('\n').replace(/\n{3,}/g, '\n\n').replace(/^\n+/, '').replace(/\s+$/, '') + '\n';
  }

  // ---------- 实时排版的输入与工具条 ----------
  function currentBodyText() {
    if (!state.doc) return '';
    return state.doc.is_chapter ? $('#editor').value : editableToMarkdown($('#richEditor'));
  }

  function richInput() {
    state.dirty = true;
    setSaveState('dirty');
    updateWordStatus();
    scheduleSave();
    clearTimeout(state.outlineTimer);
    state.outlineTimer = setTimeout(() => updateDocOutline(false), 350);
  }

  function currentSelectionBlock() {
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount) return null;
    let node = sel.anchorNode;
    if (!node) return null;
    const el = node.nodeType === 1 ? node : node.parentElement;
    if (!el || !$('#richEditor').contains(el)) return null;
    return { sel, el };
  }

  function setBlockTag(tag) {
    const cur = currentSelectionBlock();
    if (!cur) { toast('先点一下要改的那段文字，再选格式'); return; }
    const block = cur.el.closest('h1,h2,h3,h4,p,div,li,blockquote');
    if (!block || !$('#richEditor').contains(block)) return;
    if (block.tagName.toLowerCase() === 'li') { toast('列表里的文字不能直接改成标题，可以把光标放到列表外面再试'); return; }
    if (block.tagName.toLowerCase() === tag) return;
    const el = document.createElement(tag);
    while (block.firstChild) el.appendChild(block.firstChild);
    block.replaceWith(el);
    const range = document.createRange();
    range.selectNodeContents(el); range.collapse(false);
    cur.sel.removeAllRanges(); cur.sel.addRange(range);
    richInput();
  }

  function addTableRow() {
    const cur = currentSelectionBlock();
    if (!cur) { toast('先把光标点进表格里，再点「＋ 表格行」'); return; }
    const cell = cur.el.closest('td,th');
    if (!cell) { toast('先把光标点进表格里，再点「＋ 表格行」'); return; }
    const tr = cell.closest('tr');
    const table = cell.closest('table');
    const cols = Math.max(1, table.rows[0] ? table.rows[0].cells.length : 6);
    const newTr = document.createElement('tr');
    for (let i = 0; i < cols; i++) { const td = document.createElement('td'); td.innerHTML = '<br>'; newTr.appendChild(td); }
    if (tr.closest('thead')) {
      let tbody = table.tBodies[0];
      if (!tbody) { tbody = document.createElement('tbody'); table.appendChild(tbody); }
      tbody.insertBefore(newTr, tbody.firstChild);
    } else {
      tr.parentNode.insertBefore(newTr, tr.nextSibling);
    }
    const range = document.createRange();
    range.setStart(newTr.cells[0], 0); range.collapse(true);
    cur.sel.removeAllRanges(); cur.sel.addRange(range);
    richInput();
  }

  function onRichToolbar(e) {
    const btn = e.target.closest('button[data-tb]');
    if (!btn) return;
    const act = btn.dataset.tb;
    if (act === 'bold') {
      const cur = currentSelectionBlock();
      if (!cur) { toast('先选中要加粗的文字，再点「加粗」'); return; }
      if (cur.sel.isCollapsed) { toast('先选中要加粗的文字，再点「加粗」'); return; }
      document.execCommand('bold');
      richInput();
    } else if (act === 'h2' || act === 'h3' || act === 'p') {
      setBlockTag(act);
    } else if (act === 'ul' || act === 'ol') {
      const cur = currentSelectionBlock();
      if (!cur) { toast('先点一下要变成列表的文字，再选列表'); return; }
      document.execCommand(act === 'ul' ? 'insertUnorderedList' : 'insertOrderedList');
      richInput();
    } else if (act === 'row') {
      addTableRow();
    }
  }

  // ------------------------------------------------------------------
  // Markdown 输入规则：在所见即所得编辑器里直接敲 Markdown 也能即时变格式
  //   # / ## / ### + 空格 → 标题；> + 空格 → 引用；
  //   - / * + 空格 → 无序列表；1. + 空格 → 编号列表；
  //   **粗体**、`行内代码` 敲完收尾符号自动转换
  // ------------------------------------------------------------------
  function _caretBlock() {
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount || !sel.isCollapsed) return null;
    const node = sel.anchorNode;
    if (!node) return null;
    const el = node.nodeType === 1 ? node : node.parentElement;
    if (!el || !$('#richEditor').contains(el)) return null;
    return { sel, el };
  }

  function _textBeforeCaret(block, sel) {
    try {
      const r = sel.getRangeAt(0).cloneRange();
      r.selectNodeContents(block);
      r.setEnd(sel.getRangeAt(0).endContainer, sel.getRangeAt(0).endOffset);
      return r.toString();
    } catch (e) { return null; }
  }

  function _placeCaretAtStart(el) {
    const sel = window.getSelection();
    const r = document.createRange();
    r.setStart(el, 0);
    r.collapse(true);
    sel.removeAllRanges();
    sel.addRange(r);
  }

  function tryMarkdownBlockRule() {
    const cur = _caretBlock();
    if (!cur) return false;
    const { sel, el } = cur;
    if (el.closest('td, th, li, blockquote, h1, h2, h3')) return false;
    const block = el.closest('p, div');
    if (!block || !$('#richEditor').contains(block)) return false;
    const before = (_textBeforeCaret(block, sel) || '').replace(/\u00a0/g, ' ');
    const m = before.match(/^(#{1,3}|>|[-*+]|1[.)])\s$/);
    if (!m) return false;
    const mark = m[1];
    let repl;
    if (/^#{1,3}$/.test(mark)) {
      repl = document.createElement('h' + mark.length);
      repl.innerHTML = '<br>';
    } else if (mark === '>') {
      repl = document.createElement('blockquote');
      repl.innerHTML = '<br>';
    } else if (mark === '-' || mark === '*' || mark === '+') {
      repl = document.createElement('ul');
      const li = document.createElement('li'); li.innerHTML = '<br>';
      repl.appendChild(li);
    } else {
      repl = document.createElement('ol');
      const li = document.createElement('li'); li.innerHTML = '<br>';
      repl.appendChild(li);
    }
    block.replaceWith(repl);
    _placeCaretAtStart((repl.tagName === 'UL' || repl.tagName === 'OL') ? repl.firstChild : repl);
    return true;
  }

  function tryMarkdownInlineRule() {
    const cur = _caretBlock();
    if (!cur) return false;
    const { sel } = cur;
    const range = sel.getRangeAt(0);
    const node = range.startContainer;
    if (!node || node.nodeType !== 3) return false;
    const parent = node.parentElement;
    if (!parent || !$('#richEditor').contains(parent)) return false;
    if (parent.closest('strong, code')) return false;
    const text = node.nodeValue || '';
    const off = range.startOffset;
    const before = text.slice(0, off);
    const b = before.match(/\*\*([^*\n]+)\*\*$/);
    const c = before.match(/`([^`\n]+)`$/);
    const m = b || c;
    if (!m) return false;
    const start = m.index, inner = m[1];
    const frag = document.createDocumentFragment();
    if (start > 0) frag.appendChild(document.createTextNode(text.slice(0, start)));
    const tag = document.createElement(b ? 'strong' : 'code');
    tag.textContent = inner;
    frag.appendChild(tag);
    if (off < text.length) frag.appendChild(document.createTextNode(text.slice(off)));
    parent.replaceChild(frag, node);
    const r = document.createRange();
    r.setStartAfter(tag); r.collapse(true);
    sel.removeAllRanges(); sel.addRange(r);
    return true;
  }

  function onRichKeydown(e) {
    if (e.key !== 'Enter' || e.shiftKey || e.metaKey || e.ctrlKey || e.altKey || e.isComposing) return;
    const cur = _caretBlock();
    if (!cur) return;
    const { sel, el } = cur;
    const block = el.closest('h1, h2, h3, blockquote');
    if (!block || !$('#richEditor').contains(block)) return;
    // 光标在标题 / 引用末尾时，回车另起一个正文段落；在中间回车仍按浏览器默认拆分
    try {
      const r = sel.getRangeAt(0).cloneRange();
      r.selectNodeContents(block);
      r.setStart(sel.getRangeAt(0).endContainer, sel.getRangeAt(0).endOffset);
      if (r.toString().trim() !== '') return;
    } catch (err) { return; }
    e.preventDefault();
    const p = document.createElement('p');
    p.innerHTML = '<br>';
    block.parentNode.insertBefore(p, block.nextSibling);
    _placeCaretAtStart(p);
    richInput();
  }

  // ------------------------------------------------------------------
  // 本文目录（纸张左侧的页边目录；空间够时出现，可收起成细条；点跳转、滚动高亮）
  // ------------------------------------------------------------------
  const OUTLINE_MIN_WIDTH = 640; // 桌面区宽度 ≥ 此值才显示目录；太窄时自动隐藏，把空间让给稿纸
  let outlineSignature = '';

  function updateDocOutline(force = false) {
    const wrap = $('#paperWrap');
    const outline = $('#docOutline');
    if (!wrap || !outline) return;
    const isCore = !!(state.doc && !state.doc.is_chapter);
    const root = $('#richEditor');
    // 目录收录 h2 / h3，以及正文里额外用 "# " 生成的一级标题（跳过文档最上面作为标题的那一个 h1）
    const docTitleH1 = root.querySelector('h1');
    const hs = isCore ? Array.from(root.querySelectorAll('h1, h2, h3')).filter(h => h !== docTitleH1) : [];
    const sig = hs.map(h => h.tagName + ':' + h.textContent.trim()).join('|');
    state.outlineHeadings = hs;

    const show = isCore && hs.length >= 2 && wrap.clientWidth >= OUTLINE_MIN_WIDTH;
    outline.hidden = !show;
    if (!show) return;

    const open = state.outlineOpen;
    const renderSig = sig + '|' + (open ? 'open' : 'closed');
    if (force || renderSig !== outlineSignature) {
      outlineSignature = renderSig;
      if (!open) {
        outline.innerHTML = '<button type="button" class="outline-rail" data-outline-toggle="expand" title="展开本文目录"><span class="rail-text">本文目录</span><svg class="icon"><use href="#i-arrow"/></svg></button>';
      } else {
        outline.innerHTML = '<div class="doc-outline-head"><p class="doc-outline-title">本文目录</p>' +
          '<button type="button" class="outline-collapse-btn" data-outline-toggle="collapse" title="收起目录，把空间让给稿纸"><svg class="icon"><use href="#i-back"/></svg></button></div>' +
          hs.map((h, i) => {
            const text = h.textContent.trim() || '（未命名）';
            return `<button type="button" class="toc-item ${h.tagName === 'H3' ? 'lvl-3' : 'lvl-2'}" data-i="${i}" title="${esc(text)}">${esc(text)}</button>`;
          }).join('');
      }
    }
    outline.classList.toggle('collapsed', !open);
    if (open) updateOutlineActive();
  }

  function updateOutlineActive() {
    const hs = state.outlineHeadings || [];
    const outline = $('#docOutline');
    if (!hs.length || !outline || outline.hidden || outline.classList.contains('collapsed')) return;
    const threshold = $('#paperWrap').getBoundingClientRect().top + 108;
    let active = 0;
    for (let i = 0; i < hs.length; i++) {
      if (hs[i].getBoundingClientRect().top <= threshold) active = i;
    }
    $$('.toc-item', outline).forEach((el, i) => el.classList.toggle('active', i === active));
  }

  function setOutlineOpen(open) {
    state.outlineOpen = !!open;
    try { localStorage.setItem('mn-outline-open', state.outlineOpen ? '1' : '0'); } catch (e) {}
    updateDocOutline(true);
  }

  function onOutlineClick(e) {
    const toggle = e.target.closest('[data-outline-toggle]');
    if (toggle) {
      setOutlineOpen(toggle.dataset.outlineToggle === 'expand');
      return;
    }
    const btn = e.target.closest('.toc-item');
    if (!btn) return;
    const i = Number(btn.dataset.i);
    const h = (state.outlineHeadings || [])[i];
    if (!h) return;
    h.scrollIntoView({ behavior: 'smooth', block: 'start' });
    $$('.toc-item', $('#docOutline')).forEach((el, k) => el.classList.toggle('active', k === i));
  }

  // ------------------------------------------------------------------
  // 新建 / 删除 / 章节操作
  // ------------------------------------------------------------------
  function showNewBookModal() {
    openModal(`<h2>新建一本书</h2>
      <p class="modal-lede">先起个名字就能开写。题材和想法都可以以后再改。</p>
      <form id="newBookForm" novalidate>
        <div class="form-field"><label for="nbTitle">书名</label>
          <input id="nbTitle" name="title" maxlength="40" placeholder="例如：长安雾夜" autocomplete="off"></div>
        <div class="form-field"><label for="nbGenre">题材 / 类型 <span class="opt">（可不填）</span></label>
          <input id="nbGenre" name="genre" maxlength="30" placeholder="例如：悬疑、仙侠、都市言情" autocomplete="off"></div>
        <div class="form-field"><label for="nbIdea">一句话想法 <span class="opt">（可不填）</span></label>
          <textarea id="nbIdea" name="idea" rows="2" placeholder="主角是谁？想要什么？最大的阻碍是什么？"></textarea></div>
        <div class="modal-actions">
          <button type="button" class="btn btn-ghost" data-close>取消</button>
          <button type="submit" class="btn btn-primary" id="nbSubmit">创建，开始写</button>
        </div>
      </form>`, (root) => {
      const form = root.querySelector('#newBookForm');
      form.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const title = root.querySelector('#nbTitle').value.trim();
        if (!title) { toast('先给这本书起个名字吧', { type: 'error' }); root.querySelector('#nbTitle').focus(); return; }
        const btn = root.querySelector('#nbSubmit');
        btn.disabled = true; btn.textContent = '正在建…';
        try {
          const data = await api('/api/books', {
            method: 'POST',
            body: {
              title,
              genre: root.querySelector('#nbGenre').value.trim(),
              idea: root.querySelector('#nbIdea').value.trim(),
            },
          });
          closeModal();
          await refreshBootstrap();
          toast(`《${data.book.title}》建好了，从总纲开始写吧`);
          await openBook(data.book.name);
        } catch (e) {
          toast(e.message, { type: 'error' });
          btn.disabled = false; btn.textContent = '创建，开始写';
        }
      });
    });
  }

  function showDeleteModal(name) {
    const b = state.books.find(x => x.name === name);
    if (!b) return;
    openModal(`<h2>把《${esc(b.title)}》从书架上拿下来？</h2>
      <p class="modal-text">它会被移到「回收站」文件夹里，不会真的删掉。以后后悔了还能去那里找回来。</p>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost" data-close>再想想</button>
        <button type="button" class="btn btn-primary" id="delConfirm">移到回收站</button>
      </div>`, (root) => {
      root.querySelector('#delConfirm').addEventListener('click', async () => {
        try {
          await api('/api/books/' + encodeURIComponent(name), { method: 'DELETE' });
          closeModal();
          try { if (localStorage.getItem('mn-last-book') === name) localStorage.removeItem('mn-last-book'); } catch (e) {}
          await refreshBootstrap();
          renderShelf();
          toast(`《${b.title}》已经移到回收站了`);
        } catch (e) { toast(e.message, { type: 'error' }); }
      });
    });
  }

  function showNewChapterModal() {
    const nextNum = state.book.next_chapter || (Math.max(0, ...state.book.chapters.map(c => c.num || 0)) + 1);
    openModal(`<h2>新建章节</h2>
      <p class="modal-lede">第 ${nextNum} 章。先给这一章起个标题——之后的摘要卡、当前进度都会引用它，事后再改容易对不上。</p>
      <form id="newChapterForm" novalidate>
        <div class="form-field"><label for="ncTitle">章节标题</label>
          <input id="ncTitle" name="title" maxlength="40" placeholder="例如：雾起西市" autocomplete="off" required></div>
        <div class="modal-actions">
          <button type="button" class="btn btn-ghost" data-close>取消</button>
          <button type="submit" class="btn btn-primary" id="ncSubmit">开始写这一章</button>
        </div>
      </form>`, (root) => {
      const form = root.querySelector('#newChapterForm');
      form.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const title = root.querySelector('#ncTitle').value.trim();
        if (!title) { toast('先给这一章起个标题', { type: 'error' }); root.querySelector('#ncTitle').focus(); return; }
        const btn = root.querySelector('#ncSubmit');
        btn.disabled = true; btn.textContent = '正在建…';
        try {
          const data = await api(`/api/books/${encodeURIComponent(state.book.name)}/chapters`, {
            method: 'POST', body: { title },
          });
          closeModal();
          state.book = data.book;
          renderWorkspaceShell();
          await openDoc(data.doc.path, data.doc);
          toast('新章节建好了，开始写吧');
        } catch (e) {
          toast(e.message, { type: 'error' });
          btn.disabled = false; btn.textContent = '开始写这一章';
        }
      });
    });
  }

  async function completeChapter() {
    if (!state.doc || !state.doc.is_chapter) return;
    if (state.dirty) { const ok = await saveNow(); if (!ok) return; }
    try {
      const res = await api(`/api/books/${encodeURIComponent(state.book.name)}/chapters/complete`, {
        method: 'POST', body: { path: state.doc.path },
      });
      state.book = res.book;
      state.doc = res.chapter;
      state.dirty = false;
      showDocContent(state.doc);
      updateDocHeader(); updateWordStatus(); renderNav(); setSaveState('saved');
      updateAssistantState();
      refreshDailyGoal(true);
      toast('这一章已完成，《当前进度》也帮你更新好了');
      showNextStep();
    } catch (e) {
      toast(e.message, { type: 'error' });
    }
  }

  // ---------- 写完一章后的下一步引导 / 每日目标 / 专注模式 ----------
  function showNextStep() {
    if (!state.doc || !state.doc.is_chapter) return;
    const ch = (state.book.chapters || []).find(c => c.path === state.doc.path) || {};
    const num = ch.num || 0;
    const next = num + 1;
    openModal(`<h2>第 ${num} 章完成，下一步做点什么？</h2>
      <p class="modal-lede">定稿之后顺手把长篇的「记忆」补上，后面写起来会省很多事。</p>
      <div class="next-step-list">
        <button type="button" class="next-step" data-next="summary"><b>① 生成本章摘要卡</b><span>写后续章节时，写作包会自动带上最近几章的摘要。</span></button>
        <button type="button" class="next-step" data-next="archive"><b>② 提取档案变更候选</b><span>把本章的人物状态、关系、伏笔变化整理成待确认清单。</span></button>
        <button type="button" class="next-step" data-next="outline"><b>③ 出第 ${next} 章细纲</b><span>基于最新进度，列出场景节拍和章末钩子。</span></button>
        <button type="button" class="next-step" data-next="next"><b>④ 直接新建第 ${next} 章开写</b><span>新开一章空白稿纸，写作包会自动带入前情与摘要。</span></button>
      </div>
      <div class="modal-actions"><button type="button" class="btn btn-ghost" data-close>先歇会儿</button></div>`, (root) => {
      root.querySelector('.next-step-list').addEventListener('click', async (e) => {
        const b = e.target.closest('[data-next]');
        if (!b) return;
        const act = b.dataset.next;
        closeModal();
        if (act === 'next') { await createNextChapter(); return; }
        setAsstKind(act);
        openAssistant();
        const label = act === 'summary' ? '章节摘要' : act === 'archive' ? '档案变更候选' : '出细纲';
        setTimeout(async () => {
          if (currentAiProvider()) {
            await onRunLocalAI();
          } else {
            toast(`已切到「${label}」，还没有可用的 AI，先把写作包复制给你`);
            await onCopyPack();
          }
        }, 40);
      });
    }, { className: 'modal-card-next', focusFirst: false });
  }

  function createNextChapter() {
    const chs = state.book.chapters || [];
    const nextNum = chs.reduce((m, c) => Math.max(m, c.num || 0), 0) + 1;
    openModal(`<h2>新建第 ${nextNum} 章</h2>
      <p class="modal-lede">给这一章起个标题（之后也能在「改标题」里改）。</p>
      <div class="form-field"><label for="nextChTitle">章节标题</label>
        <input id="nextChTitle" class="bk-note" maxlength="40" placeholder="例如：电梯里的第八个人"></div>
      <div class="modal-actions"><button type="button" class="btn btn-ghost" data-close>取消</button>
        <button type="button" class="btn btn-primary" id="nextChCreate">创建并开始写</button></div>`, (root) => {
      root.querySelector('#nextChCreate').addEventListener('click', async () => {
        const title = (root.querySelector('#nextChTitle').value || '').trim();
        if (!title) { toast('先给这一章起个标题', { type: 'error' }); root.querySelector('#nextChTitle').focus(); return; }
        try {
          const res = await api(`/api/books/${encodeURIComponent(state.book.name)}/chapters`, { method: 'POST', body: { title } });
          closeModal();
          state.book = res.book;
          renderNav();
          await openDoc(res.doc.path);
          toast('新章节建好了，直接开写吧');
        } catch (e) { toast(e.message, { type: 'error' }); }
      });
    }, { className: 'modal-card-next', focusFirst: true });
  }

  const DAILY_GOAL_KEY = 'mn-daily-goal';
  let _dailyFetchAt = 0;
  function getDailyGoal() {
    let v = 2000;
    try {
      const raw = parseInt(localStorage.getItem(DAILY_GOAL_KEY) || '', 10);
      if (raw >= 100 && raw <= 50000) v = raw;
    } catch (e) { /* 忽略 */ }
    return v;
  }
  function setDailyGoal(v) {
    try { localStorage.setItem(DAILY_GOAL_KEY, String(v)); } catch (e) { /* 忽略 */ }
  }
  function paintDailyGoal(today) {
    const el = $('#dailyGoalBtn');
    if (!el) return;
    const goal = getDailyGoal();
    const done = today >= goal;
    el.textContent = done ? `今日 ${fmt(today)} 字 · 目标已达成 ✓` : `今日 ${fmt(today)} / ${fmt(goal)} 字`;
    el.classList.toggle('done', done);
  }
  async function refreshDailyGoal(force = false) {
    if (!state.book) return;
    if (!force && Date.now() - _dailyFetchAt < 5000) { paintDailyGoal(state.dailyWords || 0); return; }
    _dailyFetchAt = Date.now();
    try {
      const st = await api(`/api/books/${encodeURIComponent(state.book.name)}/stats`);
      state.dailyWords = st.today_words || 0;
    } catch (e) { /* 忽略 */ }
    paintDailyGoal(state.dailyWords || 0);
  }
  function editDailyGoal() {
    const cur = getDailyGoal();
    openModal(`<h2>每日字数目标</h2>
      <p class="modal-lede">设置每天想写的字数，状态栏会显示今天的进度。这个设置只保存在这台电脑上。</p>
      <div class="form-field"><label for="dailyGoalInput">每日目标字数</label>
        <input id="dailyGoalInput" type="number" min="100" max="50000" step="100" value="${cur}" class="bk-note"></div>
      <div class="modal-actions"><button type="button" class="btn btn-ghost" data-close>取消</button>
        <button type="button" class="btn btn-primary" id="dailyGoalSave">保存目标</button></div>`, (root) => {
      root.querySelector('#dailyGoalSave').addEventListener('click', () => {
        const v = parseInt(root.querySelector('#dailyGoalInput').value, 10);
        if (!(v >= 100 && v <= 50000)) { toast('目标字数请填 100 到 50000 之间', { type: 'error' }); return; }
        setDailyGoal(v);
        closeModal();
        paintDailyGoal(state.dailyWords || 0);
        toast(`每日目标已设为 ${fmt(v)} 字`);
      });
    }, { className: 'modal-card-daily', focusFirst: true });
  }

  function setFocusMode(on) {
    document.body.classList.toggle('focus-mode', !!on);
    if (on) {
      try { closeMobileSidebar(); } catch (e) { /* 忽略 */ }
    }
  }

  function showRenameModal() {
    if (!state.doc || !state.doc.is_chapter) return;
    const chapter = state.book.chapters.find(c => c.path === state.doc.path);
    const cur = chapter ? chapter.title : '';
    openModal(`<h2>改个章节标题</h2>
      <form id="renameForm" novalidate>
        <div class="form-field"><label for="rnTitle">章节标题</label>
          <input id="rnTitle" maxlength="40" value="${esc(cur)}" autocomplete="off"></div>
        <div class="modal-actions">
          <button type="button" class="btn btn-ghost" data-close>取消</button>
          <button type="submit" class="btn btn-primary" id="rnSubmit">改好了</button>
        </div>
      </form>`, (root) => {
      const form = root.querySelector('#renameForm');
      form.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const title = root.querySelector('#rnTitle').value.trim();
        if (!title) { toast('标题不能是空的', { type: 'error' }); return; }
        const btn = root.querySelector('#rnSubmit'); btn.disabled = true;
        try {
          const data = await api(`/api/books/${encodeURIComponent(state.book.name)}/chapters/rename`, {
            method: 'POST', body: { path: state.doc.path, title },
          });
          closeModal();
          state.book = data.book;
          state.doc = data.doc;
          state.dirty = false;
          try { localStorage.setItem('mn-doc:' + state.book.name, state.doc.path); } catch (e) {}
          showDocContent(state.doc);
          updateDocHeader(); renderNav();
          const syncedCount = (data.doc.synced || []).length;
          toast(syncedCount ? `标题改好了，并同步更新了 ${syncedCount} 处档案引用` : '标题改好了');
        } catch (e) {
          toast(e.message, { type: 'error' });
          btn.disabled = false;
        }
      });
    });
  }

  // ------------------------------------------------------------------
  // 写作助手
  // ------------------------------------------------------------------
  /** 记住用户拖拽后的输入框高度（下次打开还是这个高度） */
  function initAssistantHeights() {
    ['extraNote', 'aiReply'].forEach((id) => {
      try {
        const h = parseInt(localStorage.getItem('mn-h:' + id) || '', 10);
        if (h >= 60 && h <= 900) $('#' + id).style.height = h + 'px';
      } catch (e) { /* 忽略 */ }
    });
  }
  function saveAssistantHeights() {
    ['extraNote', 'aiReply'].forEach((id) => {
      const el = $('#' + id);
      if (!el) return;
      const h = Math.round(el.getBoundingClientRect().height);
      if (h >= 60) { try { localStorage.setItem('mn-h:' + id, String(h)); } catch (e) { /* 忽略 */ } }
    });
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (e) { /* 继续尝试旧办法 */ }
    try {
      const ta = document.createElement('textarea');
      ta.value = text; ta.style.position = 'fixed'; ta.style.top = '0'; ta.style.left = '-9999px';
      document.body.appendChild(ta); ta.focus(); ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      return ok;
    } catch (e) { return false; }
  }

  async function buildPack(kind) {
    const data = await api(`/api/books/${encodeURIComponent(state.book.name)}/pack`, {
      method: 'POST',
      body: { kind, path: state.doc ? state.doc.path : null, extra: $('#extraNote').value },
    });
    state.lastPack = data;
    let meta = `包里装了：${data.sources.map(s => s.label).join('、')}（约 ${fmt(data.chars)} 字）`;
    if (data.budget && data.budget.trimmed && data.budget.trimmed.length) {
      meta += ` · 已按预算精简：${data.budget.trimmed.join('、')}`;
    }
    $('#packMeta').textContent = meta;
    return data;
  }

  function userCanUse(kind) {
    if (kind === 'outline' || kind === 'resume' || kind === 'volume' || kind === 'planning' || kind === 'inspiration' || kind === 'section') return true;
    return !!(state.doc && state.doc.is_chapter);
  }

  function aiProviders() {
    const out = [];
    const engines = (state.ai && state.ai.engines) || [];
    for (const e of engines) {
      if (e && e.available) out.push({ id: e.id, label: e.label || e.id, kind: 'cli', path: e.path || '' });
    }
    const api = (state.ai && state.ai.api) || {};
    if (api.configured) {
      out.push({
        id: 'api',
        label: api.model ? `自定义 API · ${api.model}` : '自定义 API',
        kind: 'api',
        model: api.model || '',
      });
    }
    return out;
  }

  function currentAiProvider() {
    return aiProviders().find(p => p.id === state.aiEngine) || null;
  }

  function rememberAiEngine(id) {
    state.aiEngine = id || null;
    try {
      if (id) localStorage.setItem('mn-ai-engine', id);
      else localStorage.removeItem('mn-ai-engine');
    } catch (e) { /* 忽略 */ }
  }

  /** 初始化「AI 来源」下拉框：本机 CLI 与自定义 API 分组显示。 */
  function initAiEngineSelect() {
    const sel = $('#aiEngineSelect');
    if (!sel) return;
    const providers = aiProviders();
    if (!providers.length) {
      sel.innerHTML = '<option value="">还没有可用 AI</option>';
      sel.disabled = true;
      rememberAiEngine(null);
      updateLocalAiHint();
      return;
    }
    const cli = providers.filter(p => p.kind === 'cli');
    const apiList = providers.filter(p => p.kind === 'api');
    let html = '';
    if (cli.length) {
      html += `<optgroup label="本机命令行">` + cli.map(p => `<option value="${esc(p.id)}">${esc(p.label)}</option>`).join('') + `</optgroup>`;
    }
    if (apiList.length) {
      html += `<optgroup label="自定义 API">` + apiList.map(p => `<option value="${esc(p.id)}">${esc(p.label)}</option>`).join('') + `</optgroup>`;
    }
    sel.innerHTML = html;
    let saved = state.aiEngine;
    if (!providers.some(p => p.id === saved) && state.ai && state.ai.selected) saved = state.ai.selected;
    if (!providers.some(p => p.id === saved) && state.ai && state.ai.default) saved = state.ai.default;
    if (!providers.some(p => p.id === saved)) saved = providers[0].id;
    rememberAiEngine(saved);
    sel.value = saved;
    sel.disabled = state.assistant.busy;
    updateLocalAiHint();
  }

  function updateLocalAiHint() {
    const el = $('#localAiHint');
    if (!el) return;
    const providers = aiProviders();
    if (!providers.length) {
      el.textContent = '还没有可用的 AI。点“AI 设置”识别本机 CLI，或填写自己的 API。';
      return;
    }
    const cur = currentAiProvider();
    if (!cur) { el.textContent = '选一个可用的 AI 来源，或者打开「AI 设置」重新识别。'; return; }
    if (cur.kind === 'api') {
      el.textContent = `用自定义 API（${cur.model}）直接写；自动带入创作总控规则，密钥只在本机使用。`;
    } else {
      el.textContent = `用本机已登录的 ${cur.label} 直接写（会消耗额度）；自动带入创作总控规则与当前任务模式。`;
    }
  }

  function updateAssistantState() {
    const kind = state.assistant.kind;
    const rwPending = rewritePending();
    const ok = rwPending || userCanUse(kind);
    const busy = state.assistant.busy;
    const hasProvider = aiProviders().length > 0;
    $('#applyBtn').disabled = !ok || busy;
    $('#runAiBtn').disabled = !ok || busy || !hasProvider;
    $('#aiEngineSelect').disabled = busy || !hasProvider;
    $('#copyPackBtn').disabled = !ok || busy;
    const runText = $('#runAiText');
    if (runText) runText.textContent = busy ? 'AI 正在写…' : '让 AI 直接写';
    $('#localAI').hidden = false;
    // 任务按钮跟随当前文档类型：章节专属任务在档案上直接禁用，避免点了才发现不适用。
    if (state.doc) {
      $$('#assistant [data-kind]').forEach((b) => { b.disabled = !userCanUse(b.dataset.kind); });
    }
    updateLocalAiHint();
  }

  const NOTE_PLACEHOLDER_DEFAULT = '点一下展开写：比如节奏再快一点…（可不填）';
  const NOTE_PLACEHOLDER_SECTION = '说说想怎么改，例如：世界观写得更残酷一点，其它不要动';

  function setAsstKind(kind) {
    if (!ASSISTANT_COPY[kind]) return;
    if (state.doc && !userCanUse(kind)) {
      toast('这个任务要用在正文章节上，请先在左边打开一章正文', { type: 'error' });
      return;
    }
    state.assistant.kind = kind;
    if (state.doc && state.doc.is_chapter && kind !== 'section') state.assistant.lastChapterKind = kind;
    state.rewrite = null;
    $$('#assistant .seg button').forEach(b => b.classList.toggle('on', b.dataset.kind === kind));
    $$('#assistant .quick-btn').forEach(b => b.classList.toggle('on', b.dataset.kind === kind));
    const more = $('#asstMoreTasks');
    const isQuick = QUICK_KINDS.has(kind);
    if (more) more.open = isQuick;
    const moreLabel = $('#asstMoreLabel');
    if (moreLabel) moreLabel.textContent = isQuick ? (KIND_LABELS[kind] || '') : '';
    refreshApplyBtnLabel();
    updateRewriteNotice();
    updateAssistantState();
    const noteEl = $('#extraNote');
    if (noteEl) noteEl.placeholder = kind === 'section' ? NOTE_PLACEHOLDER_SECTION : NOTE_PLACEHOLDER_DEFAULT;
    refreshSectionHint();
    resetPackGuide();
  }

  /** 切文档时让任务类型跟着文档类型走：档案上自动落到「微调」，回章节恢复上次的章节任务。 */
  function syncAssistantKindForDoc(prevWasChapter = null) {
    if (!state.doc) return;
    const cur = state.assistant.kind;
    if (state.doc.is_chapter) {
      if (cur === 'section' && prevWasChapter !== true) {
        setAsstKind(state.assistant.lastChapterKind || 'outline');
      } else if (!userCanUse(cur)) {
        setAsstKind(state.assistant.lastChapterKind || 'outline');
      }
    } else if (!userCanUse(cur)) {
      setAsstKind('section');
    }
  }

  function applyAssistantOpen() {
    const asst = $('#assistant');
    if (!asst) return;
    asst.classList.toggle('closed', !state.assistant.open);
    $('#assistantBtn').classList.toggle('on', state.assistant.open);
    updateDocOutline(false);
  }

  /** 左侧目录栏 展开 / 收起（桌面端隐藏，移动端仍用抽屉） */
  function applySidebarOpen() {
    const sb = $('#sidebar');
    if (!sb) return;
    sb.classList.toggle('collapsed', !state.sidebarOpen);
    const btn = $('#menuBtn');
    if (btn) {
      const desktop = window.innerWidth > 860;
      btn.classList.toggle('on', desktop && state.sidebarOpen);
      btn.title = state.sidebarOpen ? '收起左侧目录栏' : '展开左侧目录栏';
    }
    updateDocOutline(false);
  }

  function setSidebarOpen(open) {
    state.sidebarOpen = !!open;
    try { localStorage.setItem('mn-sidebar-open', state.sidebarOpen ? '1' : '0'); } catch (e) {}
    applySidebarOpen();
  }
  function setAssistantOpen(open) {
    state.assistant.open = !!open;
    try { localStorage.setItem('mn-assistant-open', state.assistant.open ? '1' : '0'); } catch (e) { /* 忽略 */ }
    applyAssistantOpen();
  }
  function openAssistant() { setAssistantOpen(true); }
  function closeAssistant() { setAssistantOpen(false); }
  function toggleAssistant() { setAssistantOpen(!state.assistant.open); }


  // ------------------------------------------------------------------
  // AI 设置：本机 CLI / 自定义 API
  // ------------------------------------------------------------------
  const CLI_META = {
    codex: { command: 'codex' },
    claude: { command: 'claude' },
    gemini: { command: 'gemini' },
    opencode: { command: 'opencode' },
  };

  function syncEngineAfterConfigChange() {
    const providers = aiProviders();
    const ids = providers.map(p => p.id);
    if (!state.aiEngine || !ids.includes(state.aiEngine)) {
      const next = (state.ai && state.ai.selected && ids.includes(state.ai.selected) ? state.ai.selected : null)
        || (state.ai && state.ai.default && ids.includes(state.ai.default) ? state.ai.default : null)
        || ids[0] || null;
      rememberAiEngine(next);
    }
    initAiEngineSelect();
  }

  async function showAiConfig(initialTab) {
    let status;
    try {
      status = await api('/api/ai/config');
    } catch (e) {
      status = state.ai;
      toast(e.message || '没能读取 AI 配置', { type: 'error' });
    }
    state.ai = status || { engines: [], default: null, selected: null, api: {} };
    initAiEngineSelect();
    const firstApi = state.ai.api || {};
    const hasCli = (state.ai.engines || []).some(e => e.available);
    let tab = initialTab === 'api' ? 'api' : 'local';
    if (initialTab !== 'api' && !hasCli && firstApi.configured) tab = 'api';
    let draft = {
      base_url: firstApi.base_url || '',
      model: firstApi.model || '',
      api_key: '',
      show_key: false,
    };
    let feedback = { kind: '', text: '' };
    let busy = '';
    let clearArmed = false;
    let alive = true;

    function tabButton(id, title, sub) {
      return `<button type="button" class="config-tab ${tab === id ? 'on' : ''}" role="tab" aria-selected="${tab === id}" data-ai-tab="${id}"><b>${title}</b><span>${sub}</span></button>`;
    }

    function errorFeedbackHtml() {
      return `<div class="config-feedback error" id="apiFeedback" role="status">
          <p class="config-feedback-text">${esc(feedback.text)}</p>
          <div class="config-feedback-actions">
            <button type="button" class="link-btn" data-copy-error>复制错误</button>
            <button type="button" class="link-btn" data-report-error>反馈这个问题</button>
          </div>
        </div>`;
    }

    function cliBody() {
      const engines = state.ai.engines || [];
      const activeCli = aiProviders().some(p => p.id === state.aiEngine && p.kind === 'cli') ? state.aiEngine : null;
      const selected = activeCli || state.ai.selected || ((state.ai.default && state.ai.default !== 'api') ? state.ai.default : null);
      const rows = engines.map(e => {
        const meta = CLI_META[e.id] || { command: e.id };
        const isDefault = selected === e.id || (!selected && state.ai.default === e.id);
        const path = e.available ? (e.path || meta.command) : `未检测到 ${meta.command} 命令`;
        return `<div class="cli-row ${e.available ? 'is-ready' : ''}">
          <span class="status-dot ${e.available ? 'ok' : ''}" aria-hidden="true"></span>
          <div class="cli-main">
            <div class="cli-title-line"><b>${esc(e.label || e.id)}</b>${isDefault ? '<span class="seal-tag">当前默认</span>' : ''}</div>
            <code class="cli-path" title="${esc(path)}">${esc(path)}</code>
          </div>
          <div class="cli-side">
            <span class="cli-state">${e.available ? '可以使用' : '未安装'}</span>
            ${e.available ? `<button type="button" class="btn btn-ghost btn-sm" data-default-cli="${esc(e.id)}" ${isDefault || busy === 'cli' ? 'disabled' : ''}>${isDefault ? '已设为默认' : '设为默认'}</button>` : ''}
          </div>
        </div>`;
      }).join('');
      return `<div class="config-pane-head">
          <div><h3>本机命令行</h3><p class="config-pane-desc">自动识别这台电脑上已经装好并登录的 AI。写作时只用只读参数，不会自动改动你的稿子。</p></div>
          <button type="button" class="btn btn-ghost btn-sm" id="refreshCliBtn" ${busy === 'cli' ? 'disabled' : ''}>${busy === 'cli' ? '<span class="spin"></span>识别中…' : '重新识别'}</button>
        </div>
        <div class="cli-list">${rows || '<p class="run-empty">没有发现支持的命令行工具。</p>'}</div>
        ${feedback.text ? (feedback.kind === 'error' ? errorFeedbackHtml() : `<p class="config-feedback ${esc(feedback.kind)}" role="status">${esc(feedback.text)}</p>`) : ''}
        <div class="config-note"><b>怎么用？</b> 本机有可用 CLI 时，回到写作助手选择它，点「让 AI 直接写」。没装 CLI 也没关系，切到「自定义 API」即可。</div>`;
    }

    function apiBody() {
      const api = state.ai.api || {};
      return `<div class="config-pane-head">
          <div><h3>自定义 API</h3><p class="config-pane-desc">接入兼容 OpenAI Chat Completions 的服务。地址填到版本号为止，写作台会自动补 <code>/chat/completions</code>。</p></div>
          ${api.configured ? '<span class="config-saved-tag">已保存</span>' : ''}
        </div>
        <form class="api-config-form" id="apiConfigForm" novalidate>
          <div class="form-field">
            <label for="apiPreset">快速选择平台 <span class="opt">选完只需要粘 Key</span></label>
            <select id="apiPreset" class="export-select">
              <option value="">— 选一个平台，自动填好地址和默认模型 —</option>
              ${(state.ai.api_presets || []).map(p => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}
            </select>
            <p class="field-help" id="apiPresetHint">模型名以各平台官网为准，选完仍可在下面手动修改；也可以直接手填任意 OpenAI 兼容地址。</p>
          </div>
          <div class="form-field">
            <label for="apiBaseUrl">API 地址</label>
            <input id="apiBaseUrl" name="base_url" type="url" autocomplete="off" spellcheck="false" placeholder="https://api.openai.com/v1" value="${esc(draft.base_url)}">
            <p class="field-help">例如 https://api.openai.com/v1 或 http://127.0.0.1:11434/v1</p>
          </div>
          <div class="form-field">
            <label for="apiKey">API Key <span class="opt">本地服务可不填</span></label>
            <div class="key-input-wrap">
              <input id="apiKey" name="api_key" type="${draft.show_key ? 'text' : 'password'}" autocomplete="new-password" spellcheck="false" placeholder="${api.has_key ? '已保存，留空不修改' : 'sk-...'}" value="${esc(draft.api_key)}">
              <button type="button" class="key-toggle" id="apiKeyToggle" aria-label="${draft.show_key ? '隐藏 API Key' : '显示 API Key'}">${draft.show_key ? '隐藏' : '显示'}</button>
            </div>
            <p class="field-help">${api.has_key ? '本机已保存一个 Key，页面不会再次显示完整内容；留空会继续使用它。' : '密钥只保存在本机，不会从页面回传。'}</p>
          </div>
          <div class="form-field">
            <label for="apiModel">模型名称</label>
            <input id="apiModel" name="model" type="text" autocomplete="off" spellcheck="false" placeholder="例如：gpt-4.1-mini / deepseek-chat" value="${esc(draft.model)}">
          </div>
          <div class="api-config-actions">
            <button type="button" class="btn btn-ghost" id="apiTestBtn" ${busy === 'test' || busy === 'save' ? 'disabled' : ''}>${busy === 'test' ? '<span class="spin"></span>正在测试…' : '测试连接'}</button>
            <button type="submit" class="btn btn-primary" id="apiSaveBtn" ${busy === 'test' || busy === 'save' ? 'disabled' : ''}>${busy === 'save' ? '<span class="spin"></span>正在保存…' : '保存并使用'}</button>
          </div>
          ${feedback.kind === 'error' && feedback.text
            ? errorFeedbackHtml()
            : `<p class="config-feedback ${esc(feedback.kind)}" id="apiFeedback" role="status">${esc(feedback.text || '测试连接会发送一次很短的请求，可能消耗少量额度。')}</p>`}
          ${api.configured ? `<div class="api-danger-row"><button type="button" class="link-btn danger-link" id="apiClearBtn">${clearArmed ? '确认清除本机保存的 API 配置' : '清除已保存的 API 配置'}</button>${clearArmed ? '<span class="danger-note">会删除地址、模型和 Key</span>' : ''}</div>` : ''}
        </form>`;
    }

    function modalHtml() {
      const availableCount = (state.ai.engines || []).filter(e => e.available).length;
      const api = state.ai.api || {};
      return `<div class="ai-config-head">
          <div>
            <p class="modal-kicker">AI 接入 · 只在本机保存</p>
            <h2>把 AI 接到这张书桌上</h2>
            <p class="modal-lede">选一台已经登录的本机命令行，或者接入你自己的 API。无论哪种，写出来的内容都会先回到回复框，再由你决定要不要用。</p>
          </div>
          <button type="button" class="icon-btn icon-btn-sm" data-close title="关闭" aria-label="关闭"><svg class="icon"><use href="#i-close"/></svg></button>
        </div>
        <div class="ai-config-layout">
          <nav class="ai-config-nav" role="tablist" aria-label="AI 来源">
            ${tabButton('local', '本机命令行', `${availableCount} 个可用`)}
            ${tabButton('api', '自定义 API', api.configured ? '已配置' : '未配置')}
          </nav>
          <section class="ai-config-panel" role="tabpanel">${tab === 'local' ? cliBody() : apiBody()}</section>
        </div>
        <div class="ai-config-foot">
          <span><svg class="icon"><use href="#i-check"/></svg>配置只保存在这台电脑上，密钥不会回显</span>
          <button type="button" class="btn btn-ghost btn-sm" data-close>完成</button>
        </div>`;
    }

    function rerender(focusSelector) {
      if (!alive || !modal.open) return;
      modalCard.innerHTML = modalHtml();
      bind();
      if (focusSelector) {
        const el = modalCard.querySelector(focusSelector);
        if (el) setTimeout(() => { if (el.isConnected) { try { el.focus(); } catch (e) {} } }, 20);
      } else if (feedback.kind === 'error') {
        const fbEl = modalCard.querySelector('#apiFeedback');
        if (fbEl) setTimeout(() => { if (fbEl.isConnected) { try { fbEl.scrollIntoView({ block: 'nearest' }); } catch (e) {} } }, 20);
      }
    }

    function readDraft() {
      const base = modalCard.querySelector('#apiBaseUrl');
      const key = modalCard.querySelector('#apiKey');
      const model = modalCard.querySelector('#apiModel');
      if (base) draft.base_url = base.value;
      if (key) draft.api_key = key.value;
      if (model) draft.model = model.value;
    }

    function scanCli() {
      if (busy) return;
      busy = 'cli';
      feedback = { kind: '', text: '' };
      rerender();
      api('/api/ai/config').then((next) => {
        state.ai = next;
        initAiEngineSelect();
        busy = '';
        const n = (next.engines || []).filter(e => e.available).length;
        feedback = { kind: 'ok', text: n ? `重新识别完成：发现 ${n} 个可用的本机命令行。` : '重新识别完成：暂未发现可用的本机命令行。' };
        rerender();
      }).catch((e) => {
        busy = '';
        feedback = { kind: 'error', text: e.message || '识别失败，请再试一次。', action: '重新识别' };
        rerender();
      });
    }

    function setCliDefault(id) {
      if (busy) return;
      const provider = (state.ai.engines || []).find(e => e.id === id);
      busy = 'cli';
      feedback = { kind: '', text: '' };
      rerender();
      api('/api/ai/config', { method: 'PUT', body: { default_engine: id } }).then((next) => {
        state.ai = next;
        rememberAiEngine(id);
        initAiEngineSelect();
        busy = '';
        feedback = { kind: 'ok', text: `已把 ${provider ? provider.label : id} 设为默认。` };
        rerender();
        toast(`已把 ${provider ? provider.label : id} 设为默认`);
      }).catch((e) => {
        busy = '';
        feedback = { kind: 'error', text: e.message || '设置失败，请再试一次。', action: '设为默认' };
        rerender();
      });
    }

    function testApi() {
      if (busy) return;
      readDraft();
      if (!draft.base_url.trim() || !draft.model.trim()) {
        feedback = { kind: 'error', text: '先把 API 地址和模型名称填好，再测试连接。' };
        rerender(!draft.base_url.trim() ? '#apiBaseUrl' : '#apiModel');
        return;
      }
      busy = 'test';
      feedback = { kind: '', text: '正在发送一次很短的测试请求…' };
      rerender();
      api('/api/ai/test', {
        method: 'POST',
        body: { base_url: draft.base_url.trim(), model: draft.model.trim(), api_key: draft.api_key },
      }).then((res) => {
        busy = '';
        feedback = { kind: 'ok', text: `${res.message || '连接成功'}${res.latency_ms != null ? ` · ${res.latency_ms} ms` : ''}` };
        rerender();
      }).catch((e) => {
        busy = '';
        feedback = { kind: 'error', text: e.message || '连接测试失败，请检查地址、Key 和模型。', action: '测试连接' };
        rerender();
      });
    }

    function saveApi() {
      if (busy) return;
      readDraft();
      if (!draft.base_url.trim() || !draft.model.trim()) {
        feedback = { kind: 'error', text: 'API 地址和模型名称都需要填写。' };
        rerender(!draft.base_url.trim() ? '#apiBaseUrl' : '#apiModel');
        return;
      }
      busy = 'save';
      feedback = { kind: '', text: '正在保存到本机…' };
      rerender();
      api('/api/ai/config', {
        method: 'PUT',
        body: {
          base_url: draft.base_url.trim(),
          model: draft.model.trim(),
          api_key: draft.api_key,
          default_engine: 'api',
        },
      }).then((next) => {
        state.ai = next;
        rememberAiEngine('api');
        initAiEngineSelect();
        busy = '';
        if (alive) {
          closeModal();
          toast('自定义 API 已保存，并设为当前 AI');
        }
      }).catch((e) => {
        busy = '';
        feedback = { kind: 'error', text: e.message || '保存失败，请检查配置。', action: '保存并使用' };
        rerender();
      });
    }

    function clearApi() {
      if (busy) return;
      if (!clearArmed) {
        clearArmed = true;
        rerender();
        return;
      }
      busy = 'save';
      api('/api/ai/config', { method: 'DELETE' }).then((next) => {
        state.ai = next;
        draft = { base_url: '', model: '', api_key: '', show_key: false };
        clearArmed = false;
        busy = '';
        syncEngineAfterConfigChange();
        feedback = { kind: 'ok', text: '已清除本机保存的自定义 API 配置。' };
        rerender();
        toast('已清除保存的自定义 API');
      }).catch((e) => {
        busy = '';
        clearArmed = false;
        feedback = { kind: 'error', text: e.message || '清除失败，请再试一次。', action: '清除已保存的 API 配置' };
        rerender();
      });
    }

    function bind() {
      modalCard.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', () => modal.close()));
      modalCard.querySelectorAll('[data-ai-tab]').forEach(btn => btn.addEventListener('click', () => {
        if (busy) return;
        readDraft();
        tab = btn.dataset.aiTab === 'api' ? 'api' : 'local';
        feedback = { kind: '', text: '' };
        clearArmed = false;
        rerender(tab === 'api' ? '#apiBaseUrl' : null);
      }));
      const refresh = modalCard.querySelector('#refreshCliBtn');
      if (refresh) refresh.addEventListener('click', scanCli);
      modalCard.querySelectorAll('[data-default-cli]').forEach(btn => btn.addEventListener('click', () => setCliDefault(btn.dataset.defaultCli)));
      const baseEl = modalCard.querySelector('#apiBaseUrl');
      const keyEl = modalCard.querySelector('#apiKey');
      const modelEl = modalCard.querySelector('#apiModel');
      if (baseEl) baseEl.addEventListener('input', () => { draft.base_url = baseEl.value; });
      if (keyEl) keyEl.addEventListener('input', () => { draft.api_key = keyEl.value; });
      if (modelEl) modelEl.addEventListener('input', () => { draft.model = modelEl.value; });
      modalCard.querySelectorAll('[data-copy-error]').forEach(btn => btn.addEventListener('click', async () => {
        const ok = await copyText(feedback.text || '');
        toast(ok ? '已复制错误信息' : '复制失败，请手动选中错误文字复制', ok ? {} : { type: 'error' });
      }));
      modalCard.querySelectorAll('[data-report-error]').forEach(btn => btn.addEventListener('click', () => {
        const where = tab === 'api' ? '自定义 API' : '本机命令行';
        const action = feedback.action ? ` · ${feedback.action}` : '';
        showFeedback(`AI 设置 → ${where}${action}时报错：\n${feedback.text}`);
      }));
      const presetEl = modalCard.querySelector('#apiPreset');
      if (presetEl) presetEl.addEventListener('change', () => {
        const preset = (state.ai.api_presets || []).find(p => p.id === presetEl.value);
        if (!preset) return;
        draft.base_url = preset.base_url || '';
        draft.model = preset.model || '';
        if (baseEl) baseEl.value = draft.base_url;
        if (modelEl) modelEl.value = draft.model;
        const hint = modalCard.querySelector('#apiPresetHint');
        if (hint) {
          hint.innerHTML = `${esc(preset.note || '')} <a href="${esc(preset.doc_url || '#')}" target="_blank" rel="noopener">官方文档</a>`;
        }
        feedback = { kind: '', text: `已填入「${preset.name}」的地址和默认模型，请粘贴你的 API Key 后点「测试连接」。` };
        const fb = modalCard.querySelector('#apiFeedback');
        if (fb) { fb.className = 'config-feedback'; fb.textContent = feedback.text; }
      });
      const toggle = modalCard.querySelector('#apiKeyToggle');
      if (toggle) toggle.addEventListener('click', () => {
        readDraft();
        draft.show_key = !draft.show_key;
        rerender('#apiKey');
      });
      const testBtn = modalCard.querySelector('#apiTestBtn');
      if (testBtn) testBtn.addEventListener('click', testApi);
      const form = modalCard.querySelector('#apiConfigForm');
      if (form) form.addEventListener('submit', (ev) => { ev.preventDefault(); saveApi(); });
      const clearBtn = modalCard.querySelector('#apiClearBtn');
      if (clearBtn) clearBtn.addEventListener('click', clearApi);
    }

    openModal(modalHtml(), () => bind(), {
      className: 'modal-card-ai',
      ariaLabel: 'AI 配置',
      focusFirst: tab === 'api',
      onClose: () => { alive = false; },
    });
  }

  function openPackModal(data, note) {
    openModal(`<h2>写作包</h2>
      <p class="modal-lede">${esc(note || '下面这些内容会一起发给 AI，让它知道你这本书的全部设定：')}</p>
      <pre class="pack-pre">${esc(data.pack)}</pre>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost" data-close>关闭</button>
        <button type="button" class="btn btn-primary" id="packCopyBtn">复制全文</button>
      </div>`, (root) => {
      root.querySelector('#packCopyBtn').addEventListener('click', async () => {
        const ok = await copyText(data.pack);
        if (ok) { toast('已复制，去 AI 里粘贴吧'); closeModal(); }
        else toast('没能自动复制，请手动全选复制', { type: 'error' });
      });
    });
  }

  const PACK_HINT_DEFAULT = '去你常用的 AI 粘贴发送，再把回复贴到第 2 步';

  function resetPackGuide() {
    const hint = $('#copyPackHint');
    if (hint) { hint.textContent = PACK_HINT_DEFAULT; hint.classList.remove('is-active'); }
    const step = $('#stepReply');
    if (step) step.classList.remove('is-next');
  }

  function focusReplyBox() {
    openAssistant();
    const step = $('#stepReply');
    if (step) {
      try { step.scrollIntoView({ block: 'center', behavior: 'smooth' }); } catch (e) {}
    }
    const ta = $('#aiReply');
    if (ta) setTimeout(() => { if (ta.isConnected) { try { ta.focus(); } catch (e) {} } }, 140);
  }

  function markPackCopied() {
    const hint = $('#copyPackHint');
    if (hint) {
      hint.textContent = '已复制 → 去 AI 粘贴发送 → 回来把回复贴到下面第 2 步';
      hint.classList.add('is-active');
    }
    const step = $('#stepReply');
    if (step) step.classList.add('is-next');
  }

  async function onCopyPack() {
    const btn = $('#copyPackBtn');
    const original = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<span class="spin"></span>正在整理写作包…';
    try {
      let doceditPayload = null;
      if (!rewritePending() && state.assistant.kind === 'section') {
        const mode = await resolveSectionRunMode();
        if (mode === 'docedit') doceditPayload = { kind: 'docedit', path: state.doc.path, extra: $('#extraNote').value };
        else if (mode !== 'section') return;
      }
      const rwPayload = currentRewritePayload($('#extraNote').value, null);
      let data;
      if (doceditPayload) {
        data = await api(`/api/books/${encodeURIComponent(state.book.name)}/pack`, { method: 'POST', body: doceditPayload });
        state.lastPack = data;
        $('#packMeta').textContent = `包里装了：${data.sources.map(s => s.label).join('、')}（约 ${fmt(data.chars)} 字）`;
      } else if (rwPayload) {
        data = await api(`/api/books/${encodeURIComponent(state.book.name)}/pack`, { method: 'POST', body: rwPayload });
        state.lastPack = data;
        $('#packMeta').textContent = `包里装了：${data.sources.map(s => s.label).join('、')}（约 ${fmt(data.chars)} 字）`;
      } else {
        data = await buildPack(state.assistant.kind);
      }
      const ok = await copyText(data.pack);
      if (ok) {
        markPackCopied();
        toast(
          doceditPayload || rwPayload ? '改写写作包已复制！去 AI 里粘贴，再把结果贴回第 2 步' : '写作包已复制！去 AI 粘贴发送，再把回复贴到下面第 2 步',
          { action: { label: '去粘贴回复', onClick: focusReplyBox }, duration: 10000 },
        );
      } else {
        openPackModal(data, '没能自动复制，请在这里手动选中复制：');
      }
    } catch (e) {
      toast(e.message, { type: 'error' });
    } finally {
      btn.innerHTML = original;
      updateAssistantState();
    }
  }

  async function onPeekPack() {
    try {
      const rwPayload = currentRewritePayload($('#extraNote').value, null);
      if (rwPayload) {
        const data = await api(`/api/books/${encodeURIComponent(state.book.name)}/pack`, { method: 'POST', body: rwPayload });
        state.lastPack = data;
        openPackModal(data);
        return;
      }
      const data = await buildPack(state.assistant.kind);
      openPackModal(data);
    } catch (e) { toast(e.message, { type: 'error' }); }
  }

  // ---------- 选区浮条（朱批小笺）与选区改写 ----------
  const slipState = { el: null, info: null, raf: 0, suppressUntil: 0 };
  let _measureMirror = null;

  function hideSelectionSlip(reset = false) {
    const el = slipState.el;
    if (el && !el.hidden) {
      el.classList.remove('is-in');
      el.hidden = true;
    }
    if (reset) {
      slipState.info = null;
      const ask = $('#slipAsk'); if (ask) ask.hidden = true;
      const more = $('#slipMore'); if (more) more.hidden = true;
      const moreBtn = el ? el.querySelector('[data-slip="more"]') : null;
      if (moreBtn) moreBtn.classList.remove('on');
      const input = $('#slipAskInput'); if (input) input.value = '';
    }
  }

  function readSelectionSnapshot() {
    if (!state.doc) return null;
    if (state.doc.is_chapter) {
      const ed = $('#editor');
      if (!ed || ed.hidden) return null;
      if (document.activeElement !== ed) return null;
      const s = ed.selectionStart || 0, e = ed.selectionEnd || 0;
      if (s === e) return null;
      const raw = ed.value.slice(s, e);
      const text = raw.trim();
      if (!text) return null;
      const lead = raw.indexOf(text);
      return { path: state.doc.path, text, kind: 'chapter', anchor: { start: s + lead, end: s + lead + text.length } };
    }
    const rich = $('#richEditor');
    const sel = window.getSelection();
    if (!rich || rich.hidden || !sel || !sel.rangeCount || sel.isCollapsed) return null;
    const ae = document.activeElement;
    if (!(ae === rich || (ae && rich.contains(ae)))) return null;
    const range = sel.getRangeAt(0);
    if (!rich.contains(range.commonAncestorContainer)) return null;
    const text = String(range.toString() || '').trim();
    if (!text) return null;
    return { path: state.doc.path, text, kind: 'rich', range: range.cloneRange() };
  }

  /** 用隐藏的镜像 div 量 textarea 里某段文字的屏幕矩形（textarea 没有 Range）。 */
  function selectionRectInTextarea(ed, start, end) {
    const cs = getComputedStyle(ed);
    if (!_measureMirror) {
      _measureMirror = document.createElement('div');
      _measureMirror.setAttribute('aria-hidden', 'true');
      document.body.appendChild(_measureMirror);
    }
    const m = _measureMirror;
    m.style.cssText = 'position:fixed;left:-99999px;top:0;visibility:hidden;pointer-events:none;white-space:pre-wrap;overflow-wrap:break-word;box-sizing:border-box;border:0;';
    m.style.width = ed.clientWidth + 'px';
    ['fontFamily', 'fontSize', 'fontStyle', 'fontWeight', 'lineHeight', 'letterSpacing', 'textIndent',
      'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft', 'tabSize', 'wordBreak'
    ].forEach((prop) => { m.style[prop] = cs[prop]; });
    m.textContent = ed.value.slice(0, start);
    const span = document.createElement('span');
    span.textContent = ed.value.slice(start, end) || '\u200b';
    m.appendChild(span);
    const er = ed.getBoundingClientRect();
    const mr = m.getBoundingClientRect();
    const rects = Array.from(span.getClientRects()).filter(r => r.height > 0);
    let out = null;
    if (rects.length) {
      const ox = er.left + ed.clientLeft - mr.left;
      const oy = er.top + ed.clientTop - mr.top;
      const left = Math.min(...rects.map(r => r.left)) + ox;
      const right = Math.max(...rects.map(r => r.right)) + ox;
      const top = Math.min(...rects.map(r => r.top)) + oy;
      const bottom = Math.max(...rects.map(r => r.bottom)) + oy;
      out = { left, right, top, bottom, width: right - left, height: bottom - top };
    }
    m.textContent = '';
    return out;
  }

  function selectionRectInRich(range) {
    const rects = Array.from(range.getClientRects()).filter(r => r.height > 0);
    if (!rects.length) return null;
    const left = Math.min(...rects.map(r => r.left));
    const right = Math.max(...rects.map(r => r.right));
    const top = Math.min(...rects.map(r => r.top));
    const bottom = Math.max(...rects.map(r => r.bottom));
    return { left, right, top, bottom, width: right - left, height: bottom - top };
  }

  function slipAnchorRect(info) {
    if (!info) return null;
    if (info.kind === 'chapter') {
      const ed = $('#editor');
      if (!ed || ed.hidden) return null;
      return selectionRectInTextarea(ed, info.anchor.start, info.anchor.end);
    }
    return selectionRectInRich(info.range);
  }

  function placeSelectionSlip(rect, animate = true) {
    const el = slipState.el;
    if (!el) return;
    if (animate) el.classList.remove('is-in');
    el.hidden = false;
    const w = el.offsetWidth, h = el.offsetHeight;
    const gap = 12;
    let top = rect.top - h - gap;
    let below = false;
    if (top < 8) { top = rect.bottom + gap; below = true; }
    if (top + h > window.innerHeight - 8) top = Math.max(8, window.innerHeight - h - 8);
    let left = rect.left + rect.width / 2 - w / 2;
    left = Math.max(12, Math.min(left, window.innerWidth - w - 12));
    el.style.left = Math.round(left) + 'px';
    el.style.top = Math.round(top) + 'px';
    el.classList.toggle('is-below', below);
    const ax = Math.max(20, Math.min(w - 20, rect.left + rect.width / 2 - left));
    el.style.setProperty('--slip-arrow-x', Math.round(ax) + 'px');
    if (animate) {
      el.classList.remove('is-in');
      requestAnimationFrame(() => { if (!el.hidden) el.classList.add('is-in'); });
    } else {
      el.classList.add('is-in');
    }
  }

  function showSelectionSlip() {
    if (!state.doc) return;
    if (state.assistant.busy) return;
    if (Date.now() < slipState.suppressUntil) return;   // 刚替换完：先让高亮安静一会儿，别立刻盖浮条
    if (document.querySelector('dialog[open]')) return;
    const info = readSelectionSnapshot();
    if (!info) { state.selection = null; hideSelectionSlip(true); return; }
    const prev = slipState.info;
    if (prev && prev.path === info.path && prev.kind === info.kind && prev.text === info.text) {
      state.selection = info;
      return;
    }
    const el = slipState.el;
    if (!el) return;
    slipState.info = info;
    state.selection = info;
    const ask = $('#slipAsk'); if (ask) ask.hidden = true;
    const more = $('#slipMore'); if (more) more.hidden = true;
    const moreBtn = el.querySelector('[data-slip="more"]'); if (moreBtn) moreBtn.classList.remove('on');
    const input = $('#slipAskInput'); if (input) input.value = '';
    const rect = slipAnchorRect(info);
    if (!rect) { hideSelectionSlip(true); return; }
    placeSelectionSlip(rect, true);
  }

  function queueSlipUpdate() {
    cancelAnimationFrame(slipState.raf);
    slipState.raf = requestAnimationFrame(() => {
      if (!slipState.el) return;
      if (slipState.el.contains(document.activeElement)) return;
      showSelectionSlip();
    });
  }

  /** 当前是否有待写回的改写（选区改写 / 档案小节定点改写）。 */
  function rewritePending() {
    const rw = state.rewrite;
    if (!rw) return false;
    if (rw.kind === 'section' || rw.kind === 'row') return true;
    return !!(state.doc && rw.path === state.doc.path);
  }

  function updateRewriteNotice() {
    const el = $('#rewriteNotice');
    if (!el) return;
    const rw = state.rewrite;
    if (!rw || !rewritePending()) { el.hidden = true; refreshApplyBtnLabel(); return; }
    el.hidden = false;
    const tx = $('#rewriteText');
    if (rw.kind === 'section') {
      const sec = rw.section || {};
      if (tx) tx.textContent = `微调：《${sec.label || ''}》› ${sec.title || ''}（${fmt(rw.text.length)} 字）`;
    } else if (rw.kind === 'row') {
      if (tx) tx.textContent = `表格行重写：将替换这一行（${fmt(rw.text.length)} 字）`;
    } else {
      const label = REWRITE_LABELS[rw.action] || '改写';
      if (tx) tx.textContent = `选区改写（${label}）：将替换选中的 ${fmt(rw.text.length)} 字`;
    }
    refreshApplyBtnLabel();
  }

  function refreshApplyBtnLabel() {
    const el = $('#applyBtnText');
    if (!el) return;
    const copy = ASSISTANT_COPY[state.assistant.kind] || {};
    const rw = state.rewrite;
    el.textContent = rewritePending()
      ? (rw && rw.kind === 'row' ? '替换这一行' : '替换选中的这段')
      : (copy.apply || '');
  }

  function clearRewrite() {
    state.rewrite = null;
    updateRewriteNotice();
  }

  function currentRewritePayload(extra, provider) {
    const rw = state.rewrite;
    if (!rw || !rewritePending()) return null;
    const notes = [(rw.extra || '').trim(), (extra || '').trim()].filter(Boolean).join('\n');
    return {
      kind: 'rewrite', path: rw.path, extra: notes,
      selection: rw.text, action: rw.action,
      engine: provider ? provider.id : '',
    };
  }

  /** 选区浮条里发起改写：action 为 expand/compress/rewrite/deai/custom，instruction 为交代 */
  async function startSlipRewrite(action, instruction) {
    const info = slipState.info;
    if (!info || !state.doc || info.path !== state.doc.path) { hideSelectionSlip(true); return; }
    if (state.assistant.busy) { toast('AI 还在写，稍等一下', { type: 'error' }); return; }
    hideSelectionSlip(true);
    const act = action || 'rewrite';
    state.rewrite = {
      path: info.path, text: info.text, action: act, kind: info.kind,
      anchor: info.anchor || null, range: info.range || null,
    };
    updateRewriteNotice();
    const provider = currentAiProvider();
    const payload = {
      kind: 'rewrite', path: info.path,
      extra: (instruction || '').trim() || $('#extraNote').value,
      selection: info.text, action: act, engine: provider ? provider.id : '',
    };
    if (provider) {
      if (state.dirty) await saveNow();
      showAiRunModal(payload, provider);
      return;
    }
    try {
      const data = await api(`/api/books/${encodeURIComponent(state.book.name)}/pack`, { method: 'POST', body: payload });
      const ok = await copyText(data.pack);
      if (ok) {
        markPackCopied();
        toast('改写写作包已复制：去 AI 里粘贴，再把结果贴回第 2 步', { action: { label: '去粘贴回复', onClick: focusReplyBox }, duration: 10000 });
      } else {
        toast('没能自动复制，请检查剪贴板权限', { type: 'error' });
      }
    } catch (e) { toast(e.message, { type: 'error' }); clearRewrite(); }
  }

  function sendSelectionToAssistant() {
    const info = slipState.info;
    if (!info || !state.doc || info.path !== state.doc.path) return;
    state.rewrite = {
      path: info.path, text: info.text, action: 'rewrite', kind: info.kind,
      anchor: info.anchor || null, range: info.range || null,
    };
    updateRewriteNotice();
    hideSelectionSlip(true);
    openAssistant();
    toast('已把选中的这段带到写作助手：交代里写好要求，再点「复制写作包」或「让 AI 直接写」');
    setTimeout(() => {
      const ta = $('#extraNote');
      if (!ta) return;
      try { ta.scrollIntoView({ block: 'center', behavior: 'smooth' }); } catch (e) {}
      if (!liftState) ta.focus();
    }, 80);
  }

  function onSlipClick(e) {
    const btn = e.target.closest('[data-slip]');
    if (!btn) return;
    const act = btn.dataset.slip;
    const el = slipState.el;
    const more = $('#slipMore');
    const ask = $('#slipAsk');
    const info = slipState.info;
    if (act === 'more') {
      const next = !!(more && more.hidden);
      if (more) more.hidden = !next;
      if (ask) ask.hidden = true;
      btn.classList.toggle('on', next);
      const rect = info ? slipAnchorRect(info) : null;
      if (rect) placeSelectionSlip(rect, false);
      return;
    }
    if (act === 'rewrite') {
      const opening = !!(ask && ask.hidden);
      if (ask) ask.hidden = !opening;
      if (more) more.hidden = true;
      const moreBtn = el ? el.querySelector('[data-slip="more"]') : null;
      if (moreBtn) moreBtn.classList.remove('on');
      const input = $('#slipAskInput');
      if (input) {
        input.value = '';
        if (opening) setTimeout(() => { try { input.focus(); } catch (err) {} }, 20);
      }
      const rect = info ? slipAnchorRect(info) : null;
      if (rect) placeSelectionSlip(rect, false);
      return;
    }
    if (act === 'ask-go') {
      const input = $('#slipAskInput');
      const text = (input && input.value || '').trim();
      startSlipRewrite(text ? 'custom' : 'rewrite', text);
      return;
    }
    if (act === 'send') { sendSelectionToAssistant(); return; }
    startSlipRewrite(act);
  }

  // ---------- 微调：指定档案小节定点改写 ----------
  /** 把 markdown 拆成「小节」：记录标题层级、标题文字、正文在 md 里的起止偏移。 */
  function parseMarkdownSections(md) {
    const text = String(md || '').replace(/\r\n?/g, '\n');
    const lines = text.split('\n');
    const offs = [];
    let pos = 0;
    for (const line of lines) { offs.push(pos); pos += line.length + 1; }
    const heads = [];
    lines.forEach((line, i) => {
      const m = line.match(/^(#{2,4})\s+(.+?)\s*$/);
      if (m) heads.push({ i, level: m[1].length, title: m[2].trim() });
    });
    const out = [];
    for (let k = 0; k < heads.length; k++) {
      const h = heads[k];
      let endLine = lines.length;
      for (let j = k + 1; j < heads.length; j++) {
        if (heads[j].level <= h.level) { endLine = heads[j].i; break; }
      }
      const cStart = h.i + 1 < lines.length ? offs[h.i + 1] : text.length;
      const cEnd = endLine < lines.length ? offs[endLine] : text.length;
      const seg = text.slice(cStart, cEnd);
      const trimmed = seg.trim();
      if (!trimmed) continue;
      const lead = seg.length - seg.replace(/^\s+/, '').length;
      const trail = seg.length - seg.replace(/\s+$/, '').length;
      out.push({ level: h.level, title: h.title, start: cStart + lead, end: cEnd - trail, text: trimmed });
    }
    return out;
  }

  function docLabelOf(path) {
    const core = (state.book && state.book.core) || [];
    const c = core.find((x) => x.path === path);
    return c ? c.label : String(path || '').replace(/\.md$/, '');
  }

  async function loadDocBodyForSections(path) {
    if (state.doc && state.doc.path === path) {
      return state.doc.is_chapter ? $('#editor').value : editableToMarkdown($('#richEditor'));
    }
    if (state.sectionCache.has(path)) return state.sectionCache.get(path);
    const data = await api(`/api/books/${encodeURIComponent(state.book.name)}/file?path=${encodeURIComponent(path)}`);
    const body = (data.doc && data.doc.body) || '';
    state.sectionCache.set(path, body);
    return body;
  }

  async function getSectionsForDoc(path) {
    const md = await loadDocBodyForSections(path);
    return parseMarkdownSections(md).map((sec) => Object.assign({ path, label: docLabelOf(path) }, sec));
  }

  /** 从一句话里认小节：看这句话里有没有某份档案的小节标题。 */
  async function resolveSectionHits(instruction) {
    const q = String(instruction || '').replace(/\s+/g, '');
    if (!q || !state.book) return [];
    const hits = [];
    for (const c of state.book.core) {
      let secs = [];
      try { secs = await getSectionsForDoc(c.path); } catch (e) { continue; }
      for (const sec of secs) {
        const t = sec.title.replace(/\s+/g, '');
        if (t.length >= 2 && q.includes(t)) hits.push(sec);
      }
    }
    hits.sort((a, b) => b.title.length - a.title.length);
    return hits;
  }

  const noteState = { timer: 0, seq: 0, hits: [] };

  /** 交代框下面那一行提示：
   *  - 「微调」任务：显示 / 选择要改的小节；
   *  - 其它任务：如果交代里出现了某个小节名，只提示「可改用微调」，不抢当前任务。 */
  async function refreshSectionHint() {
    const note = $('#extraNote');
    const hint = $('#secHint');
    const txt = $('#secHintText');
    const pick = $('#secHintPick');
    if (!note || !hint || !txt || !pick) return;
    if (rewritePending()) { hint.hidden = true; return; }
    if (state.assistant.kind === 'section') {
      noteState.hits = [];
      hint.hidden = false;
      hint.classList.remove('is-multi');
      if (!state.sectionTarget) {
        const text0 = note.value.trim();
        if (text0) {
          const seq = ++noteState.seq;
          let hits0 = [];
          try { hits0 = await resolveSectionHits(text0); } catch (e) { hits0 = []; }
          if (seq !== noteState.seq || state.assistant.kind !== 'section' || rewritePending()) return;
          if (hits0.length === 1) state.sectionTarget = hits0[0];
        }
      }
      const t = state.sectionTarget;
      if (t) { txt.textContent = `将改：《${t.label}》› ${t.title}`; pick.textContent = '换一处…'; }
      else if (state.doc && !state.doc.is_chapter) {
        txt.textContent = `按整份《${docLabelOf(state.doc.path)}》来改，改完先看对比`;
        pick.textContent = '指定范围…';
      } else { txt.textContent = '还没选要改哪里'; pick.textContent = '指定范围…'; }
      return;
    }
    const text = note.value.trim();
    if (!text) { hint.hidden = true; noteState.hits = []; return; }
    const seq = ++noteState.seq;
    let hits = [];
    try { hits = await resolveSectionHits(text); } catch (e) { hits = []; }
    if (seq !== noteState.seq || state.assistant.kind === 'section' || rewritePending()) return;
    noteState.hits = hits;
    if (!hits.length) { hint.hidden = true; return; }
    hint.hidden = false;
    hint.classList.toggle('is-multi', hits.length > 1);
    if (hits.length === 1) txt.textContent = `识别到：《${hits[0].label}》› ${hits[0].title}`;
    else txt.textContent = `匹配到 ${hits.length} 节`;
    pick.textContent = '改用「微调」';
  }

  /** 「微调」要开跑前决定怎么改（不弹窗问用户）：
   *  - 交代里点到小节名 / 之前选过某一节 → 只改这一节；
   *  - 都没指定、当前就开着一份档案文档 → 按整份档案改（AI 输出后先给逐段对比再采纳）；
   *  - 当前在章节上又没选节 → 提示先打开档案或点「指定范围…」。 */
  async function resolveSectionRunMode() {
    if (!state.sectionTarget) {
      const note = $('#extraNote');
      const text = note ? note.value.trim() : '';
      if (text) {
        let hits = [];
        try { hits = await resolveSectionHits(text); } catch (e) { hits = []; }
        if (hits.length === 1) state.sectionTarget = hits[0];
      }
    }
    if (state.sectionTarget) {
      const ok = await prepareSectionRewrite(state.sectionTarget);
      return ok ? 'section' : 'none';
    }
    if (state.doc && !state.doc.is_chapter) return 'docedit';
    toast('「微调」用在总纲 / 人物 / 伏笔这些档案上：先打开要改的档案；或点下面「指定范围…」挑一部分', { type: 'error' });
    return 'none';
  }

  function openSectionPicker(prefill = {}) {
    if (!state.book) return;
    const docs = state.book.core.map((c) => ({ path: c.path, label: c.label }));
    if (!docs.length) { toast('这本书还没有书稿档案', { type: 'error' }); return; }
    const preferPath = (prefill.hits && prefill.hits[0] && prefill.hits[0].path)
      || (state.doc && !state.doc.is_chapter ? state.doc.path : '')
      || docs[0].path;
    const presetText = prefill.text || ($('#extraNote') && $('#extraNote').value.trim()) || '';
    openModal(`<h2>改哪一部分？</h2>
      <p class="modal-lede">选一部分来改：只把这一部分交给 AI，也只写回这一部分，其它内容程序保证不动。</p>
      <div class="form-field"><label for="secDocSel">哪份档案</label>
        <select id="secDocSel">${docs.map((d) => `<option value="${esc(d.path)}"${d.path === preferPath ? ' selected' : ''}>${esc(d.label)}</option>`).join('')}</select></div>
      <div class="form-field"><label for="secSectionSel">哪一部分</label>
        <select id="secSectionSel"></select></div>
      <div class="form-field"><label for="secAskInput">要怎么改</label>
        <textarea id="secAskInput" rows="3" maxlength="500" placeholder="比如：写得更残酷一点，再补一条不能违背的规则">${esc(presetText)}</textarea></div>
      <p class="hint" id="secMeta"></p>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost" data-close>先不用</button>
        <button type="button" class="btn btn-primary" id="secGoBtn">开始改</button>
      </div>`, (root) => {
      const docSel = root.querySelector('#secDocSel');
      const secSel = root.querySelector('#secSectionSel');
      const meta = root.querySelector('#secMeta');
      let sections = [];
      const paintMeta = () => {
        const s = sections[Number(secSel.value)];
        meta.textContent = s ? `这一部分约 ${fmt(countWordsClient(s.text))} 字；只会改这一部分` : '';
      };
      const load = async () => {
        secSel.innerHTML = '<option value="">读取中…</option>';
        meta.textContent = '';
        try { sections = await getSectionsForDoc(docSel.value); } catch (e) { sections = []; }
        if (!sections.length) { secSel.innerHTML = '<option value="">（这份档案里没有可改的小节）</option>'; return; }
        secSel.innerHTML = sections.map((s, i) => `<option value="${i}">${'　'.repeat(Math.max(0, s.level - 2))}${esc(s.title)}（${fmt(countWordsClient(s.text))} 字）</option>`).join('');
        const hint = (prefill.hits || []).find((h) => h.path === docSel.value);
        if (hint) { const idx = sections.findIndex((s) => s.title === hint.title); if (idx >= 0) secSel.value = String(idx); }
        paintMeta();
      };
      docSel.addEventListener('change', load);
      secSel.addEventListener('change', paintMeta);
      root.querySelector('#secGoBtn').addEventListener('click', () => {
        const s = sections[Number(secSel.value)];
        if (!s) { toast('先选一部分', { type: 'error' }); return; }
        const ask = root.querySelector('#secAskInput').value.trim();
        if (!ask) { toast('先写一句要怎么改', { type: 'error' }); root.querySelector('#secAskInput').focus(); return; }
        closeModal();
        startSectionRewrite(s, ask);
      });
      load();
    });
  }

  /** 准备「定点改写」的上下文：校验这一节还在、算准它在文档里的起止位置。 */
  async function prepareSectionRewrite(hit) {
    if (!state.book || !hit) return null;
    if (state.doc && state.dirty) { const ok = await saveNow(); if (!ok) return null; }
    let fresh = null;
    try {
      const secs = await getSectionsForDoc(hit.path);
      fresh = secs.find((x) => x.title === hit.title && x.level === hit.level) || null;
    } catch (e) { fresh = null; }
    if (!fresh || !fresh.text) { toast('这一部分现在是空的，先手写一点内容再让 AI 改', { type: 'error' }); return null; }
    const label = fresh.label || docLabelOf(hit.path);
    state.sectionTarget = { path: fresh.path, label, title: fresh.title, level: fresh.level };
    state.rewrite = {
      path: hit.path, text: fresh.text, action: 'custom', kind: 'section',
      anchor: { start: fresh.start, end: fresh.end },
      section: { title: fresh.title, label },
    };
    updateRewriteNotice();
    const hint = $('#secHint');
    if (hint) hint.hidden = true;
    return fresh;
  }

  /** 选择器里点了「开始改」：准备好后直接开跑（AI 手记 或 复制写作包）。 */
  async function startSectionRewrite(hit, instruction) {
    if (!state.book || !hit) return;
    if (state.assistant.busy) { toast('AI 还在写，稍等一下', { type: 'error' }); return; }
    const fresh = await prepareSectionRewrite(hit);
    if (!fresh) return;
    const provider = currentAiProvider();
    const payload = {
      kind: 'rewrite', path: hit.path, extra: instruction || '',
      selection: fresh.text, action: 'custom', engine: provider ? provider.id : '',
    };
    if (provider) { showAiRunModal(payload, provider); return; }
    try {
      const data = await api(`/api/books/${encodeURIComponent(state.book.name)}/pack`, { method: 'POST', body: payload });
      state.lastPack = data;
      $('#packMeta').textContent = `包里装了：${data.sources.map((s) => s.label).join('、')}（约 ${fmt(data.chars)} 字）`;
      const ok = await copyText(data.pack);
      if (ok) {
        markPackCopied();
        toast('改写写作包已复制：去 AI 里粘贴，再把结果贴回第 2 步', { action: { label: '去粘贴回复', onClick: focusReplyBox }, duration: 10000 });
      } else {
        toast('没能自动复制，请检查剪贴板权限', { type: 'error' });
      }
    } catch (e) { toast(e.message, { type: 'error' }); clearRewrite(); }
  }

  /** 定点改写写回后：滚到那一节并把整节高亮一下。 */
  function revealSectionChange(section) {
    if (!section || !state.doc || state.doc.is_chapter) return;
    const rich = $('#richEditor');
    const wrap = $('#paperWrap');
    if (!rich || !wrap) return;
    let head = null;
    rich.querySelectorAll('h2, h3, h4').forEach((el) => {
      if (!head && el.textContent.trim() === section.title) head = el;
    });
    if (!head) return;
    const level = Number(head.tagName.slice(1));
    let last = head;
    let n = head.nextElementSibling;
    while (n) {
      const m = /^H([1-6])$/.exec(n.tagName);
      if (m && Number(m[1]) <= level) break;
      last = n;
      n = n.nextElementSibling;
    }
    const hr = head.getBoundingClientRect();
    const lr = last.getBoundingClientRect();
    const left = Math.min(hr.left, lr.left);
    const right = Math.max(hr.right, lr.right);
    const rect = { left, right, top: hr.top, bottom: lr.bottom, width: right - left, height: Math.max(lr.bottom - hr.top, 12) };
    const box = paperRelativeBox(rect);
    scrollToRectInWrap(wrap, rect);
    flashChangeBox(box);
  }

  // ---------- 提灯：点击右栏文本框，居中放大 ----------
  let liftState = null;
  const LIFT_META = {
    extraNote: { kicker: '写作交代', sub: '这次想特别交代的（可不填）', enterHint: '复制写作包' },
    aiReply: { kicker: 'AI 回复', sub: '把 AI 的回复粘贴到这里', enterHint: '用上' },
  };

  function prefersReducedMotion() {
    try { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch (e) { return false; }
  }

  function updateLiftCount() {
    const el = $('#liftCount');
    if (!el || !liftState) return;
    el.textContent = `${fmt(countWordsClient(liftState.ta.value))} 字`;
  }

  function liftActionsHtml(id) {
    if (id === 'extraNote') {
      if (aiProviders().length) {
        return `<button type="button" class="btn btn-ghost btn-sm" data-lift="close">收起</button>
          <button type="button" class="btn btn-soft btn-sm" data-lift="copy-pack">复制写作包</button>
          <button type="button" class="btn btn-primary btn-sm" data-lift="run-ai"><svg class="icon"><use href="#i-spark"/></svg>让 AI 直接写</button>`;
      }
      return `<button type="button" class="btn btn-ghost btn-sm" data-lift="close">收起</button>
        <button type="button" class="btn btn-primary btn-sm" data-lift="copy-pack"><svg class="icon"><use href="#i-copy"/></svg>复制写作包</button>`;
    }
    const labelEl = $('#applyBtnText');
    const label = labelEl ? labelEl.textContent : '用上';
    return `<button type="button" class="btn btn-ghost btn-sm" data-lift="close">收起</button>
      <button type="button" class="btn btn-primary btn-sm" data-lift="apply"><svg class="icon"><use href="#i-check"/></svg>${esc(label)}</button>`;
  }

  function liftPrimaryAction() {
    if (!liftState) return null;
    if (liftState.id === 'aiReply') return 'apply';
    return aiProviders().length ? 'run-ai' : 'copy-pack';
  }

  function animateLiftShell(from, to, duration, easing, fadeOut, radiusFrom, radiusTo) {
    const lift = $('#lift');
    if (!lift) return null;
    const g = document.createElement('div');
    g.className = 'lift-ghost';
    g.style.left = from.left + 'px';
    g.style.top = from.top + 'px';
    g.style.width = from.width + 'px';
    g.style.height = from.height + 'px';
    lift.appendChild(g);
    const dx = (to.left + to.width / 2) - (from.left + from.width / 2);
    const dy = (to.top + to.height / 2) - (from.top + from.height / 2);
    const sx = Math.max(0.02, to.width / Math.max(1, from.width));
    const sy = Math.max(0.02, to.height / Math.max(1, from.height));
    const frames = [
      { transform: 'translate(0px, 0px) scale(1, 1)', borderRadius: radiusFrom, opacity: 1 },
      { transform: `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})`, borderRadius: radiusTo, opacity: fadeOut ? 0 : 1 },
    ];
    let anim;
    try { anim = g.animate(frames, { duration, easing }); } catch (e) { g.remove(); return null; }
    return { el: g, anim };
  }

  function openLift(id) {
    if (liftState) return;
    const ta = $('#' + id);
    const lift = $('#lift');
    if (!ta || !lift) return;
    hideSelectionSlip(true);
    const meta = LIFT_META[id] || LIFT_META.extraNote;
    const origin = ta.getBoundingClientRect();
    liftState = { id, ta, parent: ta.parentNode, next: ta.nextSibling, origin, prevHeight: ta.style.height };
    $('#liftKicker').textContent = meta.kicker;
    $('#liftSub').textContent = meta.sub;
    $('#liftEnterHint').textContent = meta.enterHint;
    $('#liftActions').innerHTML = liftActionsHtml(id);
    ta.classList.add('lift-textarea');
    ta.classList.toggle('reply-mode', id === 'aiReply');
    ta.style.height = '';
    $('#liftBody').appendChild(ta);
    updateLiftCount();
    document.documentElement.classList.add('lift-open');
    lift.showModal();

    const card = $('#liftCard');
    const r1 = card.getBoundingClientRect();
    const scrim = $('#liftScrim');
    if (prefersReducedMotion()) {
      try { card.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 120, easing: 'ease-out' }); } catch (e) {}
    } else {
      try { scrim.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 220, easing: 'ease-out', fill: 'both' }); } catch (e) {}
      const shell = animateLiftShell(origin, r1, 400, 'cubic-bezier(.16,1,.3,1)', true, '9px', '18px');
      if (shell) shell.anim.finished.then(() => shell.el.remove()).catch(() => shell.el.remove());
      try {
        card.animate([{ opacity: 0, transform: 'translateY(10px)' }, { opacity: 1, transform: 'none' }],
          { duration: 220, delay: 180, easing: 'cubic-bezier(.16,1,.3,1)', fill: 'both' });
      } catch (e) {}
    }
    setTimeout(() => {
      if (!liftState) return;
      try { ta.focus(); const n = ta.value.length; ta.setSelectionRange(n, n); } catch (e) {}
    }, 60);
  }

  function closeLift() {
    return new Promise((resolve) => {
      const st = liftState;
      const lift = $('#lift');
      if (!st || !lift) { resolve(); return; }
      liftState = null;   // 防重入
      const ta = st.ta;
      const card = $('#liftCard');
      const from = card.getBoundingClientRect();
      ta.classList.remove('lift-textarea', 'reply-mode');
      ta.style.height = st.prevHeight || '';
      if (st.next && st.next.parentNode === st.parent) st.parent.insertBefore(ta, st.next);
      else st.parent.appendChild(ta);
      document.documentElement.classList.remove('lift-open');

      const finish = () => {
        try { lift.close(); } catch (e) {}
        try { ta.focus(); const n = ta.value.length; ta.setSelectionRange(n, n); } catch (e) {}
        ta.classList.remove('is-returned');
        void ta.offsetWidth;
        ta.classList.add('is-returned');
        setTimeout(() => ta.classList.remove('is-returned'), 1300);
        resolve();
      };

      if (prefersReducedMotion()) {
        try {
          card.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 100, easing: 'ease-in' }).finished.then(finish).catch(finish);
        } catch (e) { finish(); }
        return;
      }
      const to = ta.getBoundingClientRect();
      const scrim = $('#liftScrim');
      try {
        card.animate([{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'translateY(8px)' }], { duration: 120, easing: 'ease-out', fill: 'forwards' });
        scrim.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 220, easing: 'ease-in', fill: 'forwards' });
      } catch (e) {}
      const shell = animateLiftShell(from, to, 280, 'cubic-bezier(.2,0,0,1)', false, '18px', '9px');
      if (shell) shell.anim.finished.then(() => { shell.el.remove(); finish(); }).catch(() => { try { shell.el.remove(); } catch (e) {} finish(); });
      else setTimeout(finish, 180);
    });
  }

  function runLiftAction(act) {
    if (!act) return;
    if (act === 'close') { closeLift(); return; }
    closeLift().then(() => {
      if (act === 'copy-pack') onCopyPack();
      else if (act === 'run-ai') onRunLocalAI();
      else if (act === 'apply') onApplyReply();
    });
  }

  function onLiftAction(e) {
    const btn = e.target.closest('[data-lift]');
    if (!btn) return;
    runLiftAction(btn.dataset.lift);
  }

  function bindLiftUI() {
    const lift = $('#lift');
    if (!lift) return;
    lift.addEventListener('click', (e) => {
      if (e.target === lift || e.target === $('#liftScrim')) closeLift();
    });
    lift.addEventListener('cancel', (e) => { e.preventDefault(); closeLift(); });
    lift.addEventListener('keydown', (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        e.preventDefault();
        runLiftAction(liftPrimaryAction());
      }
    });
    const closeBtn = $('#liftClose');
    if (closeBtn) closeBtn.addEventListener('click', () => closeLift());
    const actions = $('#liftActions');
    if (actions) actions.addEventListener('click', onLiftAction);
    ['extraNote', 'aiReply'].forEach((id) => {
      const ta = $('#' + id);
      if (!ta) return;
      ta.addEventListener('click', () => {
        if (liftState) return;
        if ((ta.selectionEnd || 0) !== (ta.selectionStart || 0)) return;   // 正在拖选文字，不展开
        openLift(id);
      });
      ta.addEventListener('input', updateLiftCount);
    });
  }

  // ---------- 对比预览与段落采纳 ----------
  function diffBlockHtml(block, idx, withChoice = true) {
    const toggle = (label) => (withChoice
      ? `<label class="diff-toggle"><input type="checkbox" data-idx="${idx}" checked><span>${label}</span></label>`
      : '');
    if (block.op === 'equal') {
      return `<div class="diff-block is-equal"><div class="diff-text">${esc(block.text)}</div></div>`;
    }
    if (block.op === 'insert') {
      return `<div class="diff-block is-insert" data-idx="${idx}">
        <div class="diff-side diff-new"><span class="diff-tag">新增</span><div class="diff-text">${esc(block.text)}</div></div>
        ${toggle('采用这一段')}
      </div>`;
    }
    const oldHtml = (block.old || []).map(p => `<div class="diff-text">${esc(p)}</div>`).join('') || '<div class="diff-text diff-empty">（原文无此段）</div>';
    const newHtml = (block.new || []).map(p => `<div class="diff-text">${esc(p)}</div>`).join('') || '<div class="diff-text diff-empty">（AI 删去了这一段）</div>';
    return `<div class="diff-block is-change" data-idx="${idx}">
      <div class="diff-side diff-old"><span class="diff-tag">原文</span>${oldHtml}</div>
      <div class="diff-side diff-new"><span class="diff-tag">AI 稿</span>${newHtml}</div>
      ${toggle('采用 AI 修改')}
    </div>`;
  }

  async function showDiffPreview(kind, reply) {
    let prev;
    try {
      prev = await api(`/api/books/${encodeURIComponent(state.book.name)}/preview`, {
        method: 'POST',
        body: { kind, path: state.doc ? state.doc.path : null, text: reply },
      });
    } catch (e) { toast(e.message, { type: 'error' }); return; }
    if (prev.stats.identical) { toast('这一稿和原文没有差异，不用替换'); return; }
    const blocks = prev.blocks || [];
    const kindWord = kind === 'polish' ? '润色' : kind === 'docedit' ? '修改' : '续写';
    const bits = [];
    if (prev.stats.changed) bits.push(`修改 ${prev.stats.changed} 处`);
    if (prev.stats.inserted) bits.push(`新增 ${prev.stats.inserted} 段`);
    if (prev.stats.removed) bits.push(`删去 ${prev.stats.removed} 段`);
    const statText = bits.join('，') || '没有变化';

    function collectChoices() {
      const arr = blocks.map(b => b.op !== 'equal');
      $$('.diff-toggle input', modalCard).forEach(inp => { arr[Number(inp.dataset.idx)] = inp.checked; });
      return arr;
    }
    function compose(choices) {
      if (kind === 'continue') {
        return blocks.filter((b, i) => b.op === 'insert' && choices[i]).map(b => b.text).join('\n\n');
      }
      const parts = [];
      blocks.forEach((b, i) => {
        if (b.op === 'equal') { parts.push(b.text); return; }
        if (b.op === 'change') {
          if (choices[i]) {
            if (b.new && b.new.length) parts.push(b.new.join('\n\n'));
          } else if (b.old && b.old.length) {
            parts.push(b.old.join('\n\n'));
          }
        } else if (b.op === 'insert' && choices[i]) {
          parts.push(b.text);
        }
      });
      return parts.join('\n\n');
    }

    openModal(`<h2>对比 AI 的${kindWord}</h2>
      <p class="modal-lede">${esc(statText)}。默认全部采用；不想用的那一块取消勾选就行，确认后才会写进稿子。</p>
      <div class="diff-list" id="diffList">${blocks.map((b, i) => diffBlockHtml(b, i)).join('')}</div>
      <div class="modal-actions diff-actions">
        <div class="left-actions">
          <button type="button" class="btn btn-ghost btn-sm" id="diffAllBtn">全部采用</button>
          <button type="button" class="btn btn-ghost btn-sm" id="diffNoneBtn">全部保留原文</button>
        </div>
        <button type="button" class="btn btn-ghost" data-close>先不用</button>
        <button type="button" class="btn btn-primary" id="diffConfirm">确认用上</button>
      </div>`, (root) => {
      root.querySelector('#diffAllBtn').addEventListener('click', () => {
        $$('.diff-toggle input', root).forEach(inp => { inp.checked = true; });
      });
      root.querySelector('#diffNoneBtn').addEventListener('click', () => {
        $$('.diff-toggle input', root).forEach(inp => { inp.checked = false; });
      });
      root.querySelector('#diffConfirm').addEventListener('click', async () => {
        const merged = compose(collectChoices());
        if (kind === 'continue' && !merged.trim()) { toast('至少勾选一段再确认', { type: 'error' }); return; }
        if ((kind === 'polish' || kind === 'docedit') && merged.trim() === String(prev.old_body || '').trim()) {
          toast('你保留了全部原文，没有需要应用的变化');
          return;
        }
        closeModal();
        await performApply(merged, { kind });
      });
    }, { className: 'modal-card-diff' });
  }

  /** 局部改写 / 微调 / 候选稿改写写回前，先看原文和 AI 稿的逐段对比。 */
  async function showRewriteDiffPreview(reply, opts = {}) {
    const rw = state.rewrite || {};
    const oldText = String(opts.target != null ? opts.target : (rw.text || ''));
    const newText = String(reply || '').trim();
    if (!newText) { toast('还没有可用的 AI 改写内容', { type: 'error' }); return; }
    if (!oldText.trim()) { toast('找不到要替换的原文，请重新选中再试', { type: 'error' }); return; }
    let data;
    try {
      data = await api(`/api/books/${encodeURIComponent(state.book.name)}/preview`, {
        method: 'POST', body: { old_text: oldText, new_text: newText },
      });
    } catch (e) { toast(e.message, { type: 'error' }); return; }
    const blocks = data.blocks || [];
    if (!blocks.some(b => b.op !== 'equal')) { toast('这一稿和原文没有差异，不用替换'); return; }
    const scope = rw.kind === 'section' ? '这一部分' : rw.kind === 'row' ? '这一行' : '选中的这段';
    openModal(`<h2>对比 AI 的改写</h2>
      <p class="modal-lede">左边是原文，右边是 AI 改写后的文字；确认后才会替换${scope}，原稿会自动留一份备份，替换后也可以点「撤销」。</p>
      <div class="diff-list">${blocks.map((b, i) => diffBlockHtml(b, i, false)).join('')}</div>
      <div class="modal-actions diff-actions">
        <button type="button" class="btn btn-ghost" data-close>先不用</button>
        <button type="button" class="btn btn-primary" id="rewriteDiffConfirm">替换${scope}</button>
      </div>`, (root) => {
      root.querySelector('#rewriteDiffConfirm').addEventListener('click', async () => {
        closeModal();
        await new Promise((r) => setTimeout(r, 0));
        const ok = await performApply(reply, { kind: 'rewrite', target: oldText, anchor: opts.anchor || rw.anchor || null });
        if (ok) setTimeout(() => refocusAfterRewrite(reply), 30);
      });
    }, { className: 'modal-card-diff' });
  }

  /** 向上找最近的文字块（段落 / 列表项 / 标题 / 引用 / 表格单元格）。 */
  function closestTextBlock(node) {
    const rich = $('#richEditor');
    let el = node && (node.nodeType === 1 ? node : node.parentElement);
    while (el && el !== rich) {
      if (/^(P|LI|H1|H2|H3|H4|BLOCKQUOTE|TD|TH|PRE)$/.test(el.tagName)) return el;
      el = el.parentElement;
    }
    return null;
  }

  function inlineMarkdownFragment(text) {
    const frag = document.createDocumentFragment();
    const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
    lines.forEach((line, idx) => {
      if (idx) frag.appendChild(document.createElement('br'));
      const re = /\*\*(.+?)\*\*|`([^`]+)`/g;
      let last = 0, m;
      while ((m = re.exec(line))) {
        if (m.index > last) frag.appendChild(document.createTextNode(line.slice(last, m.index)));
        if (m[1] != null) { const el = document.createElement('strong'); el.textContent = m[1]; frag.appendChild(el); }
        else { const el = document.createElement('code'); el.textContent = m[2]; frag.appendChild(el); }
        last = re.lastIndex;
      }
      if (last < line.length) frag.appendChild(document.createTextNode(line.slice(last)));
    });
    return frag;
  }

  function selectNodesRange(first, last) {
    const sel = window.getSelection();
    if (!sel || !first) return;
    const r = document.createRange();
    r.setStartBefore(first);
    r.setEndAfter(last || first);
    sel.removeAllRanges();
    sel.addRange(r);
  }

  /** 在档案编辑器里就地替换选中的片段。
   *  同一块内选字：原地换文字，保留块结构；
   *  跨块（比如一整条「当前动态」连带子列表）：换掉整个块，直接用 DOM 替换，
   *  不再依赖 execCommand insertHTML（它会把嵌套列表搅坏，序列化时整段丢失）。 */
  function replaceRichSelection(rw, reply) {
    const rich = $('#richEditor');
    const range = rw.range;
    if (!rich || !range) return false;
    const text = String(reply || '').trim();
    const sb = closestTextBlock(range.startContainer);
    const eb = closestTextBlock(range.endContainer);

    // 1) 同一块内
    if (sb && eb && sb === eb) {
      range.deleteContents();
      const frag = inlineMarkdownFragment(text);
      const nodes = Array.from(frag.childNodes);
      if (!nodes.length) return false;
      range.insertNode(frag);
      selectNodesRange(nodes[0], nodes[nodes.length - 1]);
      return true;
    }

    // 2) 跨块：找能整个盖住选区的最小块（li / ul / 段落…）
    let unit = null;
    if (sb && eb) {
      if (sb.contains(eb)) unit = sb;
      else if (eb.contains(sb)) unit = eb;
      else {
        let cur = sb.parentElement;
        while (cur && cur !== rich && !cur.contains(eb)) cur = cur.parentElement;
        if (cur && cur !== rich) unit = cur;
      }
    }

    const holder = document.createElement('div');
    holder.innerHTML = renderMarkdown(text);

    if (unit) {
      if (unit.tagName === 'LI' || unit.tagName === 'TD' || unit.tagName === 'TH') {
        unit.innerHTML = holder.innerHTML || '<br>';
        const sel = window.getSelection();
        if (sel) {
          const r = document.createRange();
          r.selectNodeContents(unit);
          sel.removeAllRanges();
          sel.addRange(r);
        }
        return true;
      }
      const nodes = Array.from(holder.childNodes);
      if (!nodes.length || !unit.parentNode) return false;
      const frag = document.createDocumentFragment();
      nodes.forEach((n) => frag.appendChild(n));
      unit.parentNode.replaceChild(frag, unit);
      selectNodesRange(nodes[0], nodes[nodes.length - 1]);
      return true;
    }

    // 3) 连最小块都找不到：按顶层块替换（选区跨了多个顶层块）
    const topOf = (node) => {
      let el = node && (node.nodeType === 1 ? node : node.parentElement);
      while (el && el.parentElement !== rich) el = el.parentElement;
      return el || null;
    };
    const first = topOf(range.startContainer);
    const last = topOf(range.endContainer);
    const nodes = Array.from(holder.childNodes);
    if (!first || !last || !nodes.length) return false;
    const toRemove = [];
    let cur = first;
    while (cur) { toRemove.push(cur); if (cur === last) break; cur = cur.nextElementSibling; }
    if (!toRemove.length || toRemove[toRemove.length - 1] !== last) return false;
    const frag = document.createDocumentFragment();
    nodes.forEach((n) => frag.appendChild(n));
    rich.insertBefore(frag, last.nextSibling);
    toRemove.forEach((n) => n.remove());
    selectNodesRange(nodes[0], nodes[nodes.length - 1]);
    return true;
  }

  /** 档案（richEditor）就地改写：用保存的 Range 替换，不走后端 apply。 */
  async function applyRichRewrite(reply) {
    const rw = state.rewrite;
    const rich = $('#richEditor');
    if (!rw || !rich || rich.hidden) return false;
    if (!rw.range || !rich.contains(rw.range.commonAncestorContainer) || String(rw.range.toString() || '').trim() !== rw.text) {
      toast('原文已经变过了，请重新选中再改', { type: 'error' });
      return false;
    }
    const prevRaw = state.doc ? state.doc.text : '';
    const beforeMd = composeRaw();
    try { rich.focus({ preventScroll: true }); } catch (e) {}
    if (!replaceRichSelection(rw, reply)) {
      toast('这次没有写进去，请重新选中再试', { type: 'error' });
      return false;
    }
    if (composeRaw() === beforeMd) {
      toast('内容没有变化，再试一次吧', { type: 'error' });
      return false;
    }
    richInput();
    const saved = await saveNow(true);
    if (!saved) return false;
    if (state.doc) state.lastApply = { path: state.doc.path, prev_text: prevRaw, version: state.doc.version };
    $('#aiReply').value = '';
    state.rewrite = null;
    state.lastRun = null;
    updateRewriteNotice();
    updateAssistantState();
    resetPackGuide();
    slipState.suppressUntil = Date.now() + 2600;
    revealRichSelection();
    toast('选中的片段已经替换好啦', { action: { label: '撤销', onClick: () => undoLastApply() }, duration: 10000 });
    return true;
  }

  function scrollToRectInWrap(wrap, rect) {
    if (!wrap || !rect) return;
    const wr = wrap.getBoundingClientRect();
    const top = wrap.scrollTop + rect.top - wr.top - wr.height * 0.35;
    try { wrap.scrollTo({ top: Math.max(0, top), behavior: 'smooth' }); } catch (e) { wrap.scrollTop = Math.max(0, top); }
  }

  /** 把屏幕坐标换算成「相对稿纸」的坐标：与滚动位置无关，滚动后也不会偏。 */
  function paperRelativeBox(rect) {
    if (!rect) return null;
    const paper = $('#paper');
    if (!paper) return null;
    const pr = paper.getBoundingClientRect();
    return { left: rect.left - pr.left, top: rect.top - pr.top, width: rect.width, height: rect.height };
  }

  /** 在稿纸上给改动的文字盖一块会消失的高亮，让作者一眼看见改了哪。 */
  function flashChangeBox(box) {
    if (!box) return;
    const paper = $('#paper');
    if (!paper) return;
    const el = document.createElement('div');
    el.className = 'change-flash';
    el.style.left = Math.round(box.left - 3) + 'px';
    el.style.top = Math.round(box.top - 3) + 'px';
    el.style.width = Math.round(Math.max(box.width + 6, 10)) + 'px';
    el.style.height = Math.round(Math.max(box.height + 6, 10)) + 'px';
    paper.appendChild(el);
    setTimeout(() => { el.classList.add('out'); setTimeout(() => el.remove(), 520); }, 1900);
  }

  function revealRichSelection() {
    const wrap = $('#paperWrap');
    const sel = window.getSelection();
    if (!wrap || !sel || !sel.rangeCount) return;
    const node = sel.anchorNode;
    let rect = null;
    if (node) {
      const el = node.nodeType === 1 ? node : node.parentElement;
      const block = el ? el.closest('p, li, h1, h2, h3, td, th, blockquote') : null;
      if (block) rect = block.getBoundingClientRect();
    }
    if (!rect || !rect.height) {
      try { rect = sel.getRangeAt(0).getBoundingClientRect(); } catch (e) { rect = null; }
    }
    if (!rect) return;
    const box = paperRelativeBox(rect);
    scrollToRectInWrap(wrap, rect);
    flashChangeBox(box);
  }

  /** 应用成功后把视口带到改动处：高亮改动的文字并选中它，2.6 秒后再收起。 */
  function revealAfterApply(kind, reply) {
    if (!state.doc || !state.doc.is_chapter) return;
    const ed = $('#editor');
    const wrap = $('#paperWrap');
    if (!ed || !wrap) return;
    const val = ed.value || '';
    const needle = String(reply || '').trim();
    if (!needle) return;
    const pos = val.indexOf(needle);
    if (pos < 0) {
      if (kind === 'continue') {
        try { wrap.scrollTo({ top: wrap.scrollHeight, behavior: 'smooth' }); } catch (e) { wrap.scrollTop = wrap.scrollHeight; }
      }
      return;
    }
    const len = needle.length;
    slipState.suppressUntil = Date.now() + 2600;
    try { ed.focus({ preventScroll: true }); ed.setSelectionRange(pos, pos + len); } catch (e) {}
    const rect = selectionRectInTextarea(ed, pos, pos + len);
    const box = paperRelativeBox(rect);
    scrollToRectInWrap(wrap, rect);
    flashChangeBox(box);
    setTimeout(() => {
      if (state.doc && state.doc.is_chapter && ed.value === val) {
        try { ed.setSelectionRange(pos + len, pos + len); } catch (e) {}
      }
    }, 2600);
  }

  /** 关闭弹窗后浏览器会把焦点还给弹窗前的元素；这里再把焦点和选区落回刚替换的那段文字上。 */
  function refocusAfterRewrite(reply) {
    if (!state.doc) return;
    if (state.doc.is_chapter) {
      const ed = $('#editor');
      const needle = String(reply || '').trim();
      if (!ed || !needle) return;
      const pos = (ed.value || '').indexOf(needle);
      if (pos < 0) return;
      slipState.suppressUntil = Math.max(slipState.suppressUntil, Date.now() + 2500);
      try { ed.focus({ preventScroll: true }); ed.setSelectionRange(pos, pos + needle.length); } catch (e) {}
      setTimeout(() => {
        if (state.doc && state.doc.is_chapter) {
          try { ed.setSelectionRange(ed.selectionEnd, ed.selectionEnd); } catch (e) {}
        }
      }, 2500);
      return;
    }
    const rich = $('#richEditor');
    if (rich) { try { rich.focus({ preventScroll: true }); } catch (e) {} }
  }

  async function performApply(reply, opts = {}) {
    const kind = opts.kind || state.assistant.kind;
    const target = opts.target || null;
    const rwNow = (kind === 'rewrite' && state.rewrite) ? state.rewrite : null;
    const rwSection = (rwNow && rwNow.kind === 'section') ? (rwNow.section || {}) : null;
    const rwIsRow = !!(rwNow && rwNow.kind === 'row');
    if (kind === 'rewrite' && rwNow && rwNow.kind === 'rich' && state.doc && rwNow.path === state.doc.path) {
      return await applyRichRewrite(reply);
    }
    try {
      const applyPath = (rwNow && rwNow.path) ? rwNow.path : (state.doc ? state.doc.path : null);
      const body = { kind, path: applyPath, text: reply };
      if (target) body.target = target;
      if (opts.anchor) body.anchor = opts.anchor;
      if (state.lastRun && state.lastRun.kind === kind) body.run_id = state.lastRun.id;
      const data = await api(`/api/books/${encodeURIComponent(state.book.name)}/apply`, { method: 'POST', body });
      const res = data.result;
      state.book = data.book;
      state.sectionCache = new Map();
      state.lastApply = { path: res.path, prev_text: res.prev_text, version: res.version, filled: res.filled || [] };

      if (state.doc && res.path === state.doc.path) {
        state.doc = res;
        state.dirty = false;
        showDocContent(state.doc);
        updateDocHeader(); updateWordStatus(); setSaveState('saved');
        revealAfterApply(kind, reply);
        if (rwSection) revealSectionChange(rwSection);
      } else if (state.doc && (res.filled || []).some(f => f.path === state.doc.path)) {
        try {
          const fresh = await api(`/api/books/${encodeURIComponent(state.book.name)}/file?path=${encodeURIComponent(state.doc.path)}`);
          state.doc = fresh.doc;
          state.dirty = false;
          showDocContent(state.doc);
          updateDocHeader(); updateWordStatus(); setSaveState('saved');
        } catch (err) { /* 忽略刷新失败 */ }
      }
      if (rwSection && (!state.doc || res.path !== state.doc.path)) {
        await openDoc(res.path);
        revealSectionChange(rwSection);
      }
      renderNav();
      $('#aiReply').value = '';
      if (kind === 'rewrite') { state.rewrite = null; updateRewriteNotice(); }
      state.lastRun = null;
      updateAssistantState();
      refreshSectionHint();
      resetPackGuide();

      const filledCount = (res.filled || []).length;
      const msg = kind === 'planning' ? (filledCount ? `策划案已写进《总纲与世界观》，并填好 ${filledCount} 处书稿档案表格` : '策划案已写进《总纲与世界观》；没找到人物关系/伏笔/时间线/分卷表格，其他档案没动')
        : kind === 'inspiration' ? '灵感方向已存进《当前进度》'
        : kind === 'outline' ? '细纲已存进《当前进度》'
        : kind === 'review' ? '审稿意见已存进《当前进度》'
        : kind === 'summary' ? '章节摘要已存进《章节摘要》'
        : kind === 'archive' ? '档案变更候选已存进《当前进度》'
        : kind === 'resume' ? '续写恢复包已存进《当前进度》'
        : kind === 'volume' ? '卷纲已存进《卷章规划》'
        : kind === 'continue' ? '已经接到本章末尾啦'
        : kind === 'rewrite' ? (rwIsRow ? '这一行已经重写好啦' : rwSection ? `已改好《${rwSection.label || ''}》的「${rwSection.title || ''}」，其余内容没动` : '选中的片段已经替换好啦')
        : kind === 'docedit' ? '已按你的话改好这份档案，原稿备份好了'
        : '润色稿已替换正文，原稿备份好了';
      toast(msg, res.prev_text ? { action: { label: '撤销', onClick: () => undoLastApply() }, duration: 10000 } : {});
      return true;
    } catch (e) {
      toast(e.message, { type: 'error' });
      return false;
    }
  }

  async function onApplyReply() {
    const reply = $('#aiReply').value.trim();
    if (!reply) { toast('先把 AI 的回复粘贴到上面的框里', { type: 'error' }); $('#aiReply').focus(); return; }
    if (state.rewrite && rewritePending()) {
      const rw = state.rewrite;
      await showRewriteDiffPreview(reply, { target: rw.text, anchor: rw.anchor || null });
      return;
    }
    const kind = state.assistant.kind;
    if (kind === 'section') {
      if (state.doc && !state.doc.is_chapter) { await showDiffPreview('docedit', reply); return; }
      toast('先在交代里写要求，再点「复制写作包」或「让 AI 直接写」', { type: 'error' });
      return;
    }
    if (!userCanUse(kind)) { toast('这个动作要用在正文章节上，请先在左边点开一章正文', { type: 'error' }); return; }
    if (kind === 'polish' || kind === 'continue') { await showDiffPreview(kind, reply); return; }
    const confirmInfo = (ASSISTANT_COPY[kind] && ASSISTANT_COPY[kind].confirm) || null;
    if (confirmInfo) {
      openModal(`<h2>${esc(confirmInfo.title)}</h2>
        <p class="modal-text">${esc(confirmInfo.text)}</p>
        <div class="modal-actions">
          <button type="button" class="btn btn-ghost" data-close>先不用</button>
          <button type="button" class="btn btn-primary" id="modeConfirm">${esc(confirmInfo.ok)}</button>
        </div>`, (root) => {
        root.querySelector('#modeConfirm').addEventListener('click', async () => { closeModal(); await performApply(reply); });
      });
      return;
    }
    await performApply(reply);
  }

  function aiRunCopy(kind, action) {
    if (kind === 'continue') return { running: '正在续写这一章', done: '续写好了，看看这一稿', failed: '这一章没续成' };
    if (kind === 'polish') return { running: '正在润色这一章', done: '润色好了，看看这一稿', failed: '这一章没润成' };
    if (kind === 'review') return { running: '正在审稿这一章', done: '审稿意见写好了', failed: '这一章没审成' };
    if (kind === 'summary') return { running: '正在生成这一章的摘要卡', done: '摘要卡写好了', failed: '这一章没总结成' };
    if (kind === 'archive') return { running: '正在提取档案变更候选', done: '变更候选写好了', failed: '没能提取变更候选' };
    if (kind === 'resume') return { running: '正在整理续写恢复包', done: '续写恢复包写好了', failed: '没能生成续写恢复包' };
    if (kind === 'volume') return { running: '正在策划下一卷卷纲', done: '卷纲写好了，看看这一版', failed: '卷纲没写出来' };
    if (kind === 'planning') return { running: '正在生成策划案和书稿档案', done: '策划案写好了，看看这一版', failed: '策划案没写出来' };
    if (kind === 'inspiration') return { running: '正在想灵感方向', done: '灵感方向写好了', failed: '没能生成灵感方向' };
    if (kind === 'rewrite') {
      const label = REWRITE_LABELS[action] || '改写';
      return { running: `正在${label}选中的片段`, done: '改写好了，看看这一稿', failed: '这段没改成' };
    }
    if (kind === 'docedit') return { running: '正在按你的话改这份档案', done: '改好了，先看看哪里变了', failed: '这份档案没改成' };
    return { running: '正在策划下一章细纲', done: '细纲写好了，看看这一版', failed: '细纲没写出来' };
  }

  function showAiRunModal(payload, provider) {
    const copy = aiRunCopy(payload.kind, payload.action);
    let alive = true;
    let running = false;
    let finished = false;
    let stopped = false;
    let controller = null;
    let currentRunId = null;
    let timer = null;
    let startedAt = 0;
    let thinking = '';
    let output = '';
    let reasoningTokens = 0;
    let finishedRunId = null;
    let lastRunError = '';
    let currentLabel = provider.label || provider.id;
    const $r = (sel) => modalCard.querySelector(sel);

    const modalHtml = `<div class="run-modal-head">
        <div class="run-head-copy">
          <p class="modal-kicker">AI 手记 · <span id="runProviderTag">${esc(currentLabel)}</span></p>
          <h2 id="runTitle">${esc(copy.running)}</h2>
          <p class="run-sub" id="runSub">正在读取书稿档案，准备动笔…</p>
        </div>
        <div class="run-head-side">
          <span class="run-state" id="runState"><i class="run-dot" aria-hidden="true"></i><span id="runStateText">思考中</span></span>
          <button type="button" class="icon-btn icon-btn-sm" data-close title="关闭" aria-label="关闭"><svg class="icon"><use href="#i-close"/></svg></button>
        </div>
      </div>
      <div class="run-progress" id="runProgress" aria-hidden="true"><i></i></div>
      <div class="run-body">
        <section class="run-pane run-thinking" aria-label="思考手记">
          <div class="run-pane-head"><span class="run-pane-title">思考手记</span><span class="run-pane-note">模型公开的思考摘要</span></div>
          <div class="run-scroll" id="runThinkingScroll">
            <p class="run-empty" id="runThinkingEmpty">正在等待模型公开思考摘要…</p>
            <div class="run-thinking-text" id="runThinkingText" hidden></div>
          </div>
        </section>
        <section class="run-pane run-output" aria-label="成稿">
          <div class="run-pane-head"><span class="run-pane-title">成稿</span><span class="run-pane-note" id="runCharCount">0 字</span></div>
          <div class="run-scroll run-output-scroll" id="runOutputScroll" tabindex="0">
            ${payload.kind === 'rewrite' && payload.selection ? `<div class="run-orig" id="runOrig"><span class="run-orig-tag">原文 · ${fmt(payload.selection.length)} 字</span><p class="run-orig-text">${esc(payload.selection)}</p></div>` : ''}
            <p class="run-empty" id="runOutputEmpty">稿子会在这里逐段出现…</p>
            <div class="run-output-text markdown is-streaming" id="runOutputText" hidden></div>
          </div>
        </section>
      </div>
      <div class="run-error" id="runError" hidden>
        <p id="runErrorMessage"></p>
        <div class="run-error-actions">
          <button type="button" class="link-btn" id="runCopyErrorBtn">复制错误</button>
          <button type="button" class="link-btn" id="runFeedbackBtn">反馈这个问题</button>
          <button type="button" class="link-btn" id="runOpenConfigBtn">打开 AI 设置</button>
        </div>
      </div>
      <div class="run-footer">
        <span class="run-meta" id="runMeta">已用时 0 秒</span>
        <div class="run-actions">
          <button type="button" class="btn btn-ghost btn-sm" id="runSaveCandBtn" hidden>存为候选</button>
          <button type="button" class="btn btn-ghost btn-sm" id="runCopyBtn" hidden>复制正文</button>
          <button type="button" class="btn btn-ghost btn-sm" id="runRetryBtn" hidden>重新生成</button>
          <button type="button" class="btn btn-ghost btn-sm" id="runStopBtn">先停下</button>
          <button type="button" class="btn btn-primary btn-sm" id="runAcceptBtn" hidden>收下并回到书桌</button>
        </div>
      </div>`;

    function setRunState(state, text) {
      const box = $r('#runState');
      const label = $r('#runStateText');
      if (box) box.className = 'run-state' + (state ? ' is-' + state : '');
      if (label) label.textContent = text;
    }
    function setProgress(state) {
      const bar = $r('#runProgress');
      if (bar) bar.className = 'run-progress' + (state ? ' is-' + state : '');
    }
    function updateMeta(final) {
      const el = $r('#runMeta');
      if (!el) return;
      const sec = Math.max(0, Math.round((Date.now() - startedAt) / 1000));
      el.textContent = final ? `共用时 ${sec} 秒` : `已用时 ${sec} 秒`;
    }
    function stopTimer() { if (timer) { clearInterval(timer); timer = null; } }
    function makeRunId() {
      return 'r' + Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
    }
    function cancelServerRun(id) {
      if (!id) return;
      fetch('/api/ai/cancel', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ run_id: id }),
        keepalive: true,
      }).catch(() => {});
    }
    function startTimer() {
      stopTimer();
      startedAt = Date.now();
      updateMeta(false);
      timer = setInterval(() => updateMeta(false), 500);
    }
    function nearBottom(el) {
      return !el || el.scrollHeight - el.scrollTop - el.clientHeight < 80 || el.scrollTop === 0;
    }
    function appendThinking(delta) {
      if (!delta) return;
      const scroller = $r('#runThinkingScroll');
      const stick = nearBottom(scroller);
      thinking += delta;
      const empty = $r('#runThinkingEmpty');
      const text = $r('#runThinkingText');
      if (empty) empty.hidden = true;
      if (text) { text.hidden = false; text.textContent = thinking; }
      if (stick) scroller.scrollTop = scroller.scrollHeight;
    }
    function appendOutput(delta) {
      if (!delta) return;
      const scroller = $r('#runOutputScroll');
      const stick = nearBottom(scroller);
      output += delta;
      const empty = $r('#runOutputEmpty');
      const text = $r('#runOutputText');
      const count = $r('#runCharCount');
      if (empty) empty.hidden = true;
      if (text) { text.hidden = false; text.textContent = output; }
      if (count) count.textContent = `${fmt(countWordsClient(output))} 字`;
      if (stick) scroller.scrollTop = scroller.scrollHeight;
    }
    function captureUsage(usage) {
      if (!usage) return;
      const n = Number(usage.reasoning_output_tokens || usage.reasoning_tokens || 0);
      if (n > 0) reasoningTokens = n;
    }
    function handleEvent(ev) {
      if (!alive || !ev || !ev.type) return;
      if (ev.type === 'start') {
        if (ev.engine_label) currentLabel = ev.engine_label;
        const tag = $r('#runProviderTag');
        if (tag) tag.textContent = currentLabel;
        const sub = $r('#runSub');
        if (sub && ev.sources && ev.sources.length) {
          sub.textContent = `已装入 ${ev.sources.join('、')}，模型正在组织内容…`;
        }
      } else if (ev.type === 'status') {
        if (ev.target === 'output') {
          if (!output) {
            const outEmpty = $r('#runOutputEmpty');
            if (outEmpty) outEmpty.textContent = ev.message || '等待模型返回成稿…';
          }
        } else if (!thinking) {
          const empty = $r('#runThinkingEmpty');
          if (empty) empty.textContent = ev.message || '正在等待模型响应…';
        }
      } else if (ev.type === 'thinking') {
        appendThinking(ev.delta || '');
      } else if (ev.type === 'output') {
        appendOutput(ev.delta || '');
      } else if (ev.type === 'segment') {
        const sub = $r('#runSub');
        if (sub && ev.total > 1) sub.textContent = `正在写第 ${ev.index}/${ev.total} 段…`;
      } else if (ev.type === 'usage') {
        captureUsage(ev.usage);
      } else if (ev.type === 'done') {
        finishDone(ev);
      } else if (ev.type === 'error') {
        finishError(ev.message || 'AI 生成失败');
      }
    }
    function finishDone(ev) {
      if (!alive || finished) return;
      finished = true;
      running = false;
      finishedRunId = currentRunId;
      currentRunId = null;
      stopTimer();
      updateMeta(true);
      if (ev && ev.text && String(ev.text).length >= output.length) output = String(ev.text);
      if (ev && ev.thinking && String(ev.thinking).length >= thinking.length) thinking = String(ev.thinking);
      if (ev) captureUsage(ev.usage);
      const outputText = $r('#runOutputText');
      const outputEmpty = $r('#runOutputEmpty');
      const outputScroll = $r('#runOutputScroll');
      if (output) {
        if (outputEmpty) outputEmpty.hidden = true;
        if (outputText) {
          outputText.hidden = false;
          outputText.classList.remove('is-streaming');
          outputText.innerHTML = renderMarkdown(output);
        }
      } else if (outputEmpty) {
        outputEmpty.hidden = false;
        outputEmpty.textContent = '这次没有收到可用的正文。';
      }
      const thText = $r('#runThinkingText');
      const thEmpty = $r('#runThinkingEmpty');
      if (thinking) {
        if (thEmpty) thEmpty.hidden = true;
        if (thText) { thText.hidden = false; thText.textContent = thinking; }
      } else if (thEmpty) {
        thEmpty.hidden = false;
        thEmpty.textContent = reasoningTokens > 0
          ? `本次推理约 ${fmt(reasoningTokens)} tokens，但 ${currentLabel} 没有公开可读的思考内容。`
          : `这次 ${currentLabel} 只返回了成稿，没有公开思考摘要。`;
      }
      const reply = $('#aiReply');
      if (reply) reply.value = output;
      const title = $r('#runTitle');
      if (title) title.textContent = copy.done;
      const sub = $r('#runSub');
      if (sub) sub.textContent = payload.kind === 'rewrite'
        ? '满意就点「替换选中的这段」直接写回原文；替换前会自动留备份，替换后可以撤销。'
        : payload.kind === 'docedit'
          ? '已经按你的话改好整份文档。点「看看哪里变了」逐段对比，只采用你想改的段落。'
          : '已经放进下面的回复框。你可以先关掉这里，确认满意后再点「用上」。';
      setRunState('done', '写好了');
      setProgress('done');
      const stopBtn = $r('#runStopBtn');
      const retryBtn = $r('#runRetryBtn');
      const copyBtn = $r('#runCopyBtn');
      const acceptBtn = $r('#runAcceptBtn');
      if (stopBtn) stopBtn.hidden = true;
      if (retryBtn) retryBtn.hidden = false;
      if (copyBtn) copyBtn.hidden = !output;
      if (acceptBtn) {
        acceptBtn.hidden = !output;
        if (payload.kind === 'rewrite') acceptBtn.textContent = '替换选中的这段';
        else if (payload.kind === 'docedit') acceptBtn.textContent = '看看哪里变了';
      }
      const saveCandBtn = $r('#runSaveCandBtn');
      if (saveCandBtn) saveCandBtn.hidden = !(output && payload.path && /^04-正文\//.test(payload.path) && ['continue', 'polish', 'rewrite'].includes(payload.kind));
      const errorBox = $r('#runError');
      if (errorBox) errorBox.hidden = true;
      if (outputScroll) outputScroll.scrollTop = 0;
      state.assistant.busy = false;
      updateAssistantState();
    }
    function finishError(message) {
      if (!alive || finished) return;
      finished = true;
      running = false;
      currentRunId = null;
      stopTimer();
      updateMeta(true);
      setRunState('error', '没写成');
      setProgress('error');
      const title = $r('#runTitle');
      if (title) title.textContent = copy.failed;
      const sub = $r('#runSub');
      if (sub) sub.textContent = '可以看看下面的提示，换一个来源或稍后再试。';
      lastRunError = message || '';
      const errorBox = $r('#runError');
      const errorMsg = $r('#runErrorMessage');
      if (errorBox) errorBox.hidden = false;
      if (errorMsg) errorMsg.textContent = lastRunError;
      const stopBtn = $r('#runStopBtn');
      const retryBtn = $r('#runRetryBtn');
      const copyBtn = $r('#runCopyBtn');
      const acceptBtn = $r('#runAcceptBtn');
      if (stopBtn) stopBtn.hidden = true;
      if (retryBtn) retryBtn.hidden = false;
      if (copyBtn) copyBtn.hidden = !output;
      if (acceptBtn) acceptBtn.hidden = true;
      const saveCandBtn = $r('#runSaveCandBtn');
      if (saveCandBtn) saveCandBtn.hidden = true;
      state.assistant.busy = false;
      updateAssistantState();
    }
    function stopRun() {
      if (!alive || !running || finished) return;
      running = false;
      stopped = true;
      stopTimer();
      updateMeta(true);
      cancelServerRun(currentRunId);
      currentRunId = null;
      if (controller) { try { controller.abort(); } catch (e) {} controller = null; }
      setRunState('stopped', '已停下');
      setProgress('stopped');
      const title = $r('#runTitle');
      if (title) title.textContent = '先停在这里';
      const sub = $r('#runSub');
      if (sub) sub.textContent = '这次的内容没有自动放进回复框，可以重新生成。';
      const stopBtn = $r('#runStopBtn');
      const retryBtn = $r('#runRetryBtn');
      const copyBtn = $r('#runCopyBtn');
      const acceptBtn = $r('#runAcceptBtn');
      if (stopBtn) stopBtn.hidden = true;
      if (retryBtn) retryBtn.hidden = false;
      if (copyBtn) copyBtn.hidden = !output;
      if (acceptBtn) acceptBtn.hidden = true;
      const saveCandBtn = $r('#runSaveCandBtn');
      if (saveCandBtn) saveCandBtn.hidden = true;
      state.assistant.busy = false;
      updateAssistantState();
    }
    function resetRunUI() {
      thinking = '';
      output = '';
      reasoningTokens = 0;
      finished = false;
      stopped = false;
      finishedRunId = null;
      const thText = $r('#runThinkingText');
      const thEmpty = $r('#runThinkingEmpty');
      if (thText) { thText.textContent = ''; thText.hidden = true; }
      if (thEmpty) { thEmpty.hidden = false; thEmpty.textContent = '正在等待模型公开思考摘要…'; }
      const outText = $r('#runOutputText');
      const outEmpty = $r('#runOutputEmpty');
      if (outText) { outText.innerHTML = ''; outText.hidden = true; outText.classList.add('is-streaming'); }
      if (outEmpty) { outEmpty.hidden = false; outEmpty.textContent = '稿子会在这里逐段出现…'; }
      const count = $r('#runCharCount');
      if (count) count.textContent = '0 字';
      const errorBox = $r('#runError');
      if (errorBox) errorBox.hidden = true;
      const title = $r('#runTitle');
      if (title) title.textContent = copy.running;
      const sub = $r('#runSub');
      if (sub) sub.textContent = '正在读取书稿档案，准备动笔…';
      setRunState('', '思考中');
      setProgress('');
      const stopBtn = $r('#runStopBtn');
      const retryBtn = $r('#runRetryBtn');
      const copyBtn = $r('#runCopyBtn');
      const acceptBtn = $r('#runAcceptBtn');
      if (stopBtn) stopBtn.hidden = false;
      if (retryBtn) retryBtn.hidden = true;
      if (copyBtn) copyBtn.hidden = true;
      if (acceptBtn) acceptBtn.hidden = true;
      const saveCandBtn = $r('#runSaveCandBtn');
      if (saveCandBtn) saveCandBtn.hidden = true;
    }
    function startStream() {
      if (!alive) return;
      resetRunUI();
      running = true;
      finished = false;
      stopped = false;
      state.assistant.busy = true;
      updateAssistantState();
      startTimer();
      controller = new AbortController();
      currentRunId = makeRunId();
      const signal = controller.signal;
      const runBody = Object.assign({}, payload, { run_id: currentRunId });
      const url = `/api/books/${encodeURIComponent(state.book.name)}/ai/stream`;
      (async () => {
        try {
          const res = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(runBody),
            signal,
          });
          if (!res.ok) {
            let data = null;
            try { data = await res.json(); } catch (e) {}
            throw new Error((data && data.error) || `请求失败（${res.status}）`);
          }
          if (!res.body) {
            const raw = await res.text();
            for (const line of raw.split('\n')) {
              const trimmed = line.trim();
              if (!trimmed) continue;
              try { handleEvent(JSON.parse(trimmed)); } catch (e) {}
            }
          } else {
            const reader = res.body.getReader();
            const decoder = new TextDecoder();
            let buf = '';
            while (true) {
              const chunk = await reader.read();
              if (chunk.done) break;
              buf += decoder.decode(chunk.value, { stream: true });
              let nl = buf.indexOf('\n');
              while (nl >= 0) {
                const line = buf.slice(0, nl).trim();
                buf = buf.slice(nl + 1);
                if (line) {
                  try { handleEvent(JSON.parse(line)); } catch (e) {}
                }
                nl = buf.indexOf('\n');
              }
            }
            buf += decoder.decode();
            const tail = buf.trim();
            if (tail) { try { handleEvent(JSON.parse(tail)); } catch (e) {} }
          }
          if (alive && running && !finished && !stopped) {
            finishError('AI 连接提前结束了，请再试一次。');
          }
        } catch (e) {
          if (e && e.name === 'AbortError') return;
          if (alive && !finished && !stopped) finishError(e.message || 'AI 生成失败，请再试一次。');
        }
      })();
    }

    openModal(modalHtml, (root) => {
      root.querySelector('#runStopBtn').addEventListener('click', stopRun);
      root.querySelector('#runRetryBtn').addEventListener('click', () => { if (!state.assistant.busy) startStream(); });
      root.querySelector('#runCopyBtn').addEventListener('click', async () => {
        if (!output) return;
        const ok = await copyText(output);
        toast(ok ? '已复制成稿' : '复制失败，请手动选中复制', ok ? {} : { type: 'error' });
      });
      root.querySelector('#runSaveCandBtn').addEventListener('click', async () => {
        if (!output || !payload.path) return;
        try {
          await api(`/api/books/${encodeURIComponent(state.book.name)}/candidates`, {
            method: 'POST',
            body: {
              path: payload.path, text: output, kind: payload.kind,
              selection: payload.selection || '', action: payload.action || '',
            },
          });
          toast('已存进候选稿夹，可以在章节右上角「候选稿」里对比');
        } catch (e) { toast(e.message, { type: 'error' }); }
      });
      root.querySelector('#runAcceptBtn').addEventListener('click', async () => {
        if (payload.kind === 'docedit') {
          if (!output) return;
          if (finishedRunId) state.lastRun = { id: finishedRunId, kind: payload.kind };
          closeModal();
          setTimeout(() => { showDiffPreview('docedit', output); }, 80);
          return;
        }
        if (payload.kind === 'rewrite') {
          if (!output) return;
          if (finishedRunId) state.lastRun = { id: finishedRunId, kind: payload.kind };
          const rw = state.rewrite;
          // 先关掉手记，再弹出 diff 预览；确认前不写回，避免误替换
          closeModal();
          await new Promise((r) => setTimeout(r, 0));
          await showRewriteDiffPreview(output, { target: (rw && rw.text) || payload.selection || '', anchor: (rw && rw.anchor) || null });
          return;
        }
        if (finishedRunId) state.lastRun = { id: finishedRunId, kind: payload.kind };
        closeModal();
        setTimeout(() => { openLift('aiReply'); }, 70);
      });
      root.querySelector('#runCopyErrorBtn').addEventListener('click', async () => {
        const ok = await copyText(lastRunError || '');
        toast(ok ? '已复制错误信息' : '复制失败，请手动选中错误文字复制', ok ? {} : { type: 'error' });
      });
      root.querySelector('#runFeedbackBtn').addEventListener('click', () => {
        showFeedback(`AI 写作时出错：\n来源：${currentLabel}\n${lastRunError}`);
      });
      root.querySelector('#runOpenConfigBtn').addEventListener('click', () => {
        const isApi = payload.engine === 'api';
        closeModal();
        setTimeout(() => showAiConfig(isApi ? 'api' : 'local'), 30);
      });
      startStream();
    }, {
      className: 'modal-card-run',
      ariaLabel: 'AI 写作过程',
      focusFirst: false,
      onClose: () => {
        alive = false;
        stopTimer();
        if (running && currentRunId) cancelServerRun(currentRunId);
        currentRunId = null;
        if (controller) { try { controller.abort(); } catch (e) {} controller = null; }
        state.assistant.busy = false;
        updateAssistantState();
      },
    });
  }

  async function onRunLocalAI() {
    const kind = state.assistant.kind;
    if (state.assistant.busy) return;
    const provider = currentAiProvider();
    if (!provider) {
      toast('还没有可用的 AI，请先打开「AI 设置」', { type: 'error' });
      showAiConfig('api');
      return;
    }
    if (!rewritePending() && kind === 'section') {
      const mode = await resolveSectionRunMode();
      if (mode === 'docedit') {
        if (state.dirty) await saveNow();
        showAiRunModal({ kind: 'docedit', path: state.doc.path, extra: $('#extraNote').value, engine: provider.id }, provider);
        return;
      }
      if (mode !== 'section') return;
    }
    const rwPayload = currentRewritePayload($('#extraNote').value, provider);
    if (rwPayload) {
      if (state.dirty) await saveNow();
      showAiRunModal(rwPayload, provider);
      return;
    }
    if (!userCanUse(kind)) { toast('这个动作要用在正文章节上，请先在左边点开一章正文', { type: 'error' }); return; }
    if (state.dirty) await saveNow();
    let segments = 1;
    if (kind === 'continue' && state.doc && state.doc.is_chapter) {
      const targetWords = state.book.target_words || 3000;
      const curWords = countWordsClient(state.doc.body || '');
      const remaining = targetWords - curWords;
      if (remaining > 3200) segments = Math.min(4, Math.ceil(remaining / 2500));
    }
    const payload = {
      kind,
      path: state.doc ? state.doc.path : null,
      extra: $('#extraNote').value,
      engine: provider.id,
      segments,
      volume: 0,
    };
    showAiRunModal(payload, provider);
  }

  async function undoLastApply() {
    const la = state.lastApply;
    if (!la || !la.prev_text) return;
    try {
      for (const f of (la.filled || [])) {
        if (!f || !f.path || typeof f.prev_text !== 'string') continue;
        try {
          await api(`/api/books/${encodeURIComponent(state.book.name)}/file`, {
            method: 'PUT',
            body: { path: f.path, text: f.prev_text },
          });
        } catch (err) { /* 单个档案恢复失败不影响其余 */ }
      }
      const data = await api(`/api/books/${encodeURIComponent(state.book.name)}/file`, {
        method: 'PUT',
        body: { path: la.path, text: la.prev_text, base_version: la.version },
      });
      state.lastApply = null;
      state.sectionCache = new Map();
      if (state.doc && state.doc.path === data.doc.path) {
        state.doc = data.doc; state.dirty = false;
        showDocContent(state.doc);
        updateDocHeader(); updateWordStatus(); setSaveState('saved');
      }
      const fresh = await api('/api/books/' + encodeURIComponent(state.book.name));
      state.book = fresh.book;
      renderNav(); updateAssistantState();
      toast('已经恢复到上一步了');
    } catch (e) {
      toast(e.message, { type: 'error' });
    }
  }

  // ------------------------------------------------------------------
  // 历史版本 / 写作记录
  // ------------------------------------------------------------------
  function stripForDiff(raw, isChapter) {
    let t = String(raw || '').replace(/\r\n?/g, '\n');
    t = t.replace(/^---\n[\s\S]*?\n---\n?/, '');
    if (isChapter) {
      const lines = t.split('\n');
      let i = 0;
      while (i < lines.length && !lines[i].trim()) i++;
      if (i < lines.length && lines[i].startsWith('# ')) {
        lines.splice(i, 1);
        t = lines.join('\n');
      }
    }
    return t.trim();
  }

  function historyBlockHtml(oldLabel, newLabel, block) {
    if (block.op === 'equal') {
      return `<div class="diff-block is-equal"><div class="diff-text">${esc(block.text)}</div></div>`;
    }
    const oldHtml = (block.old || []).map(p => `<div class="diff-text">${esc(p)}</div>`).join('') || '<div class="diff-text diff-empty">（无）</div>';
    const newHtml = (block.new || []).map(p => `<div class="diff-text">${esc(p)}</div>`).join('') || '<div class="diff-text diff-empty">（已删除）</div>';
    return `<div class="diff-block is-change">
      <div class="diff-side diff-old"><span class="diff-tag">${esc(oldLabel)}</span>${oldHtml}</div>
      <div class="diff-side diff-new"><span class="diff-tag">${esc(newLabel)}</span>${newHtml}</div>
    </div>`;
  }

  async function restoreHistoryVersion(path, name) {
    try {
      const data = await api(`/api/books/${encodeURIComponent(state.book.name)}/history/restore`, {
        method: 'POST', body: { path, name },
      });
      const res = data.result;
      state.book = data.book;
      state.lastApply = { path: res.path, prev_text: res.prev_text, version: res.version };
      if (state.doc && res.path === state.doc.path) {
        state.doc = res;
        state.dirty = false;
        showDocContent(state.doc);
        updateDocHeader(); updateWordStatus(); setSaveState('saved');
      }
      renderNav(); updateAssistantState();
      toast('已经恢复到所选的历史版本', { action: { label: '撤销', onClick: () => undoLastApply() }, duration: 10000 });
    } catch (e) { toast(e.message, { type: 'error' }); }
  }

  async function showHistoryDiff(path, name) {
    const q = encodeURIComponent(state.book.name);
    let item, curRaw = '';
    try {
      item = await api(`/api/books/${q}/history-item?path=${encodeURIComponent(path)}&name=${encodeURIComponent(name)}`);
      if (state.doc && state.doc.path === path) curRaw = state.doc.text || '';
      else curRaw = (await api(`/api/books/${q}/file?path=${encodeURIComponent(path)}`)).doc.text || '';
      const isChapter = /^04-正文\//.test(path);
      const oldBody = stripForDiff(item.text, isChapter);
      const newBody = stripForDiff(curRaw, isChapter);
      const d = await api(`/api/books/${q}/preview`, {
        method: 'POST', body: { old_text: oldBody, new_text: newBody },
      });
      const blocks = d.blocks || [];
      const listHtml = blocks.length
        ? blocks.map(b => historyBlockHtml(item.time || item.label || '历史版', '当前稿', b)).join('')
        : '<p class="modal-text">两版内容一致。</p>';
      openModal(`<h2>与当前稿对比</h2>
        <p class="modal-lede">${esc(item.time || item.label || name)} 的版本 → 当前稿：左边是当时的稿子，右边是现在的稿子。</p>
        <div class="diff-list">${listHtml}</div>
        <div class="modal-actions">
          <button type="button" class="btn btn-ghost" data-close>关闭</button>
          <button type="button" class="btn btn-primary" id="histRestoreFromDiff">恢复到这一版</button>
        </div>`, (root) => {
        root.querySelector('#histRestoreFromDiff').addEventListener('click', () => {
          openModal(`<h2>恢复到这一版？</h2>
            <p class="modal-text">会用 ${esc(item.time || item.label || name)} 的这份稿子覆盖当前内容，当前稿也会先备份一份。</p>
            <div class="modal-actions">
              <button type="button" class="btn btn-ghost" data-close>先不用</button>
              <button type="button" class="btn btn-primary" id="histConfirm">确认恢复</button>
            </div>`, (r2) => {
            r2.querySelector('#histConfirm').addEventListener('click', async () => {
              closeModal();
              await restoreHistoryVersion(path, name);
            });
          });
        });
      }, { className: 'modal-card-diff' });
    } catch (e) { toast(e.message, { type: 'error' }); }
  }

  async function showHistory() {
    if (!state.doc) return;
    const doc = state.doc;
    const q = encodeURIComponent(state.book.name);
    let data;
    try {
      data = await api(`/api/books/${q}/history?path=${encodeURIComponent(doc.path)}`);
    } catch (e) { toast(e.message, { type: 'error' }); return; }
    const items = data.items || [];
    if (!items.length) { toast('这个文档还没有历史版本：每次保存前会自动留一份备份'); return; }
    const rows = items.map((it, idx) => `
      <div class="hist-row">
        <div class="hist-meta"><b>${esc(it.time || it.label || it.name)}</b><span>约 ${fmt(it.words)} 字</span></div>
        <div class="hist-actions">
          <button type="button" class="btn btn-ghost btn-sm" data-hist-view="${idx}">对比当前</button>
          <button type="button" class="btn btn-ghost btn-sm" data-hist-restore="${idx}">恢复</button>
        </div>
      </div>`).join('');
    openModal(`<h2>历史版本</h2>
      <p class="modal-lede">「${esc(doc.path)}」每次保存前的旧稿都会自动留一份（每个文件最多 30 份）。</p>
      <div class="hist-list" id="histList">${rows}</div>
      <div class="modal-actions"><button type="button" class="btn btn-ghost" data-close>关闭</button></div>`, (root) => {
      root.querySelector('#histList').addEventListener('click', (e) => {
        const viewBtn = e.target.closest('[data-hist-view]');
        const restoreBtn = e.target.closest('[data-hist-restore]');
        if (viewBtn) {
          const it = items[Number(viewBtn.dataset.histView)];
          showHistoryDiff(doc.path, it.name);
        } else if (restoreBtn) {
          const it = items[Number(restoreBtn.dataset.histRestore)];
          openModal(`<h2>恢复到这一版？</h2>
            <p class="modal-text">会用 ${esc(it.time || it.label || it.name)} 的这份稿子覆盖当前内容，当前稿也会先备份一份。</p>
            <div class="modal-actions">
              <button type="button" class="btn btn-ghost" data-close>先不用</button>
              <button type="button" class="btn btn-primary" id="histConfirm">确认恢复</button>
            </div>`, (r2) => {
            r2.querySelector('#histConfirm').addEventListener('click', async () => {
              closeModal();
              await restoreHistoryVersion(doc.path, it.name);
            });
          });
        }
      });
    });
  }

  async function showTaskLog() {
    let data;
    try {
      const book = state.book ? state.book.name : '';
      data = await api(`/api/tasks?book=${encodeURIComponent(book)}&limit=30`);
    } catch (e) { toast(e.message, { type: 'error' }); return; }
    const items = data.items || [];
    if (!items.length) { toast('还没有写作记录：用「让 AI 直接写」之后会记在这里'); return; }
    const rows = items.map(it => `
      <tr>
        <td>${esc(String(it.ts || '').slice(5, 16))}</td>
        <td>${esc(KIND_LABELS[it.kind] || it.kind || '')}</td>
        <td>${esc(it.engine_label || it.engine || '')}</td>
        <td>${Math.round((it.duration_ms || 0) / 1000)} 秒</td>
        <td>${fmt(it.chars || 0)} 字</td>
        <td>${it.accepted ? '已用上' : '未用'}</td>
      </tr>`).join('');
    openModal(`<h2>最近写作记录</h2>
      <p class="modal-lede">每次「让 AI 直接写」都会记一笔：来源、耗时、字数和有没有用上。最多保留最近 500 条。</p>
      <div class="task-table-wrap">
        <table class="task-table">
          <thead><tr><th>时间</th><th>类型</th><th>来源</th><th>耗时</th><th>字数</th><th>状态</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
      <div class="modal-actions"><button type="button" class="btn btn-ghost" data-close>关闭</button></div>`, null, { className: 'modal-card-log' });
  }

  // ------------------------------------------------------------------
  // 档案总览 / 一致性检查
  // ------------------------------------------------------------------
  function askRowRewrite(ctx) {
    openModal(`<h2>AI 重写这一行</h2>
      <p class="modal-lede">《${esc(ctx.label)}》${ctx.heading ? ' · ' + esc(ctx.heading) : ''} 的第 ${ctx.row + 1} 行；只会改写这一行，其它行和档案内容不会动。</p>
      <div class="row-rewrite-preview">${(ctx.headers || []).map((h, i) => `<div><b>${esc(h || ('第 ' + (i + 1) + ' 列'))}</b><span>${esc((ctx.cells || [])[i] || '（空）')}</span></div>`).join('')}</div>
      <label class="field-label" for="rowRewriteAsk">想让 AI 怎么改这一行？（可不填）</label>
      <textarea id="rowRewriteAsk" class="bk-note idea-result" rows="3" placeholder="例如：根据最新章节更新人物状态，保持简洁；或者：补全动机和冲突，但不要改已有事实。"></textarea>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost" data-close>先不用</button>
        <button type="button" class="btn btn-primary" id="rowRewriteGo">开始重写</button>
      </div>`, (root) => {
      root.querySelector('#rowRewriteGo').addEventListener('click', async () => {
        const ask = root.querySelector('#rowRewriteAsk').value.trim();
        closeModal();
        await startRowRewrite(ctx, ask);
      });
    }, { className: 'modal-card-rowrewrite' });
  }

  async function startRowRewrite(ctx, instruction) {
    if (!state.book) return;
    if (state.assistant.busy) { toast('AI 还在写，稍等一下', { type: 'error' }); return; }
    state.rewrite = { path: ctx.path, text: ctx.rowText, action: 'row', kind: 'row', anchor: ctx.anchor || null, extra: instruction || '' };
    updateRewriteNotice();
    const provider = currentAiProvider();
    const payload = { kind: 'rewrite', path: ctx.path, extra: instruction || '', selection: ctx.rowText, action: 'row', engine: provider ? provider.id : '' };
    if (provider) {
      if (state.dirty) await saveNow();
      showAiRunModal(payload, provider);
      return;
    }
    try {
      const data = await api(`/api/books/${encodeURIComponent(state.book.name)}/pack`, { method: 'POST', body: payload });
      state.lastPack = data;
      const ok = await copyText(data.pack);
      if (ok) {
        markPackCopied();
        openAssistant();
        toast('这一行的改写写作包已复制：去 AI 粘贴发送，再把结果贴回第 2 步', { action: { label: '去粘贴回复', onClick: focusReplyBox }, duration: 10000 });
      } else {
        openPackModal(data, '没能自动复制，请在这里手动选中复制：');
      }
    } catch (e) { toast(e.message, { type: 'error' }); clearRewrite(); }
  }

  async function showArchiveOverview() {
    if (!state.book) return;
    const q = encodeURIComponent(state.book.name);
    let data;
    try { data = await api(`/api/books/${q}/archive`); }
    catch (e) { toast(e.message, { type: 'error' }); return; }

    const cards = data.sources.map((src, si) => {
      const tables = (src.tables || []).map((t, ti) => {
        const heads = (t.headers || []).map(h => `<th>${esc(h)}</th>`).join('');
        const rows = (t.rows || []).map((r, ri) => `
          <tr data-path="${esc(src.path)}" data-heading="${esc(t.heading)}" data-row="${ri}">
            ${r.map((cell, ci) => `<td><input class="tbl-input" value="${esc(cell)}" data-col="${ci}" aria-label="${esc((t.headers || [])[ci] || '')}"></td>`).join('')}
            <td class="tbl-op"><button type="button" class="btn btn-ghost btn-sm" data-save-row>保存</button><button type="button" class="btn btn-ghost btn-sm" data-ai-row title="让 AI 重写这一行">AI 重写</button></td>
          </tr>`).join('');
        return `<div class="arch-card">
          <div class="arch-card-head">
            <h3>${esc(t.heading || src.label)}</h3>
            <button type="button" class="link-btn" data-add-row="${si}:${ti}">＋ 新增一行</button>
          </div>
          <div class="tbl-wrap"><table class="arch-table">
            <thead><tr>${heads}<th></th></tr></thead>
            <tbody data-table="${si}:${ti}">${rows}</tbody>
          </table></div>
        </div>`;
      }).join('');
      return `<section class="arch-src"><h4>${esc(src.label)}</h4>${tables || '<p class="hint">这个文档里没有表格。</p>'}</section>`;
    }).join('');

    openModal(`<h2>档案总览</h2>
      <p class="modal-lede">把《总纲与世界观》《人物状态卡》《伏笔与时间线》里的表格整理成表单；改完点这一行的「保存」就会写回 Markdown。</p>
      <div class="arch-body" id="archBody">${cards}</div>
      <div class="modal-actions"><button type="button" class="btn btn-ghost" data-close>关闭</button></div>`, (root) => {
      root.querySelector('#archBody').addEventListener('click', async (e) => {
        const add = e.target.closest('[data-add-row]');
        if (add) {
          const [si, ti] = add.dataset.addRow.split(':').map(Number);
          const src = data.sources[si];
          const t = src.tables[ti];
          const tbody = root.querySelector(`tbody[data-table="${si}:${ti}"]`);
          const tr = document.createElement('tr');
          tr.dataset.path = src.path;
          tr.dataset.heading = t.heading;
          tr.dataset.newRow = '1';
          tr.innerHTML = (t.headers || []).map((h, ci) => `<td><input class="tbl-input" value="" data-col="${ci}" aria-label="${esc(h)}"></td>`).join('')
            + '<td class="tbl-op"><button type="button" class="btn btn-primary btn-sm" data-save-row>保存</button></td>';
          tbody.appendChild(tr);
          const first = tr.querySelector('input');
          if (first) first.focus();
          return;
        }
        const aiRow = e.target.closest('[data-ai-row]');
        if (aiRow) {
          const tr = aiRow.closest('tr');
          const cells = Array.from(tr.querySelectorAll('.tbl-input')).map(i => i.value.trim());
          const path = tr.dataset.path || '';
          const heading = tr.dataset.heading || '';
          const rowIndex = Number(tr.dataset.row);
          try {
            const fresh = await api(`/api/books/${q}/table-row`, {
              method: 'POST',
              body: { path, heading, row: rowIndex, cells },
            });
            data = fresh.archive;
            state.book = fresh.book;
            state.sectionCache = new Map();
            if (state.doc && state.doc.path === path) {
              const keepTop = $('#paperWrap') ? $('#paperWrap').scrollTop : 0;
              state.doc = fresh.doc; state.dirty = false;
              showDocContent(state.doc);
              if ($('#paperWrap')) $('#paperWrap').scrollTop = keepTop;
              updateDocHeader(); updateWordStatus(); setSaveState('saved');
            }
            const src = (data.sources || []).find(s => s.path === path) || {};
            const table = (src.tables || []).find(t => (t.heading || '') === heading);
            const rowText = table && table.row_texts ? table.row_texts[rowIndex] : '';
            const anchor = table && table.row_anchors ? table.row_anchors[rowIndex] : null;
            if (!rowText) { toast('这一行刚变过，请关掉后重新打开档案总览', { type: 'error' }); return; }
            askRowRewrite({
              path, label: src.label || path, heading: heading || (table && table.heading) || '',
              row: rowIndex, rowText, anchor,
              headers: (table && table.headers) || [],
              cells: (table && table.rows && table.rows[rowIndex]) || cells,
            });
          } catch (err) { toast(err.message || '保存这一行失败', { type: 'error' }); }
          return;
        }
        const save = e.target.closest('[data-save-row]');
        if (!save) return;
        const tr = save.closest('tr');
        const cells = Array.from(tr.querySelectorAll('.tbl-input')).map(i => i.value.trim());
        try {
          await api(`/api/books/${q}/table-row`, {
            method: 'POST',
            body: {
              path: tr.dataset.path,
              heading: tr.dataset.heading,
              row: tr.dataset.newRow ? null : Number(tr.dataset.row),
              cells,
            },
          });
          toast('已保存这一行');
          await showArchiveOverview();
        } catch (err) { toast(err.message, { type: 'error' }); }
      });
    }, { className: 'modal-card-arch', focusFirst: false });
  }

  async function showConsistency() {
    if (!state.book) return;
    let data;
    try { data = await api(`/api/books/${encodeURIComponent(state.book.name)}/consistency`); }
    catch (e) { toast(e.message, { type: 'error' }); return; }
    const items = data.issues || [];
    const html = items.map(it => `<div class="cons-item is-${esc(it.level || 'info')}">${esc(it.message)}</div>`).join('');
    openModal(`<h2>一致性检查</h2>
      <p class="modal-lede">检查过期伏笔、人物状态是否落后、已完成章节有没有摘要卡。</p>
      <div class="cons-list">${html}</div>
      <div class="modal-actions"><button type="button" class="btn btn-ghost" data-close>关闭</button></div>`, null, { className: 'modal-card-cons' });
  }

  // ------------------------------------------------------------------
  // 成品导出（M5）
  // ------------------------------------------------------------------
  async function showExportModal() {
    if (!state.book) return;
    const book = state.book;
    const chapters = book.chapters || [];
    if (!chapters.length) { toast('这本书还没有正文章节，先写一章再导出吧', { type: 'error' }); return; }
    let planning = null;
    try { planning = await api(`/api/books/${encodeURIComponent(book.name)}/planning`); } catch (e) { /* 忽略 */ }
    const volumes = ((planning && planning.volumes) || []).filter(v => (v.chapters || []).length);
    let format = 'txt';
    let scope = 'whole';
    const chosen = new Set(chapters.map(c => String(c.num)));

    const formats = [
      { id: 'txt', name: 'TXT 纯文本', desc: '体积小、随处能打开，适合导入其它写作软件' },
      { id: 'md', name: 'Markdown', desc: '保留正文里的原始标记，适合继续编辑' },
      { id: 'epub', name: 'EPUB 电子书', desc: '手机和阅读器可读，自带目录' },
      { id: 'docx', name: 'Word 文档 (.docx)', desc: '零依赖自建，可直接拿去排版或打印' },
      { id: 'html', name: '打印 / 存为 PDF', desc: '打开排版页后，在浏览器里「打印 → 存储为 PDF」' },
    ];
    const formatHtml = formats.map(f => `
      <button type="button" class="export-fmt ${f.id === format ? 'on' : ''}" data-fmt="${f.id}">
        <b>${esc(f.name)}</b><span>${esc(f.desc)}</span>
      </button>`).join('');
    const volOptions = volumes.map((v, i) => `<option value="${i + 1}">${esc(v.label)}${v.title ? ' · ' + esc(v.title) : ''}（${(v.chapters || []).length} 章）</option>`).join('');
    const chapterList = chapters.map(c => `
      <label class="export-ch"><input type="checkbox" value="${c.num}" checked>
        <span class="export-ch-num">${pad2(c.num)}</span><span class="export-ch-title">${esc(c.title)}</span>
        <span class="export-ch-words">${fmt(c.words)} 字</span></label>`).join('');

    openModal(`<h2>导出成品</h2>
      <p class="modal-lede">选格式和范围，导出的文件会直接下载到浏览器默认的下载文件夹；书稿本身不会改动。</p>
      <div class="export-section">
        <p class="export-label">1. 格式</p>
        <div class="export-formats" id="exportFormats">${formatHtml}</div>
      </div>
      <div class="export-section">
        <p class="export-label">2. 范围</p>
        <div class="export-scopes" id="exportScopes">
          <button type="button" class="export-scope on" data-scope="whole">整书（${chapters.length} 章）</button>
          <button type="button" class="export-scope" data-scope="volume" ${volumes.length ? '' : 'disabled title="先在《卷章规划》里填分卷规划"'}>按分卷</button>
          <button type="button" class="export-scope" data-scope="chapters">选章</button>
        </div>
        <div class="export-sub" id="exportVolumeRow" hidden>
          <select id="exportVolume" class="export-select">${volOptions || '<option value="1">没有可用的分卷</option>'}</select>
        </div>
        <div class="export-sub" id="exportChaptersRow" hidden>
          <div class="export-ch-tools">
            <button type="button" class="link-btn" id="exportAllChapters">全选</button>
            <button type="button" class="link-btn" id="exportNoneChapters">清空</button>
            <span class="hint" id="exportChosenCount"></span>
          </div>
          <div class="export-ch-list" id="exportChapterList">${chapterList}</div>
        </div>
      </div>
      <p class="export-summary" id="exportSummary"></p>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost" data-close>取消</button>
        <button type="button" class="btn btn-primary" id="exportGoBtn"><svg class="icon"><use href="#i-folder"/></svg>开始导出</button>
      </div>`, (root) => {
      const summary = root.querySelector('#exportSummary');
      const volRow = root.querySelector('#exportVolumeRow');
      const chRow = root.querySelector('#exportChaptersRow');
      const chCount = root.querySelector('#exportChosenCount');
      function refresh() {
        const volEl = root.querySelector('#exportVolume');
        const vol = volumes[Number(volEl.value) - 1];
        let text = '';
        if (scope === 'whole') text = `整书：${chapters.length} 章 · 约 ${fmt(book.total_words)} 字`;
        else if (scope === 'volume') text = vol ? `${vol.label}${vol.title ? ' ' + vol.title : ''}：${(vol.chapters || []).length} 章` : '还没有可导出的分卷';
        else text = `选章：已选 ${chosen.size} / ${chapters.length} 章`;
        summary.textContent = text;
        chCount.textContent = `已选 ${chosen.size} 章`;
      }
      root.querySelector('#exportFormats').addEventListener('click', (e) => {
        const b = e.target.closest('[data-fmt]');
        if (!b) return;
        format = b.dataset.fmt;
        root.querySelectorAll('#exportFormats .export-fmt').forEach(x => x.classList.toggle('on', x === b));
      });
      root.querySelector('#exportScopes').addEventListener('click', (e) => {
        const b = e.target.closest('[data-scope]');
        if (!b || b.disabled) return;
        scope = b.dataset.scope;
        root.querySelectorAll('#exportScopes .export-scope').forEach(x => x.classList.toggle('on', x === b));
        volRow.hidden = scope !== 'volume';
        chRow.hidden = scope !== 'chapters';
        refresh();
      });
      root.querySelector('#exportVolume').addEventListener('change', refresh);
      root.querySelector('#exportChapterList').addEventListener('change', (e) => {
        const cb = e.target.closest('input[type=checkbox]');
        if (!cb) return;
        if (cb.checked) chosen.add(cb.value); else chosen.delete(cb.value);
        refresh();
      });
      root.querySelector('#exportAllChapters').addEventListener('click', () => {
        chapters.forEach(c => chosen.add(String(c.num)));
        root.querySelectorAll('#exportChapterList input').forEach(cb => { cb.checked = true; });
        refresh();
      });
      root.querySelector('#exportNoneChapters').addEventListener('click', () => {
        chosen.clear();
        root.querySelectorAll('#exportChapterList input').forEach(cb => { cb.checked = false; });
        refresh();
      });
      root.querySelector('#exportGoBtn').addEventListener('click', () => {
        const q = encodeURIComponent(book.name);
        const p = new URLSearchParams();
        p.set('format', format);
        p.set('scope', scope);
        if (scope === 'volume') p.set('volume', root.querySelector('#exportVolume').value);
        if (scope === 'chapters') {
          if (!chosen.size) { toast('请至少勾选一个章节', { type: 'error' }); return; }
          const nums = chapters.filter(c => chosen.has(String(c.num))).map(c => c.num);
          p.set('chapters', nums.join(','));
        }
        const url = `/api/books/${q}/export?${p.toString()}`;
        if (format === 'html') {
          const w = window.open(url, '_blank');
          if (!w) { toast('浏览器拦截了新窗口，请允许弹出窗口后再试', { type: 'error' }); return; }
          closeModal();
          toast('已打开排版页，在浏览器里选「打印 → 存储为 PDF」即可');
          return;
        }
        const a = document.createElement('a');
        a.href = url; a.download = ''; a.style.display = 'none';
        document.body.appendChild(a); a.click(); a.remove();
        closeModal();
        toast('已开始导出，请到浏览器的下载文件夹查看');
      });
      refresh();
    }, { className: 'modal-card-export', focusFirst: false });
  }

  // ------------------------------------------------------------------
  // 人物关系图 / 故事时间线（M6）
  // ------------------------------------------------------------------
  function storyGraphSvg(data) {
    const chars = data.characters || [];
    const relations = data.relations || [];
    const names = [];
    const add = (n) => { if (n && !names.includes(n)) names.push(n); };
    chars.forEach(c => add(c.name));
    relations.forEach(r => { add(r.a); add(r.b); });
    if (!relations.length) {
      return `<div class="story-empty">《人物状态卡》里还没有填「人物关系」表。填上「人物 A / 人物 B / 关系类型」后，这里会自动画出关系图。</div>`;
    }
    const shown = names.slice(0, 16);
    const W = 660, H = 400, cx = W / 2, cy = H / 2;
    const R = Math.min(W, H) / 2 - 64;
    const pos = {};
    shown.forEach((n, i) => {
      const ang = -Math.PI / 2 + (i * 2 * Math.PI) / shown.length;
      pos[n] = { x: cx + R * Math.cos(ang), y: cy + R * Math.sin(ang) };
    });
    const edges = relations.filter(r => pos[r.a] && pos[r.b]).map(r => {
      const p1 = pos[r.a], p2 = pos[r.b];
      const mx = (p1.x + p2.x) / 2, my = (p1.y + p2.y) / 2;
      const label = [r.type, r.trust].filter(Boolean).join(' · ');
      return `<g class="rel-edge"><line x1="${p1.x.toFixed(1)}" y1="${p1.y.toFixed(1)}" x2="${p2.x.toFixed(1)}" y2="${p2.y.toFixed(1)}"></line>`
        + (label ? `<text x="${mx.toFixed(1)}" y="${(my - 5).toFixed(1)}" text-anchor="middle">${esc(label)}</text>` : '') + '</g>';
    }).join('');
    const nodes = shown.map(n => {
      const c = chars.find(x => x.name === n);
      const cls = c && c.role === '主角' ? 'is-lead' : '';
      const label = n.length > 4 ? n.slice(0, 4) + '…' : n;
      return `<g class="rel-node ${cls}"><title>${esc(n)}${c && c.identity ? '：' + esc(c.identity) : ''}</title>`
        + `<circle cx="${pos[n].x.toFixed(1)}" cy="${pos[n].y.toFixed(1)}" r="24"></circle>`
        + `<text x="${pos[n].x.toFixed(1)}" y="${(pos[n].y + 4).toFixed(1)}" text-anchor="middle">${esc(label)}</text></g>`;
    }).join('');
    const hidden = names.length > shown.length ? `<p class="hint">还有 ${names.length - shown.length} 个人物没有画进图里，见下方关系列表。</p>` : '';
    return `<svg class="rel-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="人物关系图">${edges}${nodes}</svg>${hidden}`;
  }

  async function showStoryMap() {
    if (!state.book) return;
    let data;
    try { data = await api(`/api/books/${encodeURIComponent(state.book.name)}/story-map`); }
    catch (e) { toast(e.message, { type: 'error' }); return; }
    const chars = data.characters || [];
    const relations = data.relations || [];
    const timeline = data.timeline || [];

    const charRows = chars.map(c => `<div class="story-char">
        <span class="story-char-role ${c.role === '主角' ? 'is-lead' : ''}">${esc(c.role)}</span>
        <b>${esc(c.name)}</b><span>${esc(c.identity)}</span></div>`).join('');
    const relRows = relations.map(r => `<div class="story-rel-row">
        <b>${esc(r.a)}</b><span class="story-rel-link">↔ ${esc(r.type || '关系')}</span><b>${esc(r.b)}</b>
        <span class="story-rel-meta">${esc([r.trust, r.state, r.chapter].filter(Boolean).join(' · '))}</span></div>`).join('');
    const timelineHtml = timeline.map(t => `<div class="tl-item">
        <span class="tl-dot" aria-hidden="true"></span>
        <div class="tl-card">
          <div class="tl-head"><b>${esc(t.time)}</b><span>${esc([t.chapter, t.place].filter(Boolean).join(' · '))}</span></div>
          <p>${esc(t.event || '（未填写事件）')}</p>
          ${t.people ? `<span class="tl-people">影响人物：${esc(t.people)}</span>` : ''}
        </div>
      </div>`).join('') || `<div class="story-empty">《伏笔与时间线》里还没有填「故事时间线」表。填上故事时间、对应章节和关键事件后，这里会自动排成时间线。</div>`;

    openModal(`<h2>人物关系与故事时间线</h2>
      <p class="modal-lede">数据直接来自《人物状态卡》的「人物关系」表和《伏笔与时间线》的「故事时间线」表；改完档案表格后再点开这里就会更新。</p>
      <div class="story-tabs" role="tablist">
        <button type="button" class="export-scope on" data-story-tab="graph" role="tab">人物关系图（${relations.length}）</button>
        <button type="button" class="export-scope" data-story-tab="timeline" role="tab">故事时间线（${timeline.length}）</button>
      </div>
      <div class="story-panel" id="storyPanelGraph">
        ${storyGraphSvg(data)}
        ${relRows ? `<div class="story-rel-list">${relRows}</div>` : ''}
        ${charRows ? `<div class="story-chars"><p class="export-label">人物</p>${charRows}</div>` : ''}
      </div>
      <div class="story-panel" id="storyPanelTimeline" hidden>
        <div class="tl-list">${timelineHtml}</div>
      </div>
      <div class="modal-actions"><button type="button" class="btn btn-ghost" data-close>关闭</button></div>`, (root) => {
      root.querySelector('.story-tabs').addEventListener('click', (e) => {
        const b = e.target.closest('[data-story-tab]');
        if (!b) return;
        root.querySelectorAll('.story-tabs .export-scope').forEach(x => x.classList.toggle('on', x === b));
        root.querySelector('#storyPanelGraph').hidden = b.dataset.storyTab !== 'graph';
        root.querySelector('#storyPanelTimeline').hidden = b.dataset.storyTab !== 'timeline';
      });
    }, { className: 'modal-card-story', focusFirst: false });
  }

  // ------------------------------------------------------------------
  // 卷章看板 / 候选稿 / 常用指令（M4）
  // ------------------------------------------------------------------
  async function showPlanningBoard() {
    if (!state.book) return;
    let data;
    try { data = await api(`/api/books/${encodeURIComponent(state.book.name)}/planning`); }
    catch (e) { toast(e.message, { type: 'error' }); return; }
    const st = data.stats || {};
    const statsHtml = `
      <div class="board-stats">
        <div class="board-stat"><b>${fmt(st.total_words)}</b><span>总字数</span></div>
        <div class="board-stat"><b>${fmt(st.chapter_count)}</b><span>章节数</span></div>
        <div class="board-stat"><b>${fmt(st.done_chapters)}</b><span>已定稿</span></div>
        <div class="board-stat"><b>${fmt(st.completion)}%</b><span>目标完成度</span></div>
        <div class="board-stat"><b>${fmt(st.today_words)}</b><span>今日新增</span></div>
        <div class="board-stat"><b>${fmt(st.streak_days)}</b><span>连续写作(天)</span></div>
      </div>`;
    function chapterRow(c) {
      const target = c.target_words ? ` / ${fmt(c.target_words)}` : '';
      const beats = (c.beats || '').trim();
      return `<div class="board-ch">
        <div class="board-ch-main">
          <span class="board-ch-num">${pad2(c.num)}</span>
          <b class="board-ch-title">${esc(c.title)}</b>
          <span class="board-ch-meta">${fmt(c.words)}${target} 字 · ${esc(c.status || '草稿')}</span>
          <span class="board-ch-actions">
            <button type="button" class="link-btn" data-open-path="${esc(c.path)}">打开</button>
            <button type="button" class="link-btn" data-outline-path="${esc(c.path)}">出细纲</button>
          </span>
        </div>
        ${(beats || c.hook) ? `<div class="board-ch-beats">${esc(beats)}${c.hook ? ` <span class="board-hook">钩子：${esc(c.hook)}</span>` : ''}</div>` : ''}
      </div>`;
    }
    const volHtml = (data.volumes || []).map(v => `
      <section class="board-vol">
        <div class="board-vol-head">
          <div><b>${esc(v.label)}${v.title ? ' · ' + esc(v.title) : ''}</b><span class="board-vol-status">${esc(v.status || '规划中')}</span></div>
          <span class="board-vol-range">${esc(v.range || '')}</span>
        </div>
        ${v.goal ? `<p class="board-vol-goal">目标：${esc(v.goal)}${v.conflict ? ' · 冲突：' + esc(v.conflict) : ''}</p>` : ''}
        ${(v.chapters || []).length ? v.chapters.map(chapterRow).join('') : '<p class="hint">这一卷还没有对应章节。</p>'}
      </section>`).join('');
    const looseHtml = (data.unassigned || []).length
      ? `<section class="board-vol"><div class="board-vol-head"><b>未归卷章节</b></div>${data.unassigned.map(chapterRow).join('')}</section>`
      : '';
    openModal(`<h2>卷章看板</h2>
      <p class="modal-lede">分卷规划、章节节拍和正文进度放在一起看；点章节「打开」跳到正文，「出细纲」切到出细纲任务。</p>
      ${statsHtml}
      <div class="board-body" id="boardBody">${volHtml || '<p class="hint">还没有分卷规划：可以在《卷章规划》里补一行，或让 AI 出卷纲。</p>'}${looseHtml}</div>
      <div class="modal-actions board-actions">
        <button type="button" class="btn btn-ghost btn-sm" id="boardVolumeBtn">让 AI 出下一卷卷纲</button>
        <span class="modal-grow"></span>
        <button type="button" class="btn btn-ghost" data-close>关闭</button>
      </div>`, (root) => {
      root.querySelector('#boardBody').addEventListener('click', async (e) => {
        const openBtn = e.target.closest('[data-open-path]');
        const outBtn = e.target.closest('[data-outline-path]');
        if (openBtn) { closeModal(); await openDoc(openBtn.dataset.openPath); }
        else if (outBtn) { closeModal(); await openDoc(outBtn.dataset.outlinePath); setAsstKind('outline'); openAssistant(); }
      });
      root.querySelector('#boardVolumeBtn').addEventListener('click', () => {
        closeModal(); setAsstKind('volume'); openAssistant();
        toast('已切到「卷纲」任务：点「让 AI 直接写」或「复制写作包」');
      });
    }, { className: 'modal-card-board' });
  }

  async function useCandidate(cand) {
    if (!state.doc || !state.doc.is_chapter) return;
    const kind = cand.kind || 'polish';
    if (kind === 'continue' || kind === 'polish') { await showDiffPreview(kind, cand.text); return; }
    if (kind === 'rewrite') {
      if (!cand.selection) { toast('这份候选没有记录选中的原文，请重新生成', { type: 'error' }); return; }
      const sel = cand.selection;
      state.rewrite = { path: state.doc.path, text: sel, action: cand.action || 'rewrite' };
      updateRewriteNotice();
      await showRewriteDiffPreview(cand.text, { target: sel });
    }
  }

  async function showCandidates() {
    if (!state.doc || !state.doc.is_chapter) return;
    const path = state.doc.path;
    const q = encodeURIComponent(state.book.name);
    let data;
    try { data = await api(`/api/books/${q}/candidates?path=${encodeURIComponent(path)}`); }
    catch (e) { toast(e.message, { type: 'error' }); return; }
    const items = data.items || [];
    if (!items.length) { toast('这个章节还没有候选稿：在 AI 手记里点「存为候选」即可保存'); return; }
    const rows = items.map((it, i) => `
      <div class="cand-row">
        <div class="cand-meta">
          <b>${esc(it.label || KIND_LABELS[it.kind] || '候选稿')}</b>
          <span>${esc(it.ts || '')} · 约 ${fmt(it.chars || 0)} 字</span>
        </div>
        <div class="cand-actions">
          <button type="button" class="btn btn-primary btn-sm" data-cand-use="${i}">对比并采纳</button>
          <button type="button" class="btn btn-ghost btn-sm" data-cand-del="${i}">删除</button>
        </div>
      </div>`).join('');
    openModal(`<h2>候选稿</h2>
      <p class="modal-lede">同一章可以保存多份 AI 候选稿；「对比并采纳」会打开和原文的逐段对比，可以只挑一部分。</p>
      <div class="cand-list" id="candList">${rows}</div>
      <div class="modal-actions"><button type="button" class="btn btn-ghost" data-close>关闭</button></div>`, (root) => {
      root.querySelector('#candList').addEventListener('click', async (e) => {
        const useBtn = e.target.closest('[data-cand-use]');
        const delBtn = e.target.closest('[data-cand-del]');
        if (delBtn) {
          const it = items[Number(delBtn.dataset.candDel)];
          try {
            await api(`/api/books/${q}/candidates/delete`, { method: 'POST', body: { path, id: it.id } });
            toast('已删除这份候选稿');
            await showCandidates();
          } catch (err) { toast(err.message, { type: 'error' }); }
          return;
        }
        if (!useBtn) return;
        const it = items[Number(useBtn.dataset.candUse)];
        try {
          const full = await api(`/api/books/${q}/candidate?path=${encodeURIComponent(path)}&id=${encodeURIComponent(it.id)}`);
          closeModal();
          await useCandidate(full);
        } catch (err) { toast(err.message, { type: 'error' }); }
      });
    }, { className: 'modal-card-cand' });
  }

  function loadSnippets() {
    try {
      const arr = JSON.parse(localStorage.getItem('mn-snippets') || '[]');
      return Array.isArray(arr) ? arr.filter(x => x && typeof x.text === 'string') : [];
    } catch (e) { return []; }
  }
  function saveSnippets(arr) {
    try { localStorage.setItem('mn-snippets', JSON.stringify(arr.slice(0, 20))); } catch (e) { /* 忽略 */ }
  }
  const TASK_TPL_KINDS = [
    ['outline', '出细纲'], ['continue', '续写'], ['polish', '润色'], ['review', '审稿'],
    ['summary', '章节摘要'], ['archive', '档案变更候选'], ['resume', '续写恢复包'], ['volume', '出卷纲'],
  ];
  function taskKindLabel(kind) {
    const hit = TASK_TPL_KINDS.find(k => k[0] === kind);
    return hit ? hit[1] : kind;
  }
  function loadTaskTemplates() {
    try {
      const arr = JSON.parse(localStorage.getItem('mn-task-templates') || '[]');
      return Array.isArray(arr) ? arr.filter(x => x && typeof x.prompt === 'string' && x.kind) : [];
    } catch (e) { return []; }
  }
  function saveTaskTemplates(arr) {
    try { localStorage.setItem('mn-task-templates', JSON.stringify(arr.slice(0, 20))); } catch (e) { /* 忽略 */ }
  }
  function applyTaskTemplate(tpl) {
    if (!tpl) return;
    if (!state.book) { toast('先打开一本书，再套用任务模板', { type: 'error' }); return; }
    closeModal();
    setAsstKind(tpl.kind);
    const ta = $('#extraNote');
    if (ta) ta.value = tpl.prompt || '';
    openAssistant();
    toast(`已套用模板「${tpl.name}」：任务切到「${taskKindLabel(tpl.kind)}」，固定要求已填好`);
  }

  function showSnippets() {
    const arr = loadSnippets();
    const tpls = loadTaskTemplates();
    const rows = arr.map((s, i) => `
      <div class="snippet-item">
        <div class="snippet-meta"><b>${esc(s.name || '未命名指令')}</b><span>${esc(s.text)}</span></div>
        <div class="snippet-actions">
          <button type="button" class="btn btn-ghost btn-sm" data-snippet-use="${i}">填入</button>
          <button type="button" class="btn btn-ghost btn-sm" data-snippet-del="${i}">删除</button>
        </div>
      </div>`).join('') || '<p class="hint">还没有保存过常用指令。</p>';
    const kindOptions = TASK_TPL_KINDS.map(k => `<option value="${k[0]}">${esc(k[1])}</option>`).join('');
    const tplRows = tpls.map((t, i) => `
      <div class="snippet-item">
        <div class="snippet-meta"><b>${esc(t.name || taskKindLabel(t.kind))} <span class="tpl-kind">${esc(taskKindLabel(t.kind))}</span></b><span>${esc(t.prompt)}</span></div>
        <div class="snippet-actions">
          <button type="button" class="btn btn-ghost btn-sm" data-tpl-use="${i}">套用</button>
          <button type="button" class="btn btn-ghost btn-sm" data-tpl-del="${i}">删除</button>
        </div>
      </div>`).join('') || '<p class="hint">还没有任务模板。选一个任务类型，写下固定要求，就能在任何一个「这次想特别交代的」框里一键套用。</p>';

    openModal(`<h2>指令与任务模板</h2>
      <p class="modal-lede">都存在这台电脑的浏览器里：「常用指令」是一句话要求，随时填进「这次想特别交代的」；「我的任务模板」把「任务类型 + 一段固定提示词」存起来，一键切换任务并填好要求。</p>
      <div class="tpl-section">
        <p class="export-label">常用指令模板</p>
        <div class="snippet-list" id="snippetList">${rows}</div>
        <div class="snippet-form">
          <input id="snippetName" placeholder="起个名字，例如：快节奏">
          <textarea id="snippetText" rows="2" placeholder="指令内容，例如：这一章节奏再快一点，少写环境描写。"></textarea>
          <button type="button" class="btn btn-primary btn-sm" id="snippetAdd">保存为常用指令</button>
        </div>
      </div>
      <div class="tpl-section">
        <p class="export-label">我的任务模板（自定义提示词）</p>
        <div class="snippet-list" id="tplList">${tplRows}</div>
        <div class="snippet-form">
          <input id="tplName" placeholder="模板名，例如：章节收尾钩子强化">
          <select id="tplKind" class="export-select" aria-label="任务类型">${kindOptions}</select>
          <textarea id="tplPrompt" rows="2" placeholder="固定提示词 / 附加要求，例如：结尾一定留一个具体动作的钩子，不要总结，不要旁白点题。"></textarea>
          <button type="button" class="btn btn-primary btn-sm" id="tplAdd">保存为任务模板</button>
        </div>
      </div>
      <div class="modal-actions"><button type="button" class="btn btn-ghost" data-close>关闭</button></div>`, (root) => {
      root.querySelector('#snippetList').addEventListener('click', (e) => {
        const use = e.target.closest('[data-snippet-use]');
        const del = e.target.closest('[data-snippet-del]');
        if (use) {
          const s = arr[Number(use.dataset.snippetUse)];
          const ta = $('#extraNote');
          if (ta) { ta.value = s.text; ta.focus(); }
          closeModal();
          toast('已填进「这次想特别交代的」');
        } else if (del) {
          saveSnippets(arr.filter((_, i) => i !== Number(del.dataset.snippetDel)));
          showSnippets();
        }
      });
      root.querySelector('#snippetAdd').addEventListener('click', () => {
        const name = root.querySelector('#snippetName').value.trim();
        const text = root.querySelector('#snippetText').value.trim();
        if (!text) { toast('先写一点指令内容', { type: 'error' }); return; }
        const next = loadSnippets();
        next.unshift({ name: name || '常用指令', text });
        saveSnippets(next);
        toast('已保存常用指令');
        showSnippets();
      });
      root.querySelector('#tplList').addEventListener('click', (e) => {
        const use = e.target.closest('[data-tpl-use]');
        const del = e.target.closest('[data-tpl-del]');
        if (use) {
          applyTaskTemplate(tpls[Number(use.dataset.tplUse)]);
        } else if (del) {
          saveTaskTemplates(tpls.filter((_, i) => i !== Number(del.dataset.tplDel)));
          showSnippets();
        }
      });
      root.querySelector('#tplAdd').addEventListener('click', () => {
        const name = root.querySelector('#tplName').value.trim();
        const kind = root.querySelector('#tplKind').value;
        const prompt = root.querySelector('#tplPrompt').value.trim();
        if (!prompt) { toast('先写下这个模板要带上的固定提示词', { type: 'error' }); return; }
        const next = loadTaskTemplates();
        next.unshift({ name: name || taskKindLabel(kind), kind, prompt });
        saveTaskTemplates(next);
        toast('已保存任务模板');
        showSnippets();
      });
    }, { className: 'modal-card-snippet' });
  }

  // ------------------------------------------------------------------
  // 使用说明 / 退出
  // ------------------------------------------------------------------
  // ------------------------------------------------------------------
  // 全文搜索与替换（M5）
  // ------------------------------------------------------------------
  function highlightSnippet(snippet, query) {
    const s = String(snippet || '');
    const q = String(query || '');
    if (!q) return esc(s);
    let out = '', i = 0;
    const lower = s.toLowerCase(), ql = q.toLowerCase();
    while (i <= s.length) {
      const pos = lower.indexOf(ql, i);
      if (pos < 0) { out += esc(s.slice(i)); break; }
      out += esc(s.slice(i, pos)) + '<mark>' + esc(s.slice(pos, pos + q.length)) + '</mark>';
      i = pos + q.length;
    }
    return out;
  }

  async function jumpToSearchHit(match, query) {
    closeModal();
    await openDoc(match.path);
    if (!state.doc) return;
    if (state.doc.is_chapter) {
      const ed = $('#editor');
      const val = ed.value || '';
      const pos = val.toLowerCase().indexOf(String(query || '').toLowerCase());
      if (pos >= 0) {
        ed.focus();
        ed.setSelectionRange(pos, pos + query.length);
        const linesBefore = val.slice(0, pos).split('\n').length;
        const lh = parseFloat(getComputedStyle(ed).lineHeight) || 28;
        ed.scrollTop = Math.max(0, (linesBefore - 6) * lh);
        showSelectionSlip();
        toast(`已定位到第 ${match.line} 行`);
        return;
      }
    }
    toast(`已打开「${match.title}」，可在页面里用浏览器查找继续定位`);
  }

  async function showSearchModal(prefill = '') {
    if (!state.book) return;
    const qbook = encodeURIComponent(state.book.name);
    let scope = 'all';
    let lastResult = null;

    openModal(`<h2>全文搜索与替换</h2>
      <p class="modal-lede">在《${esc(state.book.title)}》的正文和档案里查找文字；点结果会直接跳到对应章节并选中关键词。勾选「同时替换」后，可以只替换某一条命中（可撤销），也可以全部替换。</p>
      <div class="search-bar">
        <input id="searchInput" class="bk-note" maxlength="100" placeholder="输入要查找的词…（不区分英文大小写）" value="${esc(prefill)}">
        <button type="button" class="btn btn-primary" id="searchGoBtn"><svg class="icon"><use href="#i-search"/></svg>搜索</button>
      </div>
      <div class="search-opts">
        <div class="export-scopes" id="searchScopes">
          <button type="button" class="export-scope on" data-sscope="all">全部（正文 + 档案）</button>
          <button type="button" class="export-scope" data-sscope="chapters">仅正文</button>
        </div>
        <label class="search-replace-toggle"><input type="checkbox" id="searchReplaceOn"> 同时替换</label>
      </div>
      <div class="search-replace-row" id="searchReplaceRow" hidden>
        <input id="searchReplaceText" class="bk-note" placeholder="替换为…（留空表示删除）">
        <button type="button" class="btn btn-soft" id="searchReplaceAll">全部替换</button>
      </div>
      <p class="search-meta" id="searchMeta">输入关键词后按回车开始搜索。</p>
      <div class="search-results" id="searchResults"></div>
      <div class="modal-actions"><button type="button" class="btn btn-ghost" data-close>关闭</button></div>`, (root) => {
      const input = root.querySelector('#searchInput');
      const metaEl = root.querySelector('#searchMeta');
      const resultsEl = root.querySelector('#searchResults');

      const doSearch = async () => {
        const q = input.value.trim();
        lastResult = null;
        if (!q) { metaEl.textContent = '请输入要查找的词'; resultsEl.innerHTML = ''; return; }
        metaEl.textContent = '正在搜索…';
        resultsEl.innerHTML = '';
        try {
          const res = await api(`/api/books/${qbook}/search?q=${encodeURIComponent(q)}&scope=${scope}`);
          lastResult = res;
          const lines = res.matches.length;
          metaEl.textContent = res.total
            ? `找到 ${res.total} 处，分布在 ${lines} 行${res.truncated ? `（结果较多，只显示前 ${lines} 行）` : ''}`
            : '没有找到匹配的内容';
          resultsEl.innerHTML = res.matches.map((m, i) => `
            <div class="search-hit-row">
              <button type="button" class="search-hit" data-idx="${i}">
                <span class="search-hit-head"><b>${esc(m.title)}</b><span>第 ${m.line} 行${m.count > 1 ? ' · ' + m.count + ' 处' : ''}${m.kind === 'doc' ? ' · 档案' : ''}</span></span>
                <span class="search-hit-text">${highlightSnippet(m.snippet, q)}</span>
              </button>
              <button type="button" class="btn btn-ghost btn-sm search-hit-replace" data-replace-idx="${i}" title="只替换这一处（可撤销）">替换这一处</button>
            </div>`).join('');
          resultsEl.classList.toggle('replace-on', !!root.querySelector('#searchReplaceOn').checked);
        } catch (e) {
          metaEl.textContent = e.message;
        }
      };

      const replaceOneHit = async (m) => {
        const q = input.value.trim();
        const rep = root.querySelector('#searchReplaceText').value;
        if (!q || !m) return;
        if (state.doc && state.dirty) { const ok = await saveNow(); if (!ok) return; }
        try {
          const out = await api(`/api/books/${qbook}/replace-one`, {
            method: 'POST',
            body: { query: q, replacement: rep, path: m.path, line: m.line, col: m.col },
          });
          const res = out.result;
          if (out.book) state.book = out.book;
          state.sectionCache = new Map();
          state.lastApply = { path: res.path, prev_text: res.prev_text, version: res.version };
          if (state.doc && state.doc.path === res.path) {
            const keepTop = $('#paperWrap') ? $('#paperWrap').scrollTop : 0;
            state.doc = res.doc; state.dirty = false;
            showDocContent(state.doc);
            if ($('#paperWrap')) $('#paperWrap').scrollTop = keepTop;
            updateDocHeader(); updateWordStatus(); setSaveState('saved');
          }
          renderNav(); updateAssistantState();
          toast('已替换这一处', { action: { label: '撤销', onClick: () => undoLastApply() }, duration: 10000 });
          await doSearch();
        } catch (e) { toast(e.message, { type: 'error' }); }
      };

      root.querySelector('#searchGoBtn').addEventListener('click', doSearch);
      input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); doSearch(); } });
      root.querySelector('#searchScopes').addEventListener('click', (e) => {
        const b = e.target.closest('[data-sscope]');
        if (!b) return;
        scope = b.dataset.sscope;
        root.querySelectorAll('#searchScopes .export-scope').forEach(x => x.classList.toggle('on', x === b));
        if (input.value.trim()) doSearch();
      });
      root.querySelector('#searchReplaceOn').addEventListener('change', (e) => {
        root.querySelector('#searchReplaceRow').hidden = !e.target.checked;
        resultsEl.classList.toggle('replace-on', e.target.checked);
      });
      resultsEl.addEventListener('click', async (e) => {
        const repBtn = e.target.closest('[data-replace-idx]');
        if (repBtn) {
          if (!lastResult) return;
          const m = lastResult.matches[Number(repBtn.dataset.replaceIdx)];
          if (m) await replaceOneHit(m);
          return;
        }
        const hit = e.target.closest('.search-hit');
        if (!hit || !lastResult) return;
        const m = lastResult.matches[Number(hit.dataset.idx)];
        if (m) jumpToSearchHit(m, lastResult.query);
      });
      root.querySelector('#searchReplaceAll').addEventListener('click', async () => {
        const q = input.value.trim();
        const rep = root.querySelector('#searchReplaceText').value;
        if (!q) { toast('请先输入要查找的词', { type: 'error' }); return; }
        let res = lastResult && lastResult.query === q && lastResult.scope === scope ? lastResult : null;
        if (!res) {
          try { res = await api(`/api/books/${qbook}/search?q=${encodeURIComponent(q)}&scope=${scope}`); }
          catch (e) { toast(e.message, { type: 'error' }); return; }
        }
        if (!res.total) { toast('没有找到可替换的内容'); return; }
        const ok = window.confirm(`会把《${state.book.title}》里 ${res.total} 处「${q}」全部替换为「${rep || '（空）'}」。替换前会自动留历史快照，确定继续吗？`);
        if (!ok) return;
        try {
          const out = await api(`/api/books/${qbook}/replace`, { method: 'POST', body: { query: q, replacement: rep, scope } });
          toast(`已替换 ${out.result.replaced} 处`);
          const curPath = state.doc ? state.doc.path : null;
          const fresh = await api('/api/books/' + qbook);
          state.book = fresh.book;
          renderNav();
          if (curPath) await openDoc(curPath);
          await doSearch();
        } catch (e) { toast(e.message, { type: 'error' }); }
      });
      input.addEventListener('keyup', (e) => { if (e.key === 'Escape') closeModal(); });
      if (prefill) doSearch();
    }, { className: 'modal-card-search' });
  }

  // ------------------------------------------------------------------
  // 整库备份与恢复（M5）
  // ------------------------------------------------------------------
  function bkSize(n) {
    const v = Number(n || 0);
    if (v >= 1024 * 1024) return (v / 1024 / 1024).toFixed(1) + ' MB';
    if (v >= 1024) return Math.round(v / 1024) + ' KB';
    return v + ' B';
  }

  async function showBackups(msg) {
    if (state.doc && state.dirty) await saveNow();
    let data;
    try { data = await api('/api/backup'); }
    catch (e) { toast(e.message, { type: 'error' }); return; }
    const items = data.items || [];
    const rows = items.map(it => `
      <div class="bk-row" data-name="${esc(it.name)}">
        <div class="bk-main">
          <b>${esc(it.name)}</b>
          <span>${esc(it.created_at)} · ${fmt(it.book_count)} 本 · ${fmt(it.file_count)} 个文件 · ${bkSize(it.size)}${it.note ? ' · ' + esc(it.note) : ''}</span>
        </div>
        <div class="bk-actions">
          <button type="button" class="link-btn" data-bk-verify>校验</button>
          <button type="button" class="link-btn" data-bk-download>下载</button>
          <button type="button" class="link-btn" data-bk-restore>恢复</button>
          <button type="button" class="link-btn is-danger" data-bk-delete>删除</button>
        </div>
      </div>`).join('');

    openModal(`<h2>备份与恢复</h2>
      <p class="modal-lede">整库备份会把「我的书架」里的所有作品打成一个 zip，存在本地的「整库备份」文件夹。换电脑时把 zip 拷过去，在这里上传恢复，就能接着写。</p>
      <p class="hint bk-auto-hint">每日自动备份：已开启（每天第一次打开墨案时自动备份一次，自动备份只保留最近 7 份）</p>
      <div class="bk-new">
        <input id="bkNote" class="bk-note" maxlength="60" placeholder="给这次备份写个备注（可不填）">
        <button type="button" class="btn btn-primary" id="bkCreateBtn"><svg class="icon"><use href="#i-folder"/></svg>立即备份整库</button>
      </div>
      ${msg ? `<p class="bk-msg">${esc(msg)}</p>` : ''}
      <div class="bk-list">${rows || '<p class="hint">还没有整库备份，点上面「立即备份整库」创建第一份。</p>'}</div>
      <div class="bk-upload">
        <p class="export-label">从备份文件恢复（新电脑或换目录时用）</p>
        <div class="bk-upload-row">
          <input type="file" id="bkFile" accept=".zip,application/zip">
          <select id="bkConflict" class="export-select">
            <option value="overwrite">同名作品：覆盖（旧稿先移到回收站）</option>
            <option value="skip">同名作品：跳过，保留现有</option>
          </select>
          <button type="button" class="btn btn-soft" id="bkUploadBtn">上传并恢复</button>
        </div>
      </div>
      <div class="modal-actions"><button type="button" class="btn btn-ghost" data-close>关闭</button></div>`, (root) => {
      const conflictOf = () => (root.querySelector('#bkConflict') || {}).value || 'overwrite';

      root.querySelector('#bkCreateBtn').addEventListener('click', async () => {
        const note = (root.querySelector('#bkNote').value || '').trim();
        const btn = root.querySelector('#bkCreateBtn');
        btn.disabled = true; btn.textContent = '正在备份…';
        try {
          const res = await api('/api/backup', { method: 'POST', body: { note } });
          toast('已创建整库备份：' + res.backup.name);
          await showBackups(`已创建备份 ${res.backup.name}（${res.backup.book_count} 本，${bkSize(res.backup.size)}）`);
        } catch (e) {
          toast(e.message, { type: 'error' });
          btn.disabled = false; btn.textContent = '立即备份整库';
        }
      });

      root.querySelector('.bk-list').addEventListener('click', async (e) => {
        const row = e.target.closest('.bk-row');
        if (!row) return;
        const name = row.dataset.name;
        if (e.target.closest('[data-bk-verify]')) {
          try {
            const r = await api('/api/backup/verify', { method: 'POST', body: { name } });
            toast(r.ok ? `校验通过：${r.file_count} 个文件全部一致` : ('校验失败：' + (r.errors[0] || '未知原因')), { type: r.ok ? '' : 'error' });
          } catch (err) { toast(err.message, { type: 'error' }); }
          return;
        }
        if (e.target.closest('[data-bk-download]')) {
          const a = document.createElement('a');
          a.href = '/api/backup/download?name=' + encodeURIComponent(name);
          a.download = ''; a.style.display = 'none';
          document.body.appendChild(a); a.click(); a.remove();
          return;
        }
        if (e.target.closest('[data-bk-delete]')) {
          const ok = window.confirm(`要删除备份「${name}」吗？这只会删掉这份 zip 备份，不会动书架里的作品。`);
          if (!ok) return;
          try {
            await api('/api/backup/delete', { method: 'POST', body: { name } });
            toast('已删除这份备份');
            await showBackups();
          } catch (err) { toast(err.message, { type: 'error' }); }
          return;
        }
        if (e.target.closest('[data-bk-restore]')) {
          const conflict = conflictOf();
          const tip = conflict === 'overwrite'
            ? '同名作品会先用备份里的版本覆盖，原来的稿子会移进「回收站」。'
            : '同名作品会保留现在书架上的版本，只恢复备份里有但书架上没有的作品。';
          openModal(`<h2>从这份备份恢复？</h2>
            <p class="modal-text">备份：<b>${esc(name)}</b><br>${esc(tip)}<br>恢复前会自动校验备份完整性。</p>
            <div class="modal-actions">
              <button type="button" class="btn btn-ghost" id="bkRestoreCancel">再想想</button>
              <button type="button" class="btn btn-primary" id="bkRestoreConfirm">开始恢复</button>
            </div>`, (r2) => {
            r2.querySelector('#bkRestoreCancel').addEventListener('click', () => showBackups());
            r2.querySelector('#bkRestoreConfirm').addEventListener('click', async () => {
              try {
                const res = await api('/api/backup/restore', { method: 'POST', body: { name, on_conflict: conflict } });
                const rr = res.result;
                await refreshBootstrap(); renderShelf();
                toast(`已恢复 ${rr.restored.length} 本${rr.skipped.length ? `，跳过 ${rr.skipped.length} 本同名作品` : ''}`);
                await showBackups(`恢复完成：${rr.restored.join('、') || '没有恢复任何作品'}${rr.skipped.length ? '；跳过：' + rr.skipped.join('、') : ''}`);
              } catch (err) { toast(err.message, { type: 'error' }); }
            });
          }, { className: 'modal-card-backup' });
        }
      });

      root.querySelector('#bkUploadBtn').addEventListener('click', async () => {
        const fileEl = root.querySelector('#bkFile');
        const file = fileEl && fileEl.files && fileEl.files[0];
        if (!file) { toast('请先选择一个 zip 备份文件', { type: 'error' }); return; }
        const btn = root.querySelector('#bkUploadBtn');
        btn.disabled = true; btn.textContent = '正在校验并恢复…';
        try {
          const buf = await file.arrayBuffer();
          const res = await fetch('/api/backup/restore?on_conflict=' + encodeURIComponent(conflictOf()), {
            method: 'POST',
            headers: { 'Content-Type': 'application/zip', 'X-Backup-Name': encodeURIComponent(file.name) },
            body: buf,
          });
          const data = await res.json().catch(() => null);
          if (!res.ok) throw new Error((data && data.error) || `恢复失败（${res.status}）`);
          const rr = data.result;
          await refreshBootstrap(); renderShelf();
          toast(`已从备份恢复 ${rr.restored.length} 本作品`);
          await showBackups(`恢复完成：${rr.restored.join('、') || '没有恢复任何作品'}${rr.skipped.length ? '；跳过：' + rr.skipped.join('、') : ''}`);
        } catch (err) {
          toast(err.message || '恢复失败', { type: 'error' });
          btn.disabled = false; btn.textContent = '上传并恢复';
        }
      });
    }, { className: 'modal-card-backup', focusFirst: false });
  }

  // ------------------------------------------------------------------
  // 从一句话灵感开始：灵感模式 → 策划模式 → 写入新书模板（M6）
  // ------------------------------------------------------------------
  async function streamIdeaRequest(body, onEvent) {
    const res = await fetch('/api/idea/stream', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
    if (!res.ok) {
      let data = null;
      try { data = await res.json(); } catch (e) { /* 忽略 */ }
      throw new Error((data && data.error) || `生成失败（${res.status}）`);
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder('utf-8');
    let buf = '', final = null;
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, idx).trim();
        buf = buf.slice(idx + 1);
        if (!line) continue;
        let ev;
        try { ev = JSON.parse(line); } catch (e) { continue; }
        if (ev.type === 'error') throw new Error(ev.message || 'AI 生成失败');
        if (ev.type === 'done') { final = ev; continue; }
        if (onEvent) onEvent(ev);
      }
    }
    return final;
  }

  function showIdeaModal() {
    openModal(`<h2>从一句话灵感开始</h2>
      <p class="modal-lede">写下一句想法：先让 AI 出「灵感方向」，满意后再展开成「策划案」，最后一键写进新书模板。没有可用 AI 时也可以复制写作包去网页 AI。</p>
      <div class="idea-grid">
        <div><label class="field-label" for="ideaTitle">书名（可留空，之后可改）</label><input id="ideaTitle" class="bk-note" maxlength="40" placeholder="例如：雾港来信"></div>
        <div><label class="field-label" for="ideaGenre">题材</label><input id="ideaGenre" class="bk-note" maxlength="20" placeholder="例如：悬疑 / 都市 / 玄幻"></div>
      </div>
      <label class="field-label" for="ideaText">一句话灵感</label>
      <textarea id="ideaText" class="bk-note idea-text" rows="2" maxlength="2000" placeholder="例如：海边小城的旧邮差，收到一封寄给十年前的自己的信。"></textarea>
      <label class="field-label" for="ideaExtra">补充要求（可不填）</label>
      <input id="ideaExtra" class="bk-note" maxlength="500" placeholder="例如：主角是女性；不要系统流；想要轻松一点">
      <div class="idea-actions">
        <button type="button" class="btn btn-soft btn-sm" id="ideaRunIns"><svg class="icon"><use href="#i-spark"/></svg>① 生成灵感方向</button>
        <button type="button" class="link-btn" id="ideaCopyIns">复制灵感写作包</button>
        <span class="modal-grow"></span>
        <button type="button" class="btn btn-soft btn-sm" id="ideaRunPlan"><svg class="icon"><use href="#i-spark"/></svg>② 展开成策划案</button>
        <button type="button" class="link-btn" id="ideaCopyPlan">复制策划写作包</button>
      </div>
      <p class="idea-status" id="ideaStatus">AI 会使用「AI 设置」里选好的来源；没有可用 AI 时用「复制写作包」去网页 AI 粘贴发送。</p>
      <details class="idea-think" id="ideaThinkBox" hidden>
        <summary>思考摘要（只显示模型公开返回的推理内容）</summary>
        <pre class="idea-think-text" id="ideaThink"></pre>
      </details>
      <label class="field-label" for="ideaResult">灵感方向 / 策划案（可以先改再建书）</label>
      <textarea id="ideaResult" class="bk-note idea-result" rows="9" placeholder="这里会显示 AI 生成的灵感方向或策划案，你也可以直接粘贴自己写好的内容。"></textarea>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost" data-close>取消</button>
        <button type="button" class="btn btn-primary" id="ideaCreateBtn"><svg class="icon"><use href="#i-plus"/></svg>用这份内容新建一本书</button>
      </div>`, (root) => {
      const statusEl = root.querySelector('#ideaStatus');
      const resultEl = root.querySelector('#ideaResult');
      let busy = false;

      const readForm = () => ({
        title: root.querySelector('#ideaTitle').value.trim(),
        genre: root.querySelector('#ideaGenre').value.trim(),
        idea: root.querySelector('#ideaText').value.trim(),
        extra: root.querySelector('#ideaExtra').value.trim(),
      });

      const ideaForKind = (kind) => {
        const f = readForm();
        const base = f.idea || '（见上方已生成的灵感方向）';
        if (kind === 'planning' && resultEl.value.trim()) {
          return base + '\n\n【已确认的灵感方向】\n' + resultEl.value.trim();
        }
        return base;
      };

      const setBusy = (on, text) => {
        busy = on;
        ['#ideaRunIns', '#ideaRunPlan', '#ideaCopyIns', '#ideaCopyPlan', '#ideaCreateBtn'].forEach(sel => {
          const b = root.querySelector(sel); if (b) b.disabled = on;
        });
        if (text) statusEl.textContent = text;
      };

      const runIdea = async (kind) => {
        if (busy) return;
        const f = readForm();
        const idea = ideaForKind(kind);
        if (!f.idea && !resultEl.value.trim()) { toast('先写下一句话灵感', { type: 'error' }); return; }
        const thinkBox = root.querySelector('#ideaThinkBox');
        const thinkEl = root.querySelector('#ideaThink');
        const label = kind === 'inspiration' ? '灵感方向' : '策划案';
        const startedAt = Date.now();
        let baseStatus = `正在生成${label}…`;
        let live = '', liveThink = '';
        const paintStatus = () => {
          const sec = Math.round((Date.now() - startedAt) / 1000);
          statusEl.textContent = `${baseStatus}（已用 ${sec} 秒）`;
        };
        setBusy(true);
        paintStatus();
        const tick = setInterval(paintStatus, 1000);
        resultEl.value = '';
        if (thinkBox) thinkBox.hidden = true;
        if (thinkEl) thinkEl.textContent = '';
        try {
          const final = await streamIdeaRequest(
            { kind, idea, title: f.title, genre: f.genre, extra: f.extra },
            (ev) => {
              if (ev.type === 'status') {
                if (ev.message) { baseStatus = ev.message; paintStatus(); }
              } else if (ev.type === 'thinking') {
                const delta = ev.delta || ev.text || '';
                if (!delta) return;
                liveThink += delta;
                if (thinkEl) thinkEl.textContent = liveThink;
                if (thinkBox) thinkBox.hidden = false;
                if (thinkEl) thinkEl.scrollTop = thinkEl.scrollHeight;
              } else if (ev.type === 'output') {
                const delta = ev.delta || ev.text || '';
                if (!delta) return;
                live += delta;
                resultEl.value = live;
                resultEl.scrollTop = resultEl.scrollHeight;
                baseStatus = `正在生成${label}…`;
                paintStatus();
              } else if (ev.type === 'usage') {
                const tok = ev.usage && (ev.usage.total_tokens || ev.usage.completion_tokens);
                if (tok) baseStatus = `正在生成${label}… 已收到 ${tok} tokens`;
              }
            },
          );
          clearInterval(tick);
          const text = (final && final.text) ? final.text : live;
          const think = (final && final.thinking) ? final.thinking : liveThink;
          if (think && thinkEl) { thinkEl.textContent = think; if (thinkBox) thinkBox.hidden = false; }
          resultEl.value = (text || '').trim();
          if (!(text || '').trim()) throw new Error('AI 没有返回正文内容，请检查模型名称或服务商是否支持流式对话。');
          const sec = Math.max(1, Math.round((Date.now() - startedAt) / 1000));
          statusEl.textContent = kind === 'inspiration'
            ? `灵感方向生成完成（${resultEl.value.length} 字，用时 ${sec} 秒）。满意就点「② 展开成策划案」，不满意可以再生成一次。`
            : `策划案生成完成（${resultEl.value.length} 字，用时 ${sec} 秒）。可以直接修改，然后点右下角「用这份内容新建一本书」。`;
          setBusy(false);
        } catch (e) {
          clearInterval(tick);
          statusEl.textContent = '生成失败：' + (e.message || '未知原因');
          setBusy(false);
          toast(e.message || '生成失败', { type: 'error' });
        }
      };

      const copyIdeaPack = async (kind) => {
        const f = readForm();
        if (!f.idea && !resultEl.value.trim()) { toast('先写下一句话灵感', { type: 'error' }); return; }
        try {
          const res = await api('/api/idea/pack', {
            method: 'POST',
            body: { kind, idea: ideaForKind(kind), title: f.title, genre: f.genre, extra: f.extra },
          });
          await copyText(res.pack);
          toast(`已复制${kind === 'inspiration' ? '灵感' : '策划'}写作包，去网页 AI 粘贴发送，再把回复贴进下面的框`);
          statusEl.textContent = '写作包已复制。把回复粘贴到下面的大框里，需要的话先改一改，再新建书。';
        } catch (e) { toast(e.message, { type: 'error' }); }
      };

      root.querySelector('#ideaRunIns').addEventListener('click', () => runIdea('inspiration'));
      root.querySelector('#ideaRunPlan').addEventListener('click', () => runIdea('planning'));
      root.querySelector('#ideaCopyIns').addEventListener('click', () => copyIdeaPack('inspiration'));
      root.querySelector('#ideaCopyPlan').addEventListener('click', () => copyIdeaPack('planning'));

      root.querySelector('#ideaCreateBtn').addEventListener('click', async () => {
        if (busy) return;
        const f = readForm();
        const plan = resultEl.value.trim();
        if (!f.title) { toast('请先给新书起个名字（上面第一栏）', { type: 'error' }); root.querySelector('#ideaTitle').focus(); return; }
        if (!plan) { toast('还没有灵感方向或策划案：先生成、或者直接写进下面的大框', { type: 'error' }); root.querySelector('#ideaResult').focus(); return; }
        try {
          const res = await api('/api/books/from-plan', {
            method: 'POST',
            body: { title: f.title, genre: f.genre, idea: f.idea, plan, target_words: 3000 },
          });
          closeModal();
          await refreshBootstrap();
          renderShelf();
          toast(`已创建新书《${res.book.title}》，策划案已写进《总纲与世界观》`);
          await openBook(res.book.name);
        } catch (e) { toast(e.message, { type: 'error' }); }
      });
    }, { className: 'modal-card-idea', focusFirst: false });
  }

  // ------------------------------------------------------------------
  // 回收站（v0.9 产品化）
  // ------------------------------------------------------------------
  async function showTrash(msg) {
    let data;
    try { data = await api('/api/trash'); }
    catch (e) { toast(e.message, { type: 'error' }); return; }
    const items = data.items || [];
    const rows = items.map(it => `
      <div class="trash-row" data-name="${esc(it.name)}">
        <div class="trash-main">
          <b>${esc(it.title)}</b>
          <span>删除于 ${esc(it.deleted_text)} · ${fmt(it.chapter_count)} 章 · ${fmt(it.words)} 字</span>
        </div>
        <div class="trash-actions"><button type="button" class="btn btn-ghost btn-sm" data-trash-restore>恢复</button></div>
      </div>`).join('');
    openModal(`<h2>回收站</h2>
      <p class="modal-lede">删除的作品会先放进这里，可以随时恢复到书架；清空回收站之后就不能找回了。</p>
      ${msg ? `<p class="bk-msg">${esc(msg)}</p>` : ''}
      <div class="trash-list">${rows || '<p class="hint">回收站是空的，没有需要找回的作品。</p>'}</div>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost btn-sm" id="trashEmptyBtn" ${items.length ? '' : 'disabled'}>清空回收站</button>
        <span class="modal-grow"></span>
        <button type="button" class="btn btn-ghost" data-close>关闭</button>
      </div>`, (root) => {
      root.querySelector('.trash-list').addEventListener('click', async (e) => {
        const btn = e.target.closest('[data-trash-restore]');
        if (!btn) return;
        const row = btn.closest('.trash-row');
        btn.disabled = true;
        try {
          const res = await api('/api/trash/restore', { method: 'POST', body: { name: row.dataset.name } });
          await refreshBootstrap();
          if (state.view === 'shelf') renderShelf();
          toast(`已把《${res.result.book}》恢复到书架`);
          await showTrash();
        } catch (err) { toast(err.message, { type: 'error' }); btn.disabled = false; }
      });
      root.querySelector('#trashEmptyBtn').addEventListener('click', async () => {
        const ok = window.confirm('清空回收站后这些作品就找不回来了，确定清空吗？');
        if (!ok) return;
        try {
          const res = await api('/api/trash/empty', { method: 'POST', body: {} });
          toast(`已清空回收站（删除 ${res.result.removed} 项）`);
          await showTrash();
        } catch (err) { toast(err.message, { type: 'error' }); }
      });
    }, { className: 'modal-card-trash', focusFirst: false });
  }

  // ------------------------------------------------------------------
  // 首次启动引导 / 示例项目 / 诊断工具（M5）
  // ------------------------------------------------------------------
  function showOnboarding() {
    try { localStorage.setItem('mn-onboarded', '1'); } catch (e) {}
    openModal(`<div class="onboard">
      <p class="eyebrow">欢迎使用墨案 · 本地 AI 长篇写作台</p>
      <h2>三步把第一本书写起来</h2>
      <p class="modal-lede">这里是一个完全本地的小说写作台：稿子是普通 Markdown 文件，都在这台电脑里；AI 只是助手，任何改动都要你点头才会写进稿子，还能随时看历史版本。</p>
      <ol class="onboard-steps">
        <li><b>建一本书</b>：点「新建一本书」，填书名、题材和一句想法，系统会自动备好总纲、人物卡、伏笔账本、当前进度、写作规则和卷章规划。</li>
        <li><b>边写边用助手</b>：中间写正文，右边选任务：复制写作包去网页 AI，或在「AI 设置」里接本机 CLI / 自己的 API。AI 的结果先预览、逐段采纳，不满意可以恢复历史。</li>
        <li><b>导出成品、备份整库</b>：书稿页右上角「导出」可以导出 TXT / Markdown / Word / EPUB / 打印 PDF；书架上的「备份与恢复」把整个书架打成 zip，换电脑也能接着写。</li>
      </ol>
      <div class="onboard-actions">
        <button type="button" class="btn btn-ghost" id="onboardSampleBtn"><svg class="icon"><use href="#i-book"/></svg>先看示例项目</button>
        <button type="button" class="btn btn-ghost" id="onboardDiagBtn">运行诊断</button>
        <button type="button" class="btn btn-primary" id="onboardNewBtn"><svg class="icon"><use href="#i-plus"/></svg>新建一本书</button>
      </div>
      <p class="hint onboard-dismiss"><button type="button" class="link-btn" data-close>知道了，先随便看看</button></p>
    </div>`, (root) => {
      root.querySelector('#onboardSampleBtn').addEventListener('click', createSampleBook);
      root.querySelector('#onboardDiagBtn').addEventListener('click', showDiagnostics);
      root.querySelector('#onboardNewBtn').addEventListener('click', () => { closeModal(); showNewBookModal(); });
    }, { className: 'modal-card-onboard', focusFirst: false });
  }

  async function createSampleBook() {
    try {
      const res = await api('/api/sample', { method: 'POST' });
      closeModal();
      await refreshBootstrap();
      renderShelf();
      toast('示例项目已放上书架，正在打开…');
      await openBook(res.book.name);
    } catch (e) { toast(e.message, { type: 'error' }); }
  }

  function _maskPath(text) {
    return String(text || '')
      .replace(/\/Users\/[^\/\s]+/g, '~')
      .replace(/[A-Za-z]:\\Users\\[^\\\s]+/g, '~')
      .replace(/\/home\/[^\/\s]+/g, '~');
  }

  async function buildFeedbackPayload(text) {
    let diag = null;
    try { diag = await api('/api/diagnostics'); } catch (e) { /* 忽略，仍然可以复制文字 */ }
    const lines = ['【墨案 · 问题反馈】', '', '问题描述：', text, ''];
    if (diag) {
      lines.push(`版本：${diag.app} v${diag.version}`);
      lines.push(`系统：${_maskPath(diag.platform)} · Python ${diag.python}`);
      const failed = (diag.checks || []).filter(c => !c.ok);
      lines.push(`诊断：${(diag.checks || []).length - failed.length}/${(diag.checks || []).length} 项通过` + (failed.length ? '；未通过：' + failed.map(c => c.name).join('、') : ''));
      lines.push('检查明细：');
      for (const c of (diag.checks || [])) {
        lines.push(`- [${c.ok ? '通过' : '失败'}] ${c.name}${c.ok ? '' : '：' + _maskPath(c.detail)}`);
      }
    } else {
      lines.push(`版本：v${(state.ai && state.ai.version) || ''}`);
    }
    lines.push('', '（以上为自动附带信息，不含密钥与书稿正文。）');
    return lines.join('\n');
  }

  /** 问题反馈：独立弹窗，可叠在其它弹窗（如 AI 设置出错时）上面，不丢失当前表单内容。 */
  async function showFeedback(prefill) {
    const prefillText = typeof prefill === 'string' ? prefill : '';
    const dlg = $('#feedbackModal');
    const card = $('#feedbackCard');
    if (!dlg || !card) return;
    card.innerHTML = `<h2>问题反馈</h2>
      <p class="modal-lede">把遇到的问题或想要的功能写下来，点「复制反馈内容」；复制的内容会自动附带版本、系统与诊断摘要——<b>不会包含 API Key 和书稿正文</b>。</p>
      <label class="field-label" for="feedbackText">问题或建议</label>
      <textarea id="feedbackText" class="bk-note idea-result" rows="5" placeholder="例如：点「续写」后一直显示等待模型响应；或者：希望增加每日字数目标。"></textarea>
      <p class="idea-status" id="feedbackStatus">反馈内容会复制到剪贴板，你可以粘贴发给作者（邮箱 / 用户群 / 反馈表单）。</p>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost" data-close>关闭</button>
        <button type="button" class="btn btn-primary" id="feedbackCopyBtn"><svg class="icon"><use href="#i-copy"/></svg>复制反馈内容</button>
      </div>`;
    const textEl = card.querySelector('#feedbackText');
    const statusEl = card.querySelector('#feedbackStatus');
    textEl.value = prefillText;
    card.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', () => dlg.close()));
    card.querySelector('#feedbackCopyBtn').addEventListener('click', async () => {
      const text = (textEl.value || '').trim();
      if (!text) { toast('先写一点问题描述', { type: 'error' }); textEl.focus(); return; }
      const payload = await buildFeedbackPayload(text);
      const ok = await copyText(payload);
      if (ok) {
        statusEl.textContent = '已复制反馈内容，粘贴发给作者即可。';
        toast('已复制反馈内容');
      } else {
        textEl.value = payload;
        textEl.focus();
        textEl.setSelectionRange(0, payload.length);
        statusEl.textContent = '没能自动复制，已把反馈内容填进上面的文本框，请手动全选复制。';
        toast('请手动全选复制', { type: 'error' });
      }
    });
    if (!dlg.dataset.bound) {
      dlg.dataset.bound = '1';
      dlg.addEventListener('click', (ev) => { if (ev.target === dlg) dlg.close(); });
    }
    if (!dlg.open) dlg.showModal();
    if (prefillText) {
      setTimeout(() => {
        if (!textEl.isConnected) return;
        textEl.focus();
        textEl.setSelectionRange(textEl.value.length, textEl.value.length);
      }, 30);
    }
  }

  /** 用系统默认浏览器打开外链（打包版走本地接口；浏览器直跑则回退 window.open）。 */
  async function openExternalUrl(url) {
    if (!url) return;
    try { await api('/api/open-url', { method: 'POST', body: { url } }); return; }
    catch (e) { /* 回退到浏览器打开 */ }
    try {
      const w = window.open(url, '_blank', 'noopener');
      if (!w) toast('浏览器拦截了新窗口，可以点「复制下载地址」手动打开', { type: 'error' });
    } catch (err) { toast('没能打开浏览器，请复制下载地址手动打开', { type: 'error' }); }
  }

  /** 启动时悄悄查一次更新：有新版就把顶栏的更新图标点亮。 */
  async function refreshUpdateBadge() {
    const btn = $('#updateBtn');
    if (!btn) return;
    try {
      const data = await api('/api/update-check');
      const has = !!(data.enabled && !data.error && data.has_update);
      btn.classList.toggle('has-update', has);
      btn.title = has ? `发现新版本 v${data.latest}（当前 v${data.current}），点这里查看` : '检查更新';
    } catch (e) { /* 静默忽略 */ }
  }

  /** 把 Release 正文（CHANGELOG 段落）渲染成小列表：`- 条目` → li，反引号 → code，其余按段落。 */
  function renderUpdateNotes(raw) {
    const text = String(raw || '').trim();
    if (!text) return '';
    const inline = (s) => esc(s).replace(/`([^`]+)`/g, '<code>$1</code>');
    const blocks = [];
    let list = [];
    let para = [];
    const flushList = () => {
      if (!list.length) return;
      blocks.push(`<ul>${list.map((s) => `<li>${inline(s)}</li>`).join('')}</ul>`);
      list = [];
    };
    const flushPara = () => {
      if (!para.length) return;
      blocks.push(`<p>${para.map(inline).join('<br>')}</p>`);
      para = [];
    };
    for (const rawLine of text.split(/\r?\n/)) {
      const line = rawLine.trim();
      if (!line) { flushPara(); continue; }
      if (/^#{1,6}\s+/.test(line)) { flushPara(); flushList(); continue; }
      const item = /^[-*]\s+(.+)$/.exec(line);
      if (item) { flushPara(); list.push(item[1]); continue; }
      flushList(); para.push(line);
    }
    flushList(); flushPara();
    return blocks.length ? `<div class="update-notes">${blocks.join('')}</div>` : '';
  }

  let updatePollTimer = null;
  function stopUpdatePoll() {
    if (updatePollTimer) { clearInterval(updatePollTimer); updatePollTimer = null; }
  }

  function paintUpdateProgress(st) {
    const stepEl = $('#updateStep');
    const barEl = $('#updateBar');
    const fillEl = $('#updateBarFill');
    const metaEl = $('#updateMeta');
    if (!stepEl || !barEl || !fillEl) return;
    const pct = Math.max(0, Math.min(100, Number(st.percent) || 0));
    const mb = (n) => (Number(n || 0) / 1048576).toFixed(1);
    barEl.classList.remove('is-indeterminate');
    if (st.state === 'downloading') {
      const total = Number(st.total) || 0;
      stepEl.textContent = `正在下载 v${st.version || ''}…`;
      if (total) {
        fillEl.style.width = pct + '%';
        metaEl.textContent = `${pct}% · ${mb(st.received)} / ${mb(total)} MB`;
      } else {
        barEl.classList.add('is-indeterminate');
        fillEl.style.width = '';
        metaEl.textContent = `已下载 ${mb(st.received)} MB`;
      }
    } else if (st.state === 'extracting') {
      stepEl.textContent = '正在解压并校验更新包…';
      fillEl.style.width = '100%';
      metaEl.textContent = '';
    } else if (st.state === 'applying') {
      stepEl.textContent = '更新已就绪，正在重启墨案…';
      fillEl.style.width = '100%';
      metaEl.textContent = '窗口会自动关闭并重新打开，稍等几秒。';
    }
  }

  function updateProgressView() {
    openModal(`<h2>正在更新</h2>
      <p class="update-step" id="updateStep">正在准备下载更新包…</p>
      <div class="update-bar" id="updateBar"><i id="updateBarFill"></i></div>
      <p class="update-meta" id="updateMeta"></p>
      <p class="hint">下载完成后会自动解压、校验并替换为新版本，装好后自动重启；书稿存在文档目录里，不会丢。</p>`,
      null, { className: 'modal-card-update', focusFirst: false, onClose: stopUpdatePoll });
  }

  function showUpdateError(data, message) {
    state.updateBusy = false;
    stopUpdatePoll();
    const canGo = !!(data && data.url);
    openModal(`<h2>更新没有完成</h2>
      <p class="modal-text">${esc(message || '更新失败，请稍后再试')}</p>
      <p class="hint">旧版本没有被替换，书稿不受影响。可以重试，或到网页手动下载。</p>
      <div class="modal-actions">
        ${canGo ? '<button type="button" class="btn btn-ghost btn-sm" id="updateOpenBtn">去网页下载</button>' : ''}
        <button type="button" class="btn btn-ghost btn-sm" id="updateRetryBtn">重试</button>
        <button type="button" class="btn btn-primary" data-close>关闭</button>
      </div>`, (root) => {
      const retry = root.querySelector('#updateRetryBtn');
      if (retry) retry.addEventListener('click', () => startUpdateInstall(data));
      const openBtn = root.querySelector('#updateOpenBtn');
      if (openBtn) openBtn.addEventListener('click', () => openExternalUrl(data.page_url || data.url));
    }, { className: 'modal-card-update', focusFirst: false });
  }

  function startUpdatePoll(data) {
    stopUpdatePoll();
    let last = 'downloading';
    const tick = async () => {
      let st;
      try { st = await api('/api/update-install/status'); }
      catch (e) {
        if (last === 'applying') return;  // 旧进程退出时本地服务先断开，属预期
        stopUpdatePoll();
        showUpdateError(data, e.message || '读取更新进度失败');
        return;
      }
      if (st.state === 'error') {
        showUpdateError(data, st.error || '更新失败，请稍后再试');
        return;
      }
      if (st.state === 'idle') return;
      last = st.state;
      paintUpdateProgress(st);
    };
    updatePollTimer = setInterval(tick, 500);
    tick();
  }

  async function startUpdateInstall(data) {
    try { await saveNow(); } catch (e) { /* 保存失败也继续：书稿在磁盘上不会因更新丢失 */ }
    state.updateBusy = true;
    let res;
    try { res = await api('/api/update-install', { method: 'POST' }); }
    catch (e) { showUpdateError(data, e.message || '更新没有启动'); return; }
    if (!res || !res.ok) { showUpdateError(data, (res && res.reason) || '更新没有启动'); return; }
    updateProgressView();
    paintUpdateProgress({ state: 'downloading', version: data.latest, percent: 0, received: 0, total: 0 });
    startUpdatePoll(data);
  }

  async function checkUpdate() {
    let data;
    try { data = await api('/api/update-check'); }
    catch (e) { toast(e.message, { type: 'error' }); return; }
    const ub = $('#updateBtn');
    if (ub) {
      const has = !!(data.enabled && !data.error && data.has_update);
      ub.classList.toggle('has-update', has);
    }
    const canGo = data.enabled && !data.error && data.has_update && data.url;
    const canInstall = !!(canGo && data.can_install);
    let body;
    if (!data.enabled) {
      body = `<p class="modal-text">当前版本 <b>v${esc(data.current)}</b>。这个版本没有配置更新地址（正式发布版会通过 GitHub 发布页检查新版本）。</p>`;
    } else if (data.error) {
      body = `<p class="modal-text">当前版本 <b>v${esc(data.current)}</b>。${esc(data.error)}<br>可以稍后再试，或直接到发布页看看。</p>`;
    } else if (data.has_update) {
      body = `<p class="modal-text">发现新版本 <b>v${esc(data.latest)}</b>（当前 v${esc(data.current)}）。</p>
        ${renderUpdateNotes(data.notes)}
        ${canInstall
          ? '<p class="hint">点「立即更新」会在应用内下载并校验更新包，替换后自动重启；书稿存在文档目录里，不会丢。</p>'
          : `${data.url ? `<p class="update-url">下载地址：<code id="updateUrlText">${esc(data.url)}</code></p>` : ''}
        <p class="hint">下载后解压，把旧的「墨案」替换掉就行；书稿存在文档目录里，不会丢。</p>`}`;
    } else {
      body = `<p class="modal-text">当前已经是最新版本 <b>v${esc(data.current)}</b>。</p>`;
    }
    openModal(`<h2>检查更新</h2>${body}
      <div class="modal-actions">
        ${canGo ? '<button type="button" class="btn btn-ghost btn-sm" id="updateCopyBtn">复制下载地址</button>' : ''}
        ${canGo && !canInstall && data.url_mirror ? '<button type="button" class="btn btn-ghost btn-sm" id="updateMirrorBtn" title="走 gh-proxy 加速镜像下载（国内网络更快）">加速下载</button>' : ''}
        ${canInstall
          ? '<button type="button" class="btn btn-primary" id="updateInstallBtn"><svg class="icon"><use href="#i-download"/></svg>立即更新</button>'
          : (canGo ? '<button type="button" class="btn btn-primary" id="updateOpenBtn"><svg class="icon"><use href="#i-download"/></svg>下载新版本</button>' : '')}
        <button type="button" class="btn ${canGo ? 'btn-ghost' : 'btn-primary'}" data-close>关闭</button>
      </div>`, (root) => {
      const installBtn = root.querySelector('#updateInstallBtn');
      if (installBtn) installBtn.addEventListener('click', () => startUpdateInstall(data));
      const openBtn = root.querySelector('#updateOpenBtn');
      if (openBtn) openBtn.addEventListener('click', () => openExternalUrl(data.page_url || data.url));
      const mirrorBtn = root.querySelector('#updateMirrorBtn');
      if (mirrorBtn) mirrorBtn.addEventListener('click', () => openExternalUrl(data.url_mirror));
      const btn = root.querySelector('#updateCopyBtn');
      if (btn) btn.addEventListener('click', async () => {
        try { await copyText(data.url); toast('已复制下载地址，去浏览器打开下载新版本'); }
        catch (e) { toast('复制失败，请手动选中地址复制', { type: 'error' }); }
      });
    }, { className: 'modal-card-update', focusFirst: false });
  }

  async function showDiagnostics() {
    let data;
    try { data = await api('/api/diagnostics'); }
    catch (e) { toast(e.message, { type: 'error' }); return; }
    const rows = (data.checks || []).map(c => `
      <div class="diag-row ${c.ok ? 'is-ok' : 'is-bad'}">
        <span class="diag-dot" aria-hidden="true">${c.ok ? '✓' : '✗'}</span>
        <div class="diag-body"><b>${esc(c.name)}</b><span>${esc(c.detail)}</span></div>
      </div>`).join('');
    openModal(`<h2>诊断工具</h2>
      <p class="modal-lede">检查运行环境、目录权限、模板、提示词、整库备份和 AI 来源；结果只在本机显示，不包含任何密钥。</p>
      <div class="diag-summary ${data.ok ? 'is-ok' : 'is-bad'}">${data.ok ? '全部检查通过，写作台运行正常' : '有检查项没有通过，请看下面标红的说明'}</div>
      <div class="diag-list">${rows}</div>
      <p class="diag-foot">${esc(data.app)} v${esc(data.version)} · Python ${esc(data.python)} · ${esc(data.platform)}</p>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost btn-sm" id="diagCopyBtn"><svg class="icon"><use href="#i-copy"/></svg>复制诊断信息</button>
        <button type="button" class="btn btn-primary" data-close>关闭</button>
      </div>`, (root) => {
      root.querySelector('#diagCopyBtn').addEventListener('click', async () => {
        const text = `MyNovels ${data.version}\nPython ${data.python}\n${data.platform}\n`
          + (data.checks || []).map(c => `${c.ok ? '[OK]' : '[失败]'} ${c.name}: ${c.detail}`).join('\n');
        try { await copyText(text); toast('已复制诊断信息'); }
        catch (e) { toast('复制失败，请手动选中文字复制', { type: 'error' }); }
      });
    }, { className: 'modal-card-diag', focusFirst: false });
  }

  function showHelp() {
    openModal(`<h2>说明与反馈</h2>
      <ol class="help-steps">
        <li><b>选一本书</b>：回到书架点「新建一本书」，或者点开书架上已有的作品。</li>
        <li><b>在中间写字</b>：左边选要写的章节或档案，中间直接写。停笔两秒会自动保存，按 ⌘S（Windows 是 Ctrl+S）也能马上保存。左边的目录栏、右边的写作助手都能用右上角的小图标收起或展开；档案页空间够时左边会出现「本文目录」，点一下跳到对应小节。</li>
        <li><b>让 AI 搭把手</b>：右边选「出细纲 / 续写 / 润色 / 审稿」，页签下面还有「章节摘要 / 档案变更候选 / 续写恢复包」→ 可以点「复制写作包」去网页 AI 粘贴，也可以点右上角「AI 设置」识别本机 CLI 或填写自己的 API，再点「让 AI 直接写」。写作过程会弹出一张手记，左边看模型公开的思考摘要，右边看成稿。写入前还能对比逐段采纳；在正文里选中一段可以「扩写 / 压缩 / 改写 / 去 AI 腔」；右上角「历史」可随时恢复旧稿。</li>
        <li><b>档案与一致性</b>：档案页右上角「档案总览」把地点、势力、物品能力、人物关系、伏笔、时间线、卷章规划整理成表单，改完直接写回 Markdown；「一致性检查」会提醒过期伏笔、人物状态落后和缺少摘要卡的章节。</li>
        <li><b>规划与候选稿</b>：档案页「卷章看板」看分卷、章节节拍、今日新增与完成度，还能让 AI 出下一卷卷纲；AI 手记里的「存为候选」保存多份候选稿，章节右上角「候选稿」可对比并采纳；「常用指令模板」把常说的话存起来一键填入。</li>
        <li><b>导出、搜索与备份</b>：书稿页右上角「导出」可按整书 / 分卷 / 选章导出 TXT、Markdown、Word、EPUB，或打开排版页打印成 PDF；右上角放大镜（⌘/Ctrl+Shift+F）在全书正文和档案里搜索，并可一键全部替换（替换前自动留历史快照）；书架上的「备份与恢复」把整个书架打包成 zip，换电脑上传就能接着写。</li>
      </ol>
      <div class="help-note"><b>稿子在哪里？</b> 全部存在这台电脑的「我的书架」文件夹里，一篇篇都是普通文本，换电脑直接拷走就能接着写。</div>
      <div class="help-note"><b>常用快捷键：</b>⌘/Ctrl+S 立即保存 · ⌘/Ctrl+Shift+F 全文搜索与替换 · ⌘/Ctrl+[ / ] 上一章 / 下一章 · Esc 关闭弹窗。</div>
      <div class="modal-actions help-actions">
        <div class="left-actions">
          <button type="button" class="btn btn-ghost btn-sm" id="openLibraryBtn"><svg class="icon"><use href="#i-folder"/></svg>我的书架文件夹</button>
          <button type="button" class="btn btn-ghost btn-sm" id="helpSampleBtn"><svg class="icon"><use href="#i-book"/></svg>示例项目</button>
          <button type="button" class="btn btn-ghost btn-sm" id="diagnosticsBtn">诊断工具</button>
          <button type="button" class="btn btn-ghost btn-sm" id="checkUpdateBtn">检查更新</button>
          <button type="button" class="btn btn-ghost btn-sm" id="feedbackBtn">问题反馈</button>
          <button type="button" class="btn btn-ghost btn-sm" id="shutdownBtn">退出写作台</button>
        </div>
<!--        <button type="button" class="btn btn-primary btn-sm" data-close>知道了</button>-->
      </div>`, (root) => {
      root.querySelector('#openLibraryBtn').addEventListener('click', () => {
        api('/api/reveal', { method: 'POST', body: {} }).catch(e => toast(e.message, { type: 'error' }));
      });
      root.querySelector('#helpSampleBtn').addEventListener('click', createSampleBook);
      root.querySelector('#diagnosticsBtn').addEventListener('click', showDiagnostics);
      root.querySelector('#checkUpdateBtn').addEventListener('click', checkUpdate);
      root.querySelector('#feedbackBtn').addEventListener('click', () => showFeedback());
      root.querySelector('#shutdownBtn').addEventListener('click', () => {
        openModal(`<h2>要退出写作台了吗？</h2>
          <p class="modal-text">会先把没保存的字存好。退出只是关掉本地的小服务，稿子不会丢，下次双击「墨案」就能接着写。</p>
          <div class="modal-actions">
            <button type="button" class="btn btn-ghost" data-close>再写会儿</button>
            <button type="button" class="btn btn-primary" id="shutdownConfirm">退出写作台</button>
          </div>`, (r2) => {
          r2.querySelector('#shutdownConfirm').addEventListener('click', shutdownApp);
        });
      });
    });
  }

  async function shutdownApp() {
    if (state.doc && state.dirty) await saveNow();
    try { await api('/api/shutdown', { method: 'POST' }); } catch (e) { /* 服务关闭会断开连接，属正常 */ }
    closeModal();
    document.body.dataset.view = 'shelf';
    document.body.innerHTML = `<main class="shelf-view"><div class="shelf-inner" style="text-align:center;padding-top:20vh">
      <span class="brand-seal" style="margin:0 auto 20px;width:48px;height:48px;font-size:29px">墨</span>
      <h1 style="font-family:var(--font-serif);font-size:30px;margin-bottom:12px">写作台已经关好了</h1>
      <p class="lede" style="margin:0 auto">稿子都好好地存在本地。下次双击「墨案」就能接着写。</p>
    </div></main>`;
  }

  // ------------------------------------------------------------------
  // 手机端目录
  // ------------------------------------------------------------------
  function closeMobileSidebar() {
    const sb = $('#sidebar'), bd = $('#sidebarBackdrop');
    if (sb) sb.classList.remove('open');
    if (bd) bd.hidden = true;
  }
  function toggleMobileSidebar() {
    const sb = $('#sidebar'), bd = $('#sidebarBackdrop');
    const open = !sb.classList.contains('open');
    sb.classList.toggle('open', open);
    bd.hidden = !open;
  }

  // ------------------------------------------------------------------
  // 事件绑定
  // ------------------------------------------------------------------
  function bindEvents() {
    $('#brandBtn').addEventListener('click', () => { if (state.view === 'workspace') goShelf(); });
    $('#themeBtn').addEventListener('click', cycleTheme);
    const updateBtnEl = $('#updateBtn');
    if (updateBtnEl) updateBtnEl.addEventListener('click', checkUpdate);
    $('#helpBtn').addEventListener('click', showHelp);
    $('#assistantBtn').addEventListener('click', toggleAssistant);
    $('#asstClose').addEventListener('click', closeAssistant);
    $('#aiConfigBtn').addEventListener('click', () => showAiConfig());
    $('#menuBtn').addEventListener('click', () => {
      if (window.innerWidth <= 860) { toggleMobileSidebar(); return; }
      setSidebarOpen(!state.sidebarOpen);
    });
    $('#sideCollapseBtn').addEventListener('click', () => setSidebarOpen(false));
    $('#sidebarBackdrop').addEventListener('click', closeMobileSidebar);
    $('#docOutline').addEventListener('click', onOutlineClick);
    let tocRaf = null;
    $('#paperWrap').addEventListener('scroll', () => {
      if (tocRaf) return;
      tocRaf = requestAnimationFrame(() => { tocRaf = null; updateOutlineActive(); });
    }, { passive: true });
    if (window.ResizeObserver) {
      try { new ResizeObserver(() => updateDocOutline(false)).observe($('#paperWrap')); } catch (e) { /* 忽略 */ }
    }

    $('#newBookBtn').addEventListener('click', showNewBookModal);

    $('#shelfGrid').addEventListener('click', (e) => {
      const del = e.target.closest('[data-del]');
      if (del) { e.stopPropagation(); showDeleteModal(del.dataset.del); return; }
      if (e.target.closest('#newBookCard')) { showNewBookModal(); return; }
      const card = e.target.closest('[data-book]');
      if (card) openBook(card.dataset.book);
    });

    $('#backupBtn').addEventListener('click', () => showBackups());
    const ideaBtn = $('#ideaBtn');
    if (ideaBtn) ideaBtn.addEventListener('click', showIdeaModal);
    const trashBtn = $('#trashBtn');
    if (trashBtn) trashBtn.addEventListener('click', () => showTrash());
    const searchBtn = $('#searchBtn');
    if (searchBtn) searchBtn.addEventListener('click', () => showSearchModal());
    $('#sideNav').addEventListener('click', (e) => {
      if (e.target.closest('#newChapterBtn')) { showNewChapterModal(); return; }
      const item = e.target.closest('[data-path]');
      if (item) openDoc(item.dataset.path);
    });
    $('#sideForeshadow').addEventListener('click', () => {
      if (state.book && (state.book.pending_foreshadows_list || []).length) openDoc('02-伏笔与时间线.md');
    });

    $('#docActions').addEventListener('click', (e) => {
      if (e.target.closest('#prevDocBtn')) gotoAdjacentChapter(-1);
      else if (e.target.closest('#nextDocBtn')) gotoAdjacentChapter(1);
      else if (e.target.closest('#completeBtn')) completeChapter();
      else if (e.target.closest('#renameBtn')) showRenameModal();
      else if (e.target.closest('#historyBtn')) showHistory();
      else if (e.target.closest('#archiveOverviewBtn')) showArchiveOverview();
      else if (e.target.closest('#consistencyBtn')) showConsistency();
      else if (e.target.closest('#planningBoardBtn')) showPlanningBoard();
      else if (e.target.closest('#candidatesBtn')) showCandidates();
      else if (e.target.closest('#exportBtn')) showExportModal();
      else if (e.target.closest('#storyMapBtn')) showStoryMap();
      else if (e.target.closest('#focusBtn')) setFocusMode(!document.body.classList.contains('focus-mode'));
    });
    const dailyBtn = $('#dailyGoalBtn');
    if (dailyBtn) dailyBtn.addEventListener('click', editDailyGoal);
    const focusExit = $('#focusExitBtn');
    if (focusExit) focusExit.addEventListener('click', () => setFocusMode(false));
    $('#assistant').addEventListener('click', (e) => {
      const qb = e.target.closest('.quick-btn');
      if (qb && qb.dataset.kind) setAsstKind(qb.dataset.kind);
    });

    const ed = $('#editor');
    ed.addEventListener('input', () => {
      hideSelectionSlip();
      state.dirty = true;
      setSaveState('dirty');
      updateWordStatus();
      autoGrow();
      scheduleSave();
    });
    const slipEl = $('#selSlip');
    slipState.el = slipEl;
    if (slipEl) {
      slipEl.addEventListener('mousedown', (e) => { if (!e.target.closest('input')) e.preventDefault(); });
      slipEl.addEventListener('click', onSlipClick);
    }
    document.addEventListener('selectionchange', queueSlipUpdate);
    const slipInput = $('#slipAskInput');
    if (slipInput) {
      slipInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.isComposing) {
          e.preventDefault();
          const t = slipInput.value.trim();
          startSlipRewrite(t ? 'custom' : 'rewrite', t);
        } else if (e.key === 'Escape') {
          e.preventDefault();
          hideSelectionSlip(true);
        }
      });
    }
    bindLiftUI();
    const paperWrapEl = $('#paperWrap');
    if (paperWrapEl) {
      paperWrapEl.addEventListener('scroll', () => {
        if (slipState.el && !slipState.el.hidden) hideSelectionSlip();
      }, { passive: true });
    }

    const rich = $('#richEditor');
    rich.addEventListener('input', (e) => {
      if (e.data === ' ') tryMarkdownBlockRule();
      else if (e.data === '*' || e.data === '`') tryMarkdownInlineRule();
      richInput();
    });
    rich.addEventListener('keydown', onRichKeydown);
    rich.addEventListener('paste', (e) => {
      // 只接收纯文字，避免把外面的花哨格式带进来；其中 Markdown 会先转成排版 HTML。
      const text = (e.clipboardData || window.clipboardData) ? (e.clipboardData || window.clipboardData).getData('text/plain') : null;
      if (text == null) return;
      e.preventDefault();
      insertRichText(text);
      richInput();
    });
    const tb = $('#richToolbar');
    tb.addEventListener('mousedown', (e) => { if (e.target.closest('button')) e.preventDefault(); });
    tb.addEventListener('click', onRichToolbar);

    $('#saveState').addEventListener('click', () => {
      if ($('#saveState').classList.contains('error')) saveNow(true);
    });

    $$('#assistant .seg button').forEach(b => b.addEventListener('click', () => setAsstKind(b.dataset.kind)));
    document.addEventListener('mouseup', saveAssistantHeights);
    $('#copyPackBtn').addEventListener('click', onCopyPack);
    $('#peekPackBtn').addEventListener('click', onPeekPack);
    $('#aiReply').addEventListener('input', () => {
      state.lastRun = null;
      const hint = $('#copyPackHint');
      const step = $('#stepReply');
      const replyEl = $('#aiReply');
      const has = !!(replyEl && replyEl.value.trim());
      if (step) step.classList.toggle('is-next', !has);
      if (hint) {
        if (has) {
          const label = ($('#applyBtnText') && $('#applyBtnText').textContent) || '用上';
          hint.textContent = `回复已贴好 → 点下方「${label}」`;
          hint.classList.add('is-active');
        } else {
          resetPackGuide();
        }
      }
    });
    $('#applyBtn').addEventListener('click', onApplyReply);
    $('#runAiBtn').addEventListener('click', onRunLocalAI);
    $('#rewriteCancel').addEventListener('click', clearRewrite);
    const extraNoteEl = $('#extraNote');
    if (extraNoteEl) {
      extraNoteEl.addEventListener('input', () => {
        clearTimeout(noteState.timer);
        noteState.timer = setTimeout(refreshSectionHint, 260);
      });
    }
    const secHintPick = $('#secHintPick');
    if (secHintPick) secHintPick.addEventListener('click', () => {
      const noteEl = $('#extraNote');
      const text = noteEl ? noteEl.value.trim() : '';
      if (state.assistant.kind === 'section') {
        openSectionPicker({ text, hits: state.sectionTarget ? [state.sectionTarget] : [] });
        return;
      }
      const hits = noteState.hits || [];
      setAsstKind('section');
      if (hits.length === 1) state.sectionTarget = hits[0];
      if (hits.length > 1) openSectionPicker({ text, hits });
      refreshSectionHint();
    });
    $('#taskLogBtn').addEventListener('click', showTaskLog);
    $('#snippetsBtn').addEventListener('click', showSnippets);
    const taskTplBtn = $('#taskTplBtn');
    if (taskTplBtn) taskTplBtn.addEventListener('click', showSnippets);
    $('#openAiConfigBtn').addEventListener('click', () => {
      const hasCli = aiProviders().some(p => p.kind === 'cli');
      showAiConfig(hasCli ? 'local' : 'api');
    });
    $('#aiEngineSelect').addEventListener('change', (e) => {
      rememberAiEngine(e.target.value);
      updateLocalAiHint();
    });

    document.addEventListener('keydown', (e) => {
      if ((e.metaKey || e.ctrlKey) && (e.key === 's' || e.key === 'S')) {
        e.preventDefault();
        if (state.doc) saveNow(true);
      }
      if ((e.metaKey || e.ctrlKey) && e.shiftKey && (e.key === 'f' || e.key === 'F')) {
        e.preventDefault();
        if (state.view === 'workspace') showSearchModal();
      }
      if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && (e.key === '[' || e.key === ']')) {
        if (state.view === 'workspace' && !modal.open) {
          e.preventDefault();
          gotoAdjacentChapter(e.key === ']' ? 1 : -1);
        }
      }
      if (e.key === 'Escape' && document.body.classList.contains('focus-mode') && !modal.open) {
        setFocusMode(false);
      }
    });

    window.addEventListener('resize', () => {
      clearTimeout(window.__mnResize);
      window.__mnResize = setTimeout(() => { autoGrow(); applySidebarOpen(); hideSelectionSlip(); }, 150);
    });
    document.addEventListener('visibilitychange', () => { if (document.hidden && state.doc && state.dirty) saveNow(); });
    window.addEventListener('beforeunload', (e) => {
      if (state.doc && state.dirty) { e.preventDefault(); e.returnValue = ''; }
    });
  }

  // ------------------------------------------------------------------
  // 启动
  // ------------------------------------------------------------------
  async function init() {
    applyTheme(state.theme);
    bindEvents();
    initAssistantHeights();
    setAsstKind('outline');
    try {
      const data = await api('/api/bootstrap');
      state.books = data.books;
      state.ai = data.ai;
      initAiEngineSelect();
      renderShelf();
      applyAssistantOpen();
      applySidebarOpen();
      refreshUpdateBadge();
      let last = null;
      let onboarded = null;
      try { last = localStorage.getItem('mn-last-book'); onboarded = localStorage.getItem('mn-onboarded'); } catch (e) {}
      if (last && state.books.some(b => b.name === last)) await openBook(last);
      else if (!state.books.length && onboarded !== '1') showOnboarding();
    } catch (e) {
      $('#shelfGrid').innerHTML = `<div class="shelf-empty">没能连上本地服务：${esc(e.message)}<br>请确认你是双击「墨案」打开的，并且它还在运行。</div>`;
    }
  }

  // 供自动化测试使用的钩子（不影响正常使用）
  window.__mn = { renderMarkdown, editableToMarkdown, insertRichText, showAiConfig, onRunLocalAI, showHistory, showTaskLog, showDiffPreview, showArchiveOverview, showConsistency, showPlanningBoard, showCandidates, showSnippets, showExportModal, showBackups, showSearchModal, showOnboarding, showDiagnostics, createSampleBook, showIdeaModal, showStoryMap, showSnippets, applyTaskTemplate, showTrash, checkUpdate, showFeedback };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
