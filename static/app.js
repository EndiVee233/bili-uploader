/* bilibili 投稿器前端逻辑（无框架） */
(function () {
  'use strict';

  // 极简 UI 中移除了部分装饰元素；缺失 id 返回一个隐藏占位节点，避免 null 报错
  const _stubs = {};
  const $ = (id) => document.getElementById(id) || (_stubs[id] ||= Object.assign(
    document.createElement('div'), { className: 'hidden' }
  ));
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));

  const LANG_LABELS = {
    '': '国内版',
    en: 'English · 海外', ja: '日本語 · 海外', 'zh-Hant': '繁體中文 · 海外',
    'zh-Hans': '简体中文 · 海外', th: 'ภาษาไทย · 海外', vi: 'Tiếng Việt · 海外',
    id: 'Bahasa Indonesia · 海外', pt: 'Português · 海外', es: 'Español · 海外',
    tr: 'Türkçe · 海外', ru: 'Русский · 海外', ar: 'العربية · 海外', ms: 'Bahasa Melayu · 海外',
  };

  const S = {
    status: null,
    lang: '',
    typelist: [],
    preMeta: {},
    humanTypes: [],
    humanType2: 0,
    identifyBlocked: '',
    activeParent: null,
    tid: 0,
    typeLabel: '',
    tags: [],
    files: [],
    coverData: null,
    coverName: '',
    submitting: false,
    jobId: null,
    pollTimer: null,
  };

  /* ---------------- 通用 ---------------- */
  function toast(msg, type) {
    const el = document.createElement('div');
    el.className = 'toast' + (type ? ' ' + type : '');
    el.textContent = msg;
    $('toastWrap').appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .25s'; }, 2600);
    setTimeout(() => el.remove(), 2950);
  }

  async function api(path, body) {
    const opts = body === undefined ? {} : {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    };
    let res;
    try {
      res = await fetch(path, opts);
    } catch (e) {
      return { ok: false, error: '无法连接本机服务：' + e.message };
    }
    let data = {};
    try { data = await res.json(); } catch (e) { /* ignore */ }
    if (!res.ok) return { ok: false, status: res.status, error: data.error || ('HTTP ' + res.status) };
    return data;
  }

  function formatSize(n) {
    n = Number(n) || 0;
    if (n >= 1024 * 1024 * 1024) return (n / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
    if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + ' MB';
    if (n >= 1024) return (n / 1024).toFixed(0) + ' KB';
    return n + ' B';
  }

  /* ---------------- 登录状态 ---------------- */
  async function refreshStatus() {
    const res = await api('/api/status');
    if (!res.ok) { toast(res.error || '获取登录状态失败', 'error'); return; }
    const wasLoggedIn = !!(S.status && S.status.logged_in);
    S.status = res;
    $('mockBadge').classList.toggle('hidden', !res.mock);
    const logged = !!res.logged_in;
    $('uname').textContent = logged ? (res.uname || '已登录') : '未登录';
    if (res.mock) {
      $('loginBtn').textContent = '演示模式（不校验登录）';
    } else {
      $('loginBtn').textContent = logged ? '切换账号 / 凭据' : '登录 / 凭据';
    }
    $('logoutBtn').classList.toggle('hidden', !logged || !!res.mock);
    const avatar = $('avatar');
    if (logged && res.face) {
      avatar.style.backgroundImage = 'url("' + res.face + '")';
      avatar.textContent = '';
    } else {
      avatar.style.backgroundImage = '';
      avatar.textContent = logged ? (res.uname || 'UP').slice(0, 2) : 'UP';
    }
    if (!logged && !res.mock) {
      if (wasLoggedIn) toast('登录态已失效，请重新扫码登录', 'error');
      if (wasLoggedIn || !sessionStorage.getItem('loginPrompted')) {
        sessionStorage.setItem('loginPrompted', '1');
        setTimeout(openLogin, 350);
      }
    }
    updateIdentifyGate();
    loadSeasons();
    if (S.view === 'manage') loadArchives(S.archivePage.pn || 1);
  }

  // 账号级投稿限制（/en/ 与国内版相同：archive/pre 返回 myinfo.identify_check）
  function updateIdentifyGate() {
    const info = (S.preMeta && S.preMeta.identify_check) || {};
    const blocked = !(S.status && S.status.mock) && !!info.code;
    S.identifyBlocked = blocked ? (info.msg || '当前账号尚未完成实名认证，无法使用投稿') : '';
    $('gateBanner').classList.toggle('hidden', !blocked);
    if (blocked) $('gateBannerText').textContent = S.identifyBlocked;
    if (!S.submitting) $('submitBtn').disabled = blocked;
  }

  function switchLoginTab(tab) {
    document.querySelectorAll('.ltab').forEach((b) => b.classList.toggle('active', b.getAttribute('data-ltab') === tab));
    $('loginQrPane').classList.toggle('hidden', tab !== 'qr');
    $('loginCookiePane').classList.toggle('hidden', tab !== 'cookie');
    $('loginSave').classList.toggle('hidden', tab !== 'cookie');
    if (tab === 'qr') startQrLogin(); else stopQrPoll();
  }

  function openLogin() {
    if (S.status && S.status.mock) {
      toast('当前以 --mock 演示模式启动，账号是模拟的「示例UP主」，不读取也不校验任何 Cookie；请改用真实模式启动（如 python app.py --cookies cookies.json）', 'error');
      return;
    }
    $('loginError').classList.add('hidden');
    $('cookieText').value = '';
    $('loginModal').classList.remove('hidden');
    switchLoginTab('qr');
  }
  function closeLogin() { $('loginModal').classList.add('hidden'); stopQrPoll(); }

  let qrPollTimer = null;
  function stopQrPoll() {
    if (qrPollTimer) { clearTimeout(qrPollTimer); qrPollTimer = null; }
  }
  function setQrStatus(text, cls) {
    const el = $('qrStatus');
    el.textContent = text;
    el.className = 'qr-tip' + (cls ? ' ' + cls : '');
  }
  async function startQrLogin() {
    stopQrPoll();
    $('qrBox').innerHTML = '';
    setQrStatus('正在获取登录二维码…');
    const res = await api('/api/login/qrcode', {});
    if (!res.ok) { setQrStatus(res.error || '获取二维码失败', 'err'); return; }
    if (typeof QRCode === 'function') {
      new QRCode($('qrBox'), { text: res.url, width: 152, height: 152,
        colorDark: '#18191c', colorLight: '#ffffff', correctLevel: QRCode.CorrectLevel.M });
    } else {
      $('qrBox').innerHTML = '<a href="' + esc(res.url) + '" target="_blank">点此打开登录链接</a>';
    }
    setQrStatus('请使用哔哩哔哩 App 扫码');
    pollQr(res.qrcode_key, 0);
  }
  async function pollQr(key, elapsed) {
    if ($('loginModal').classList.contains('hidden')) return;
    if (elapsed > 180) { setQrStatus('二维码已过期，请点击刷新', 'err'); return; }
    const res = await api('/api/login/qrcode/poll?key=' + encodeURIComponent(key));
    if (!res.ok) { setQrStatus(res.error || '轮询失败', 'err'); return; }
    if (res.status === 'success') {
      stopQrPoll();
      closeLogin();
      toast('扫码登录成功：' + ((res.status_info && res.status_info.uname) || '已登录'), 'ok');
      await refreshStatus();
      loadPre();
      return;
    }
    if (res.status === 'expired') { setQrStatus('二维码已过期，请点击刷新', 'err'); return; }
    setQrStatus(res.message || '等待扫码', res.status === 'scanned' ? 'ok' : '');
    qrPollTimer = setTimeout(() => pollQr(key, elapsed + 2), 2000);
  }

  async function saveCookies() {
    const text = $('cookieText').value.trim();
    if (!text) { showLoginError('请粘贴 Cookie 或 cookies.json 路径'); return; }
    $('loginSave').disabled = true;
    const res = await api('/api/cookies', { text });
    $('loginSave').disabled = false;
    if (!res.ok) { showLoginError(res.error || '验证失败'); return; }
    closeLogin();
    toast('登录成功：' + (res.uname || '已登录'), 'ok');
    await refreshStatus();
    loadPre();
  }
  function showLoginError(msg) {
    $('loginError').textContent = msg;
    $('loginError').classList.remove('hidden');
  }

  /* ---------------- 分区 ---------------- */
  function findChild(tid) {
    for (const p of S.typelist) {
      for (const c of (p.children || [])) {
        if (c.id === tid) return { parent: p, child: c };
      }
    }
    return null;
  }

  async function loadPre() {
    const res = await api('/api/pre?lang=' + encodeURIComponent(S.lang));
    S.typelist = (res.ok && Array.isArray(res.typelist)) ? res.typelist : [];
    S.preMeta = (res.ok && res.meta) ? res.meta : {};
    S.humanTypes = (res.ok && Array.isArray(res.human_types)) ? res.human_types : [];
    if (S.humanType2 && !S.humanTypes.some((t) => t.id === S.humanType2)) S.humanType2 = 0;
    updateIdentifyGate();
    renderHumanTypes();
    S.activeParent = null;
    if (!res.ok && S.status && S.status.logged_in) {
      $('tidTip').textContent = '分区列表加载失败：' + (res.error || '未知错误') + '。可手动填写 tid';
      $('tidTip').classList.add('warn');
    } else {
      updateTidTip();
    }
    // 切换语言后原分区可能不在新列表中
    if (S.tid && !findChild(S.tid)) {
      setTid(0, '', false);
    } else if (S.tid) {
      const hit = findChild(S.tid);
      S.typeLabel = hit ? hit.parent.name + ' / ' + hit.child.name : ('tid ' + S.tid);
    }
    renderTypePop();
    updateTypeUI();
  }

  function updateTidTip() {
    const tip = $('tidTip');
    tip.classList.remove('warn');
    if (S.lang) {
      tip.textContent = '海外投稿区不要求分区，可留空（tid = 0）或手动填写';
    } else {
      tip.textContent = '请选择视频分区，或手动填写 tid';
    }
  }

  function renderTypePop() {
    const parentCol = $('typeParent');
    const childCol = $('typeChild');
    if (!S.typelist.length) {
      parentCol.innerHTML = '<div class="type-empty">暂无分区列表</div>';
      childCol.innerHTML = '<div class="type-empty">可手动填写 tid，或检查登录状态</div>';
      return;
    }
    if (S.activeParent === null) {
      const hit = S.tid ? findChild(S.tid) : null;
      S.activeParent = hit ? hit.parent.id : S.typelist[0].id;
    }
    parentCol.innerHTML = S.typelist.map((p) => {
      const active = p.id === S.activeParent ? ' active' : '';
      return '<div class="type-item' + active + '" data-pid="' + esc(p.id) + '" role="option">'
        + '<span>' + esc(p.name) + '</span><span class="arrow">›</span></div>';
    }).join('');
    const parent = S.typelist.find((p) => p.id === S.activeParent) || S.typelist[0];
    const kids = parent.children || [];
    childCol.innerHTML = kids.length ? kids.map((c) => {
      const active = c.id === S.tid ? ' active' : '';
      return '<div class="type-item' + active + '" data-tid="' + esc(c.id) + '" role="option">'
        + '<span>' + esc(c.name) + '</span>'
        + (c.descr ? '<small>' + esc(c.descr) + '</small>' : '') + '</div>';
    }).join('') : '<div class="type-empty">该分区下暂无子分区，可手动填写 tid</div>';
  }

  function setTid(tid, label, syncManual) {
    S.tid = Number(tid) || 0;
    S.typeLabel = S.tid ? (label || ('tid ' + S.tid)) : '';
    if (syncManual !== false) $('tidManual').value = S.tid ? String(S.tid) : '';
    updateTypeUI();
    updatePreview();
  }

  function renderHumanTypes() {
    const sel = $('humanTypeSelect');
    sel.innerHTML = '<option value="">请选择类型</option>' + S.humanTypes.map((t) =>
      '<option value="' + esc(t.id) + '">' + esc(t.name) + ' (' + esc(t.id) + ')</option>'
    ).join('');
    sel.value = S.humanType2 ? String(S.humanType2) : '';
  }

  function updateTypeUI() {
    const tm = !!(S.preMeta && S.preMeta.type_mode);
    const btn = $('typeBtn');
    const text = $('typeBtnText');
    if (tm) {
      // 新版分区（type_mode=2）：国内显示「类型」下拉，海外投稿不要求、整行隐藏
      $('typeRow').classList.add('hidden');
      $('humanTypeRow').classList.toggle('hidden', !!S.lang);
      $('humanReq').style.display = S.lang ? 'none' : 'inline';
      const hit = S.humanTypes.find((t) => t.id === S.humanType2);
      $('sumType').textContent = S.lang ? '未选择（可选）'
        : (hit ? hit.name : '未选择');
      return;
    }
    $('humanTypeRow').classList.add('hidden');
    $('typeRow').classList.remove('hidden');
    if (S.tid && S.typeLabel) {
      text.textContent = S.typeLabel;
      btn.classList.add('selected');
    } else {
      text.textContent = S.lang ? '未选择分区（海外投稿可不选）' : '请选择分区';
      btn.classList.remove('selected');
    }
    $('tidReq').style.display = (S.lang || S.tid) ? 'none' : 'inline';
    $('sumType').textContent = S.tid ? (S.typeLabel || ('tid ' + S.tid)) : (S.lang ? '未选择（可选）' : '未选择');
  }

  function toggleTypePop(force) {
    const pop = $('typePop');
    const willOpen = force !== undefined ? force : pop.classList.contains('hidden');
    pop.classList.toggle('hidden', !willOpen);
    $('typeBtn').classList.toggle('open', willOpen);
    if (willOpen) renderTypePop();
  }

  /* ---------------- 标签 ---------------- */
  function addTags(raw) {
    const parts = String(raw || '').split(/[,，\n]/).map((t) => t.trim()).filter(Boolean);
    for (const tag of parts) {
      if (tag.length > 20) { toast('单个标签不能超过 20 个字：' + tag, 'error'); continue; }
      if (S.tags.includes(tag)) continue;
      if (S.tags.length >= 12) { toast('标签最多 12 个', 'error'); break; }
      S.tags.push(tag);
    }
    renderTags();
    updatePreview();
  }

  function renderTags() {
    $('tagChips').innerHTML = S.tags.map((t, i) =>
      '<span class="tag-chip">' + esc(t) + '<button type="button" data-remove-tag="' + i + '" aria-label="删除标签">×</button></span>'
    ).join('');
    $('sumTags').textContent = S.tags.length + ' 个';
    $('previewTags').innerHTML = S.tags.slice(0, 6).map((t) => '<span>' + esc(t) + '</span>').join('');
  }

  /* ---------------- 视频文件 ---------------- */
  function renderFiles() {
    const wrap = $('fileList');
    if (!S.files.length) {
      wrap.innerHTML = '<div class="file-empty">还没有添加视频。点击「添加视频」从本机选择，支持一次多选作为分 P；文件不会复制到浏览器，投稿时服务端直接从本机读取。</div>';
      $('sumFiles').textContent = '未选择';
      updatePreview();
      return;
    }
    wrap.innerHTML = S.files.map((f, idx) => {
      const status = f.state === 'ready' ? '已就绪' : (f.state === 'error' ? ('失败：' + (f.error || '')) : ('转存中 ' + f.progress + '%'));
      const cls = f.state === 'ready' ? ' ready' : (f.state === 'error' ? ' error' : '');
      return '<div class="file-item" data-key="' + f.key + '">'
        + '<div class="file-index">' + (idx + 1) + '</div>'
        + '<div class="file-body">'
        + '<div class="file-top">'
        + '<span class="file-name" title="' + esc(f.name) + '">' + esc(f.name) + '</span>'
        + '<span class="file-size">' + formatSize(f.size) + '</span>'
        + '<input class="file-title-input" data-title-key="' + f.key + '" maxlength="80" placeholder="分P标题（默认用文件名）" value="' + esc(f.title) + '">'
        + '<span class="file-status' + cls + '" data-status-key="' + f.key + '">' + esc(status) + '</span>'
        + '<button class="file-remove" type="button" data-remove-key="' + f.key + '" title="移除" aria-label="移除">×</button>'
        + '</div>'
        + '<div class="file-bar"><i data-bar-key="' + f.key + '" style="width:' + (f.state === 'ready' ? 100 : f.progress) + '%"></i></div>'
        + '</div></div>';
    }).join('');
    const total = S.files.reduce((a, f) => a + (f.size || 0), 0);
    $('sumFiles').textContent = S.files.length + ' 个 · ' + formatSize(total);
    updatePreview();
  }

  function updateFileRow(f) {
    const statusEl = document.querySelector('[data-status-key="' + f.key + '"]');
    const barEl = document.querySelector('[data-bar-key="' + f.key + '"]');
    if (statusEl) {
      statusEl.textContent = f.state === 'ready' ? '已就绪' : (f.state === 'error' ? ('失败：' + (f.error || '')) : ('转存中 ' + f.progress + '%'));
      statusEl.className = 'file-status' + (f.state === 'ready' ? ' ready' : (f.state === 'error' ? ' error' : ''));
    }
    if (barEl) barEl.style.width = (f.state === 'ready' ? 100 : f.progress) + '%';
  }

  function newKey() { return Math.random().toString(36).slice(2) + Date.now().toString(36); }

  function addBrowserFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    for (const file of files) {
      const item = {
        key: newKey(), name: file.name, size: file.size, title: '', mode: 'upload',
        state: 'uploading', progress: 0, token: null,
      };
      S.files.push(item);
      uploadToServer(item, file);
    }
    renderFiles();
  }

  function uploadToServer(item, file) {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/upload_video?name=' + encodeURIComponent(item.name));
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) {
        item.progress = Math.min(99, Math.round(e.loaded / e.total * 100));
        updateFileRow(item);
      }
    };
    xhr.onload = () => {
      let res = {};
      try { res = JSON.parse(xhr.responseText || '{}'); } catch (e) { /* ignore */ }
      if (xhr.status === 200 && res.ok) {
        item.token = res.token;
        item.state = 'ready';
        item.progress = 100;
      } else {
        item.state = 'error';
        item.error = res.error || ('HTTP ' + xhr.status);
      }
      updateFileRow(item);
    };
    xhr.onerror = () => { item.state = 'error'; item.error = '网络错误'; updateFileRow(item); };
    item.xhr = xhr;
    xhr.send(file);
  }

  let picking = false;
  // 通过服务端弹出 Windows 原生文件选择框，拿到本机绝对路径后直接注册（不经浏览器中转）
  async function pickNativeFiles() {
    if (picking) return;
    picking = true;
    try {
      const res = await api('/api/pick-files', { kind: 'video', multi: true });
      if (!res.ok) { toast(res.error || '选择文件失败', 'error'); return; }
      const files = res.files || [];
      if (!files.length) {
        if (!res.cancelled) toast('未选择文件', 'error');
        return;
      }
      let added = 0;
      for (const f of files) {
        const reg = await api('/api/local_video', { path: f.path });
        if (!reg.ok) { toast('添加失败：' + f.name + '（' + (reg.error || '') + '）', 'error'); continue; }
        S.files.push({
          key: newKey(), name: reg.name, size: reg.size, title: '', mode: 'local',
          state: 'ready', progress: 100, token: reg.token,
        });
        added++;
      }
      renderFiles();
      if (added) toast('已从本机添加 ' + added + ' 个视频', 'ok');
    } catch (e) {
      toast('调起文件选择框失败：' + (e.message || e), 'error');
    } finally {
      picking = false;
    }
  }

  // 兼容旧入口
  async function addLocalPath() { return pickNativeFiles(); }

  function removeFile(key) {
    const idx = S.files.findIndex((f) => f.key === key);
    if (idx < 0) return;
    const item = S.files[idx];
    if (item.xhr && item.state === 'uploading') { try { item.xhr.abort(); } catch (e) { /* ignore */ } }
    S.files.splice(idx, 1);
    renderFiles();
  }

  /* ---------------- 封面 ---------------- */
  function onCoverPicked(file) {
    if (!file) return;
    if (!file.type.startsWith('image/')) { toast('请选择图片文件作为封面', 'error'); return; }
    if (file.size > 20 * 1024 * 1024) { toast('封面图片不能超过 20MB', 'error'); return; }
    const reader = new FileReader();
    reader.onload = () => {
      S.coverData = reader.result;
      S.coverName = file.name;
      $('coverPreview').src = S.coverData;
      $('coverPreview').classList.remove('hidden');
      $('coverPlaceholder').classList.add('hidden');
      $('coverName').textContent = '已选择：' + file.name + '（' + formatSize(file.size) + '）';
      $('coverRemoveBtn').classList.remove('hidden');
      const pc = $('previewCoverImg');
      pc.src = S.coverData;
      pc.classList.remove('hidden');
      $('previewCoverEmpty').classList.add('hidden');
    };
    reader.readAsDataURL(file);
  }

  // 通过服务端原生图片选择框选择封面（不经浏览器中转）
  async function pickNativeCover() {
    if (picking) return;
    picking = true;
    let res;
    try {
      res = await api('/api/pick-cover', {});
    } catch (e) {
      toast('调起图片选择框失败：' + (e.message || e), 'error');
      return;
    } finally {
      picking = false;
    }
    if (!res.ok) { toast(res.error || '选择封面失败', 'error'); return; }
    if (res.cancelled) return;
    S.coverData = res.data_url;
    S.coverName = res.name;
    $('coverPreview').src = res.data_url;
    $('coverPreview').classList.remove('hidden');
    $('coverPlaceholder').classList.add('hidden');
    $('coverName').textContent = '已选择：' + res.name + '（' + formatSize(res.size) + '）';
    $('coverRemoveBtn').classList.remove('hidden');
    const pc = $('previewCoverImg');
    pc.src = res.data_url;
    pc.classList.remove('hidden');
    $('previewCoverEmpty').classList.add('hidden');
  }

  function clearCover() {
    S.coverData = null;
    S.coverName = '';
    $('coverInput').value = '';
    $('coverPreview').classList.add('hidden');
    $('coverPreview').removeAttribute('src');
    $('coverPlaceholder').classList.remove('hidden');
    $('coverName').textContent = '未选择封面';
    $('coverRemoveBtn').classList.add('hidden');
    $('previewCoverImg').classList.add('hidden');
    $('previewCoverEmpty').classList.remove('hidden');
  }

  /* ---------------- 预览 / 汇总 ---------------- */
  function updatePreview() {
    const title = $('title').value.trim();
    const pt = $('previewTitle');
    pt.textContent = title || '稿件标题';
    pt.classList.toggle('placeholder', !title);
    const desc = $('desc').value.trim();
    const pd = $('previewDesc');
    pd.textContent = desc || '这里会显示视频简介…';

    $('sumLang').textContent = LANG_LABELS[S.lang] || (S.lang + ' · 海外');
    updateTypeUI();
    const dtimeVal = $('dtime').value;
    let publish = '立即发布';
    if (dtimeVal) {
      const d = new Date(dtimeVal);
      if (!isNaN(d.getTime())) {
        publish = '定时 ' + d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0')
          + '-' + String(d.getDate()).padStart(2, '0') + ' '
          + String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
      } else {
        publish = '定时发布';
      }
    }
    if ($('isOnlySelf').checked) publish += ' · 仅自己可见';
    $('sumPublish').textContent = publish;
  }

  function updateCounters() {
    $('titleCount').textContent = $('title').value.length;
    $('descCount').textContent = $('desc').value.length;
  }

  function updateLangUI() {
    const overseas = !!S.lang;
    $('tagReq').style.display = overseas ? 'inline' : 'none';
    $('tidReq').style.display = (overseas || S.tid) ? 'none' : 'inline';
    $('tagTip').textContent = overseas
      ? '海外投稿区要求至少填写 1 个标签；最多 12 个标签，每个不超过 20 个字'
      : '最多 12 个标签，每个不超过 20 个字；海外投稿区标签为必填';
    $('langTip').innerHTML = overseas
      ? '当前为海外投稿区：请求会附带 <code>x-bili-locale-json</code>（language=' + esc(S.lang)
        + '）、<code>web_location=333.1024</code>，预处理带 <code>lang=' + (S.lang.toLowerCase().startsWith('ja') ? 'jp' : (S.lang.toLowerCase().startsWith('zh') ? 'ch' : 'en'))
        + '</code>；不要求分区，标签必填。'
      : '国内投稿区需要选择分区；切换到海外投稿区后不要求分区，但标签必填，请求会附带 <code>x-bili-locale-json</code> 等参数。';
    updateTidTip();
    updatePreview();
  }

  /* ---------------- 提交 ---------------- */
  function collectMeta() {
    const extraText = $('extraFields').value.trim();
    let extra = null;
    if (extraText) {
      try {
        extra = JSON.parse(extraText);
      } catch (e) {
        return { error: '自定义参数不是合法 JSON：' + e.message };
      }
      if (!extra || typeof extra !== 'object' || Array.isArray(extra)) {
        return { error: '自定义参数必须是 JSON 对象' };
      }
    }
    const dtimeVal = $('dtime').value;
    let dtime = null;
    if (dtimeVal) {
      const ms = new Date(dtimeVal).getTime();
      if (isNaN(ms)) return { error: '定时发布时间格式错误' };
      dtime = Math.floor(ms / 1000);
      const now = Math.floor(Date.now() / 1000);
      if (dtime < now + 5 * 60) {
        return { error: '定时发布时间需晚于当前时间 5 分钟以上' };
      }
      if (dtime > now + 15 * 24 * 3600) {
        return { error: '定时发布时间不能超过当前时间 15 天' };
      }
    }
    const tm = !!(S.preMeta && S.preMeta.type_mode);
    const meta = {
      title: $('title').value.trim(),
      desc: $('desc').value,
      tag: S.tags.join(','),
      tid: tm ? 0 : (S.tid || Number($('tidManual').value) || 0),
      tid_v2: null,
      type_mode: tm ? Number(S.preMeta.type_mode) : 0,
      human_type2: (tm && S.humanType2) ? S.humanType2 : null,
      copyright: Number(document.querySelector('input[name="copyright"]:checked').value),
      source: $('source').value.trim(),
      cover: S.coverData,
      dynamic: $('dynamic').value.trim(),
      dtime,
      is_only_self: $('isOnlySelf').checked ? 1 : 0,
      no_reprint: $('noReprint').checked ? 1 : 0,
      dolby: $('dolby').checked ? 1 : 0,
      lossless_music: $('lossless').checked ? 1 : 0,
      charging_pay: $('chargingPay').checked ? 1 : 0,
      interactive: $('interactive').checked ? 1 : 0,
      up_selection_reply: $('upSelectionReply').checked,
      up_close_reply: $('upCloseReply').checked,
      up_close_danmu: $('upCloseDanmu').checked,
      mission_id: $('missionId').value.trim() || null,
      lang: S.lang || null,
      extra_fields: extra,
      season_id: uploadSeason() ? uploadSeason().id : null,
      section_id: currentUploadSectionId(),
      no_disturbance: $('uploadNoDisturbance').checked ? 1 : 0,
      dynamic_video: $('uploadDynamicVideo').checked ? 1 : 0,
    };
    if (!meta.title) return { error: '请填写稿件标题' };
    if (meta.title.length > 80) return { error: '标题不能超过 80 个字' };
    if (meta.desc.length > 2000) return { error: '简介不能超过 2000 个字' };
    if (meta.copyright === 2 && !meta.source) return { error: '转载稿件必须填写转载来源' };
    if (!S.lang) {
      if (tm) {
        if (!S.humanType2) return { error: '请选择视频类型' };
      } else if (!meta.tid) {
        return { error: '请选择视频分区' };
      }
    }
    if (S.lang && !S.tags.length) return { error: '海外投稿区（/' + S.lang + '/）要求至少填写一个标签' };
    if (meta.season_id && !meta.section_id) return { error: '已选择合集，请选择要加入的小节' };
    return { meta };
  }

  function resetJobUI() {
    if (S.pollTimer) { clearTimeout(S.pollTimer); S.pollTimer = null; }
    $('jobBox').classList.add('hidden');
    $('resultBox').classList.add('hidden');
    $('jobBar').style.width = '0%';
    $('jobPercent').textContent = '0%';
    $('jobStage').textContent = '准备上传';
    $('jobDetail').textContent = '';
  }

  async function submit() {
    if (S.submitting) return;
    if (!S.status || (!S.status.logged_in && !S.status.mock)) {
      openLogin();
      return;
    }
    if (S.identifyBlocked) {
      toast(S.identifyBlocked, 'error');
      return;
    }
    if (!S.files.length) { toast('请先选择视频文件', 'error'); return; }
    const uploading = S.files.find((f) => f.state === 'uploading');
    if (uploading) { toast('视频还在转存到本机服务，请稍候：' + uploading.name); return; }
    const bad = S.files.find((f) => f.state !== 'ready');
    if (bad) { toast('有文件未就绪：' + bad.name + '（' + (bad.error || '请移除后重试') + '）', 'error'); return; }

    const collected = collectMeta();
    if (collected.error) { toast(collected.error, 'error'); return; }

    const body = {
      files: S.files.map((f) => ({ token: f.token, title: f.title })),
      meta: collected.meta,
      limit: Number($('limitInput').value) || 3,
      chunk_size: $('chunkSizeSelect').value ? Number($('chunkSizeSelect').value) : null,
    };

    S.submitting = true;
    resetJobUI();
    $('submitBtn').disabled = true;
    $('submitBtn').textContent = '投稿中…';
    $('cancelBtn').classList.remove('hidden');

    const res = await api('/api/submit', body);
    if (!res.ok) {
      failJob(res.error || '提交失败');
      if (res.status === 401) {
        refreshStatus();
        openLogin();
      }
      return;
    }
    S.jobId = res.job_id;
    $('jobBox').classList.remove('hidden');
    pollJob();
  }

  function pollJob() {
    if (!S.jobId) return;
    fetch('/api/job/' + encodeURIComponent(S.jobId)).then((r) => r.json()).then((res) => {
      if (!res.ok) { failJob(res.error || '任务不存在'); return; }
      const job = res.job;
      $('jobBox').classList.remove('hidden');
      $('jobStage').textContent = job.stage || '处理中';
      $('jobPercent').textContent = Math.round(job.percent || 0) + '%';
      $('jobBar').style.width = (job.percent || 0) + '%';
      $('jobDetail').textContent = job.detail || '';
      if (job.state === 'running') {
        S.pollTimer = setTimeout(pollJob, 300);
      } else if (job.state === 'done') {
        finishJob(job);
      } else {
        failJob(job.error || '投稿失败');
      }
    }).catch(() => {
      S.pollTimer = setTimeout(pollJob, 800);
    });
  }

  function restoreSubmitUI() {
    S.submitting = false;
    S.jobId = null;
    $('submitBtn').disabled = !!S.identifyBlocked;
    $('submitBtn').textContent = '立即投稿';
    $('cancelBtn').classList.add('hidden');
  }

  function finishJob(job) {
    restoreSubmitUI();
    const result = job.result || {};
    const box = $('resultBox');
    box.classList.remove('hidden');
    const mockNote = (S.status && S.status.mock) ? '（演示模式，未真正提交到 B 站）' : '';
    const note = result.season_error ? '　·　加入合集失败：' + result.season_error : '';
    $('resultText').textContent = 'aid：' + (result.aid || '-') + '　bvid：' + (result.bvid || '-') + mockNote + note;
    const link = $('resultLink');
    if (result.bvid && !(S.status && S.status.mock)) {
      link.href = 'https://www.bilibili.com/video/' + encodeURIComponent(result.bvid);
      link.textContent = link.href;
      link.classList.remove('hidden');
    } else {
      link.classList.add('hidden');
    }
    toast('投稿成功' + (result.bvid ? '：' + result.bvid : ''), 'ok');
  }

  function failJob(message) {
    restoreSubmitUI();
    $('jobBox').classList.remove('hidden');
    $('jobStage').textContent = '投稿失败';
    $('jobDetail').textContent = message;
    toast(message || '投稿失败', 'error');
  }

  async function cancelJob() {
    if (!S.jobId) return;
    await api('/api/job/' + encodeURIComponent(S.jobId) + '/cancel', {});
    toast('已请求取消，正在等待当前分片结束…');
  }

  /* ---------------- 事件绑定 ---------------- */
  function bindEvents() {
    // 登录
    $('loginBtn').addEventListener('click', openLogin);
    $('loginClose').addEventListener('click', closeLogin);
    $('loginCancel').addEventListener('click', closeLogin);
    $('loginSave').addEventListener('click', saveCookies);
    $('qrRefresh').addEventListener('click', startQrLogin);
    document.querySelectorAll('.ltab').forEach((b) => {
      b.addEventListener('click', () => switchLoginTab(b.getAttribute('data-ltab')));
    });
    $('loginModal').addEventListener('click', (e) => { if (e.target === $('loginModal')) closeLogin(); });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        if (!$('loginModal').classList.contains('hidden')) closeLogin();
        if (!$('editModal').classList.contains('hidden')) closeEditModal();
        if (!$('seasonModal').classList.contains('hidden')) closeSeasonModal();
        toggleTypePop(false);
      }
    });
    $('logoutBtn').addEventListener('click', async () => {
      const res = await api('/api/logout', {});
      if (res.ok) { toast('已退出并清除凭据'); refreshStatus(); loadPre(); }
    });

    // 上传区：点击「添加视频」/「添加分P」弹原生文件选择框，从本机路径直接注册，不经浏览器中转
    $('addVideoBtn').addEventListener('click', pickNativeFiles);
    $('addPartBtn').addEventListener('click', pickNativeFiles);
    $('publishBtn').addEventListener('click', () => { location.hash = 'upload'; pickNativeFiles(); });
    $('addLocalBtn').addEventListener('click', pickNativeFiles);
    // 拖放本机文件：仍走原生对话框（浏览器拿不到完整路径，无法直接读取）
    const dz = $('dropzone');
    ['dragenter', 'dragover'].forEach((ev) => dz.addEventListener(ev, (e) => {
      e.preventDefault(); e.stopPropagation(); dz.classList.add('dragover');
    }));
    ['dragleave', 'drop'].forEach((ev) => dz.addEventListener(ev, (e) => {
      e.preventDefault(); e.stopPropagation(); dz.classList.remove('dragover');
    }));
    dz.addEventListener('drop', () => {
      // 浏览器出于安全限制拿不到拖入文件的完整路径，只能由系统对话框重新选择一次
      const tip = $('videoTip');
      tip.textContent = '浏览器无法读取拖入文件的本机路径，已为你打开系统文件选择框，请选中刚才的视频即可（可多选）。';
      tip.classList.add('warn');
      setTimeout(() => {
        tip.textContent = '点击「添加视频」从本机选择（可多选作为分 P）；也可把视频文件拖到此处';
        tip.classList.remove('warn');
      }, 6000);
      pickNativeFiles();
    });
    $('fileList').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-remove-key]');
      if (btn) removeFile(btn.getAttribute('data-remove-key'));
    });
    $('fileList').addEventListener('input', (e) => {
      const input = e.target.closest('[data-title-key]');
      if (!input) return;
      const item = S.files.find((f) => f.key === input.getAttribute('data-title-key'));
      if (item) item.title = input.value;
    });

    // 标题 / 简介计数
    $('title').addEventListener('input', () => { updateCounters(); updatePreview(); });
    $('desc').addEventListener('input', () => { updateCounters(); updatePreview(); });

    // 分区
    $('typeBtn').addEventListener('click', (e) => { e.stopPropagation(); toggleTypePop(); });
    $('typePop').addEventListener('click', (e) => {
      e.stopPropagation();
      const p = e.target.closest('[data-pid]');
      if (p) {
        S.activeParent = Number(p.getAttribute('data-pid'));
        renderTypePop();
        return;
      }
      const c = e.target.closest('[data-tid]');
      if (c) {
        const tid = Number(c.getAttribute('data-tid'));
        const hit = findChild(tid);
        setTid(tid, hit ? hit.parent.name + ' / ' + hit.child.name : ('tid ' + tid));
        toggleTypePop(false);
      }
    });
    document.addEventListener('click', () => toggleTypePop(false));
    $('tidManual').addEventListener('input', () => {
      const val = Number($('tidManual').value) || 0;
      const hit = val ? findChild(val) : null;
      S.tid = val;
      S.typeLabel = val ? (hit ? hit.parent.name + ' / ' + hit.child.name : 'tid ' + val) : '';
      updateTypeUI();
      updatePreview();
    });

    // 标签
    $('tagBox').addEventListener('click', () => $('tagInput').focus());
    $('tagChips').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-remove-tag]');
      if (!btn) return;
      S.tags.splice(Number(btn.getAttribute('data-remove-tag')), 1);
      renderTags();
      updatePreview();
    });
    $('tagInput').addEventListener('keydown', (e) => {
      const val = $('tagInput').value;
      if (e.key === 'Enter' || e.key === ',' || e.key === '，') {
        e.preventDefault();
        if (val.trim()) { addTags(val); $('tagInput').value = ''; }
        else if (e.key === 'Backspace' && S.tags.length) { /* noop */ }
      } else if (e.key === 'Backspace' && !val && S.tags.length) {
        S.tags.pop(); renderTags(); updatePreview();
      }
    });
    $('tagInput').addEventListener('blur', () => {
      const val = $('tagInput').value;
      if (val.trim()) { addTags(val); $('tagInput').value = ''; }
    });

    // 封面
    $('coverBox').addEventListener('click', pickNativeCover);
    $('coverBox').addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pickNativeCover(); }
    });
    $('coverInput').addEventListener('change', () => onCoverPicked($('coverInput').files[0]));
    $('coverRemoveBtn').addEventListener('click', (e) => { e.stopPropagation(); clearCover(); });

    // 版权
    document.querySelectorAll('input[name="copyright"]').forEach((el) => {
      el.addEventListener('change', () => {
        const reprint = document.querySelector('input[name="copyright"]:checked').value === '2';
        $('sourceRow').classList.toggle('hidden', !reprint);
        if (!reprint) $('source').value = '';
      });
    });

    // 更多设置
    ['dtime', 'isOnlySelf', 'noReprint'].forEach((id) => $(id).addEventListener('change', updatePreview));

    // 新版分区（type_mode=2）的类型下拉
    $('humanTypeSelect').addEventListener('change', () => {
      S.humanType2 = Number($('humanTypeSelect').value) || 0;
      updateTypeUI();
      updatePreview();
    });

    // 语言
    $('langSelect').addEventListener('change', () => {
      S.lang = $('langSelect').value;
      S.tid = 0;
      S.typeLabel = '';
      S.humanType2 = 0;
      $('tidManual').value = '';
      renderHumanTypes();
      S.activeParent = null;
      updateLangUI();
      updateTypeUI();
      loadPre();
    });

    // 提交
    $('submitBtn').addEventListener('click', submit);
    $('cancelBtn').addEventListener('click', cancelJob);

    // 创作中心外壳按钮
    $('moreToggle').addEventListener('click', () => {
      const open = $('moreBody').classList.toggle('hidden') === false;
      $('moreToggle').classList.toggle('open', open);
    });
    $('tagSuggest').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-tag]');
      if (btn) addTags(btn.getAttribute('data-tag'));
    });
    $('draftBtn').addEventListener('click', () => toast('草稿功能由本工具暂未实现，请先填写后投稿', 'error'));
    $('bizBtn').addEventListener('click', () => toast('商业推广信息可在「自定义参数」中填写', 'ok'));
    $('batchBtn').addEventListener('click', () => toast('批量操作：可一次选择多个视频作为分P', 'ok'));
    $('addSeasonTopBtn').addEventListener('click', () => {
      $('uploadSeasonSelect').scrollIntoView({ behavior: 'smooth', block: 'center' });
      $('uploadSeasonSelect').focus();
    });
    $('aiFillBtn').addEventListener('click', () => {
      if (!S.files.length) { toast('请先添加视频，再使用小B帮你填', 'error'); return; }
      const first = S.files[0];
      if (!$('title').value) { $('title').value = first.name.replace(/\.[^.]+$/, ''); }
      updateCounters(); updatePreview();
      toast('已根据文件名填入标题，可继续修改', 'ok');
    });
    $('msgBtn').addEventListener('click', () => toast('消息中心未接入（本工具仅投稿）', 'ok'));

    // 导航：视频投稿 / 稿件管理
    $('navUpload').addEventListener('click', (e) => { e.preventDefault(); switchView('upload'); });
    $('navManage').addEventListener('click', (e) => { e.preventDefault(); switchView('manage'); });

    // 投稿页：合集与动态视频
    $('uploadSeasonSelect').addEventListener('change', onUploadSeasonChange);
    $('uploadSectionSelect').addEventListener('change', () => {});
    $('reloadSeasonsBtn').addEventListener('click', loadSeasons);

    // 稿件管理筛选
    $('statusTabs').addEventListener('click', (e) => {
      const tab = e.target.closest('.mtab');
      if (!tab) return;
      document.querySelectorAll('#statusTabs .mtab').forEach((t) => t.classList.toggle('active', t === tab));
      S.archiveStatus = tab.getAttribute('data-status');
      loadArchives(1);
    });
    $('sourceFilter').addEventListener('change', () => {
      S.sourceFilter = $('sourceFilter').value;
      loadArchives(1);
    });
    $('refreshArchivesBtn').addEventListener('click', () => {
      S.keyword = $('keywordInput').value.trim();
      loadArchives(1);
    });
    $('keywordInput').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { S.keyword = $('keywordInput').value.trim(); loadArchives(1); }
    });
    $('archiveList').addEventListener('click', (e) => {
      const editBtn = e.target.closest('[data-edit-bvid]');
      if (editBtn) { openEditModal(editBtn.getAttribute('data-edit-bvid')); return; }
      const seasonBtn = e.target.closest('[data-season-bvid]');
      if (seasonBtn) openSeasonModal(seasonBtn.getAttribute('data-season-bvid'));
    });

    // 编辑弹窗
    $('editClose').addEventListener('click', closeEditModal);
    $('editCancel').addEventListener('click', closeEditModal);
    $('editSave').addEventListener('click', saveEdit);
    $('editModal').addEventListener('click', (e) => { if (e.target === $('editModal')) closeEditModal(); });
    $('editCoverBox').addEventListener('click', () => $('editCoverInput').click());
    $('editCoverInput').addEventListener('change', () => onEditCoverPicked($('editCoverInput').files[0]));

    // 加入合集弹窗
    $('seasonClose').addEventListener('click', closeSeasonModal);
    $('seasonCancel').addEventListener('click', closeSeasonModal);
    $('seasonConfirm').addEventListener('click', confirmSeason);
    $('seasonSelect').addEventListener('change', onSeasonDialogChange);
    $('seasonModal').addEventListener('click', (e) => { if (e.target === $('seasonModal')) closeSeasonModal(); });
  }

  /* ---------------- 合集（投稿页） ---------------- */
  function uploadSeason() {
    const sid = Number($('uploadSeasonSelect').value) || 0;
    return S.seasons.find((s) => s.id === sid) || null;
  }
  function currentUploadSectionId() {
    const season = uploadSeason();
    if (!season) return null;
    const secs = season.sections || [];
    const chosen = Number($('uploadSectionSelect').value) || 0;
    if (secs.length > 1 && chosen) return chosen;
    return secs[0] ? secs[0].id : null;
  }
  async function loadSeasons() {
    if (!S.status || (!S.status.logged_in && !S.status.mock)) {
      S.seasons = [];
      renderUploadSeasons();
      return;
    }
    const res = await api('/api/seasons');
    S.seasons = (res.ok && Array.isArray(res.seasons)) ? res.seasons : [];
    renderUploadSeasons();
  }
  function renderUploadSeasons() {
    const sel = $('uploadSeasonSelect');
    const prev = sel.value;
    sel.innerHTML = '<option value="">不加入合集</option>' + S.seasons.map((s) =>
      '<option value="' + s.id + '">' + esc(s.title) + '（' + (s.ep_count || 0) + ' 集）</option>').join('');
    if (prev && S.seasons.some((s) => String(s.id) === prev)) sel.value = prev;
    onUploadSeasonChange();
  }
  function onUploadSeasonChange() {
    const season = uploadSeason();
    const secSel = $('uploadSectionSelect');
    const wrap = $('uploadNoDisturbWrap');
    if (!season) {
      secSel.classList.add('hidden'); secSel.innerHTML = '';
      wrap.classList.add('hidden'); $('uploadNoDisturbance').checked = false;
      return;
    }
    const secs = season.sections || [];
    if (secs.length > 1) {
      secSel.innerHTML = secs.map((sec) => '<option value="' + sec.id + '">' + esc(sec.title) + '</option>').join('');
      secSel.classList.remove('hidden');
    } else {
      secSel.classList.add('hidden'); secSel.innerHTML = '';
    }
    wrap.classList.remove('hidden');
  }

  /* ---------------- 稿件管理 ---------------- */
  function switchView(view) {
    S.view = view === 'manage' ? 'manage' : 'upload';
    $('viewUpload').classList.toggle('hidden', S.view !== 'upload');
    $('viewManage').classList.toggle('hidden', S.view !== 'manage');
    $('navUpload').classList.toggle('active', S.view === 'upload');
    $('navManage').classList.toggle('active', S.view === 'manage');
    if (location.hash !== '#' + S.view) history.replaceState(null, '', '#' + S.view);
    if (S.view === 'manage') loadArchives(S.archivePage.pn || 1);
    window.scrollTo(0, 0);
  }

  const fmtNum = (n) => { n = Number(n) || 0; return n >= 10000 ? (n / 10000).toFixed(1) + '万' : String(n); };
  function fmtDuration(sec) {
    sec = Math.max(0, Math.floor(Number(sec) || 0));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    const p = (n) => String(n).padStart(2, '0');
    return h > 0 ? h + ':' + p(m) + ':' + p(s) : p(m) + ':' + p(s);
  }
  function fmtDate(ts) {
    const d = new Date((Number(ts) || 0) * 1000);
    if (isNaN(d.getTime()) || !ts) return '-';
    const p = (n) => String(n).padStart(2, '0');
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }
  function stateBadge(item) {
    const state = Number(item.state);
    let desc = String(item.state_desc || '').trim();
    // 真实列表接口对仅自己可见稿件会把 state_desc 返回成 "-50" 这样的数字，这里兜底成中文说明
    if (/^-?\d+$/.test(desc)) desc = '';
    if (state === 0) return '<span class="badge ok">' + esc(desc || '开放浏览') + '</span>';
    if (state === -50) return '<span class="badge self">' + esc(desc || '仅自己可见') + '</span>';
    if (desc.includes('未通过') || desc.includes('驳回')) return '<span class="badge fail">' + esc(desc) + '</span>';
    if (!desc) {
      const map = { '-60': '转码中', '-6': '修改内容待审核', '-30': '审核中' };
      desc = map[String(state)] || '处理中';
    }
    return '<span class="badge pending">' + esc(desc) + '</span>';
  }

  async function loadArchives(pn) {
    if (!S.status || (!S.status.logged_in && !S.status.mock)) {
      $('archiveList').innerHTML = '<div class="archive-empty">登录后查看已投稿件</div>';
      $('archivePager').innerHTML = '';
      return;
    }
    if (pn) S.archivePage.pn = pn;
    const qs = new URLSearchParams({
      pn: String(S.archivePage.pn), ps: String(S.archivePage.ps), status: S.archiveStatus,
    });
    if (S.sourceFilter) qs.set('client_type', S.sourceFilter);
    if (S.keyword) qs.set('keyword', S.keyword);
    $('archiveList').innerHTML = '<div class="archive-empty">加载中…</div>';
    $('archivePager').innerHTML = '';
    const res = await api('/api/archives?' + qs.toString());
    if (!res.ok) {
      $('archiveList').innerHTML = '<div class="archive-empty">' + esc(res.error || '加载失败') + '</div>';
      return;
    }
    S.archives = Array.isArray(res.items) ? res.items : [];
    S.archivePage = Object.assign({}, S.archivePage, res.page || {});
    renderArchives();
  }

  function renderArchives() {
    const wrap = $('archiveList');
    if (!S.archives.length) {
      wrap.innerHTML = '<div class="archive-empty">没有符合条件的稿件</div>';
    } else {
      wrap.innerHTML = S.archives.map((a) => {
        const tags = String(a.tag || '').split(',').map((t) => t.trim()).filter(Boolean);
        const coverUrl = a.cover ? (a.cover.startsWith('//') ? 'https:' + a.cover : a.cover) : '';
        const cover = coverUrl ? '<img src="' + esc(coverUrl) + '" alt="" referrerpolicy="no-referrer">' : '';
        const type = [a.parent_tname, a.typename].filter(Boolean).join(' / ');
        return '<div class="archive-card" data-aid="' + a.aid + '" data-bvid="' + esc(a.bvid) + '">'
          + '<div class="archive-cover">' + cover + '<span class="archive-duration">' + fmtDuration(a.duration) + '</span></div>'
          + '<div class="archive-body">'
          + '<h3 class="archive-title">' + esc(a.title) + '</h3>'
          + '<div class="archive-meta">'
          + (a.source_global ? '<span class="badge global">投稿来自 bilibili Global</span>' : '<span class="badge local">投稿来自哔哩哔哩</span>')
          + stateBadge(a)
          + (a.is_only_self && Number(a.state) !== -50 ? '<span class="badge self">仅自己可见</span>' : '')
          + '<span>' + fmtDate(a.ctime) + '</span>'
          + '<span>aid ' + a.aid + '</span>'
          + '<span>' + esc(a.bvid) + '</span>'
          + (type ? '<span>' + esc(type) + '</span>' : '')
          + (a.videos_count > 1 ? '<span>' + a.videos_count + ' P</span>' : '')
          + '</div>'
          + (a.desc ? '<p class="archive-desc">' + esc(a.desc) + '</p>' : '')
          + (tags.length ? '<div class="archive-tags">' + tags.slice(0, 10).map((t) => '<span>' + esc(t) + '</span>').join('') + '</div>' : '')
          + '<div class="archive-foot">'
          + '<div class="archive-stats"><span>播放 ' + fmtNum(a.views) + '</span><span>点赞 ' + fmtNum(a.likes) + '</span><span>投币 ' + fmtNum(a.coin) + '</span><span>收藏 ' + fmtNum(a.favorite) + '</span><span>评论 ' + fmtNum(a.reply) + '</span></div>'
          + '<div class="archive-actions">'
          + '<button class="btn-mini primary" type="button" data-edit-bvid="' + esc(a.bvid) + '">编辑</button>'
          + '<button class="btn-mini" type="button" data-season-bvid="' + esc(a.bvid) + '">加入合集</button>'
          + '<a class="btn-mini" href="https://www.bilibili.com/video/' + encodeURIComponent(a.bvid) + '" target="_blank" rel="noopener">查看</a>'
          + '</div></div></div></div>';
      }).join('');
    }
    const p = S.archivePage;
    $('archivePager').innerHTML = p.pages > 1
      ? '<button type="button" id="pgPrev"' + (p.pn <= 1 ? ' disabled' : '') + '>上一页</button>'
        + '<span>第 ' + p.pn + ' / ' + p.pages + ' 页 · 共 ' + p.total + ' 个稿件</span>'
        + '<button type="button" id="pgNext"' + (p.pn >= p.pages ? ' disabled' : '') + '>下一页</button>'
      : (p.total ? '<span>共 ' + p.total + ' 个稿件</span>' : '');
    const prev = $('pgPrev'), next = $('pgNext');
    if (prev) prev.addEventListener('click', () => loadArchives(S.archivePage.pn - 1));
    if (next) next.addEventListener('click', () => loadArchives(S.archivePage.pn + 1));
  }

  /* ---------------- 编辑稿件 ---------------- */
  function closeEditModal() {
    $('editModal').classList.add('hidden');
    S.edit = { bvid: null, coverData: null, data: null };
  }

  async function openEditModal(bvid) {
    S.edit = { bvid: null, coverData: null, data: null };
    $('editError').classList.add('hidden');
    const res = await api('/api/archive/view?bvid=' + encodeURIComponent(bvid));
    if (!res.ok) { toast(res.error || '加载稿件信息失败', 'error'); return; }
    if (!S.humanTypes.length) { try { await loadPre(); } catch (e) { /* ignore */ } }
    const d = res.data || {}; const arc = d.archive || {};
    S.edit = { bvid, coverData: null, data: d };
    $('editBvid').textContent = bvid + ' · aid ' + (arc.aid || '-');
    const ss = res.season_state || {};
    $('editTitleInfo').textContent = '当前状态：' + (arc.state_desc || '-') + '　·　'
      + (ss && ss.code ? (ss.msg || '合集状态异常') : (d.in_season ? '已在合集中' : '未加入合集'));
    $('editTitle').value = arc.title || '';
    $('editDesc').value = arc.desc || '';
    $('editTag').value = arc.tag || '';
    $('editDynamic').value = arc.dynamic || '';
    $('editOnlySelf').checked = Number(arc.is_only_self) === 1;
    $('editNoReprint').checked = Number(arc.no_reprint) === 1;
    $('editNoDisturbance').checked = Number(d.no_disturbance) === 1;
    $('editDynamicVideo').checked = Number(arc.dynamic_video) === 1;
    const cp = Number(arc.copyright) === 2 ? '2' : '1';
    const cpEl = document.querySelector('input[name="editCopyright"][value="' + cp + '"]');
    if (cpEl) cpEl.checked = true;
    $('editSource').value = arc.source || '';
    const sel = $('editHumanType');
    const ht = (arc.human_type2 && typeof arc.human_type2 === 'object') ? arc.human_type2 : {};
    const cur = typeof ht.id === 'number' ? ht.id : -1;
    let opts = '';
    if (S.humanTypes.length) {
      if (!(cur > 0)) opts += '<option value="-1">未选择（-1）</option>';
      if (cur > 0 && !S.humanTypes.some((t) => t.id === cur)) {
        opts += '<option value="' + cur + '">' + esc(ht.name || ('类型 ' + cur)) + ' (' + cur + ')</option>';
      }
      opts += S.humanTypes.map((t) => '<option value="' + t.id + '">' + esc(t.name) + ' (' + t.id + ')</option>').join('');
      sel.innerHTML = opts;
      sel.value = String(cur);
    } else {
      sel.innerHTML = '<option value="' + cur + '">当前：' + esc(ht.name || (cur > 0 ? ('类型 ' + cur) : '未选择')) + ' (' + cur + ')</option>';
      sel.value = String(cur);
    }
    $('editCoverInput').value = '';
    $('editCoverTip').textContent = '不选择则保持原封面';
    if (arc.cover) {
      $('editCoverImg').src = arc.cover.startsWith('//') ? 'https:' + arc.cover : arc.cover;
      $('editCoverImg').classList.remove('hidden');
      $('editCoverPlaceholder').classList.add('hidden');
    } else {
      $('editCoverImg').classList.add('hidden');
      $('editCoverImg').removeAttribute('src');
      $('editCoverPlaceholder').classList.remove('hidden');
    }
    $('editModal').classList.remove('hidden');
  }

  function onEditCoverPicked(file) {
    if (!file) return;
    if (!file.type.startsWith('image/')) { toast('请选择图片文件作为封面', 'error'); return; }
    if (file.size > 20 * 1024 * 1024) { toast('封面图片不能超过 20MB', 'error'); return; }
    const reader = new FileReader();
    reader.onload = () => {
      if (!S.edit) return;
      S.edit.coverData = reader.result;
      const img = $('editCoverImg');
      img.src = reader.result;
      img.classList.remove('hidden');
      $('editCoverPlaceholder').classList.add('hidden');
      $('editCoverTip').textContent = '新封面：' + file.name + '（' + formatSize(file.size) + '），保存后生效';
    };
    reader.readAsDataURL(file);
  }

  async function saveEdit() {
    if (!S.edit || !S.edit.bvid) return;
    const title = $('editTitle').value.trim();
    if (!title) { toast('标题不能为空', 'error'); return; }
    const tag = $('editTag').value.trim();
    if (!tag) { toast('至少填写一个标签', 'error'); return; }
    const copyright = Number(document.querySelector('input[name="editCopyright"]:checked').value);
    const source = $('editSource').value.trim();
    if (copyright === 2 && !source) { toast('转载稿件必须填写转载来源', 'error'); return; }
    const changes = {
      title,
      desc: $('editDesc').value,
      tag,
      human_type2: Number($('editHumanType').value),
      copyright,
      source,
      dynamic: $('editDynamic').value.trim(),
      is_only_self: $('editOnlySelf').checked ? 1 : 0,
      no_reprint: $('editNoReprint').checked ? 1 : 0,
      no_disturbance: $('editNoDisturbance').checked ? 1 : 0,
      dynamic_video: $('editDynamicVideo').checked ? 1 : 0,
    };
    const body = { bvid: S.edit.bvid, changes, lang: S.lang || null };
    if (S.edit.coverData) body.cover_data = S.edit.coverData;
    $('editSave').disabled = true;
    $('editSave').textContent = '保存中…';
    const res = await api('/api/archive/edit', body);
    $('editSave').disabled = false;
    $('editSave').textContent = '保存修改';
    if (!res.ok) {
      const msg = res.error || '保存失败';
      $('editError').textContent = msg;
      $('editError').classList.remove('hidden');
      toast(msg, 'error');
      return;
    }
    $('editError').classList.add('hidden');
    closeEditModal();
    toast('已提交修改，稿件将重新审核', 'ok');
    loadArchives();
  }

  /* ---------------- 加入合集（已有稿件） ---------------- */
  function closeSeasonModal() {
    $('seasonModal').classList.add('hidden');
    S.seasonTarget = null;
  }

  function renderSeasonDialogOptions() {
    const sel = $('seasonSelect');
    sel.innerHTML = '<option value="">请选择合集</option>' + S.seasons.map((s) =>
      '<option value="' + s.id + '">' + esc(s.title) + '（' + (s.ep_count || 0) + ' 集' + (s.is_pay ? ' · 付费' : '') + '）</option>').join('');
    $('seasonSectionField').classList.add('hidden');
    $('sectionSelect').innerHTML = '';
  }
  function onSeasonDialogChange() {
    const sid = Number($('seasonSelect').value) || 0;
    const season = S.seasons.find((s) => s.id === sid);
    const secs = (season && season.sections) || [];
    if (secs.length > 1) {
      $('sectionSelect').innerHTML = secs.map((sec) =>
        '<option value="' + sec.id + '">' + esc(sec.title) + '（' + sec.ep_count + ' 集）</option>').join('');
      $('seasonSectionField').classList.remove('hidden');
    } else {
      $('sectionSelect').innerHTML = secs.length ? '<option value="' + secs[0].id + '">' + esc(secs[0].title) + '</option>' : '';
      $('seasonSectionField').classList.add('hidden');
    }
  }
  function dialogSectionId() {
    const sid = Number($('seasonSelect').value) || 0;
    if (!sid) return 0;
    const val = Number($('sectionSelect').value) || 0;
    if (val) return val;
    const season = S.seasons.find((s) => s.id === sid);
    const secs = (season && season.sections) || [];
    return secs[0] ? secs[0].id : 0;
  }
  function showSeasonError(msg) {
    $('seasonError').textContent = msg;
    $('seasonError').classList.remove('hidden');
  }

  async function openSeasonModal(bvid) {
    if (!S.seasons.length) await loadSeasons();
    if (!S.seasons.length) { toast('没有可用合集（可先在 B 站创建合集）', 'error'); return; }
    const res = await api('/api/archive/view?bvid=' + encodeURIComponent(bvid));
    if (!res.ok) { toast(res.error || '加载稿件失败', 'error'); return; }
    const arc = (res.data && res.data.archive) || {};
    const audit = res.season_state || {};
    if (audit && audit.code && audit.code !== 0) {
      toast(audit.msg || '该稿件暂无法加入合集', 'error');
      return;
    }
    S.seasonTarget = { bvid, aid: arc.aid, title: arc.title || '' };
    $('seasonArchiveTitle').textContent = '稿件：' + (arc.title || bvid);
    $('seasonError').classList.add('hidden');
    renderSeasonDialogOptions();
    $('seasonModal').classList.remove('hidden');
  }

  async function confirmSeason() {
    if (!S.seasonTarget) return;
    const sectionId = dialogSectionId();
    if (!sectionId) { showSeasonError('请选择合集'); return; }
    $('seasonConfirm').disabled = true;
    $('seasonConfirm').textContent = '加入中…';
    const res = await api('/api/archive/season', { bvid: S.seasonTarget.bvid, section_id: sectionId });
    $('seasonConfirm').disabled = false;
    $('seasonConfirm').textContent = '确定加入';
    if (!res.ok) { showSeasonError(res.error || '加入合集失败'); return; }
    const title = S.seasonTarget.title;
    closeSeasonModal();
    toast('已加入合集：' + title, 'ok');
    loadArchives();
  }

  function init() {
    S.view = 'upload';
    S.archives = [];
    S.archivePage = { pn: 1, ps: 10, total: 0, pages: 1 };
    S.archiveStatus = 'is_pubing,pubed,not_pubed';
    S.sourceFilter = '';
    S.keyword = '';
    S.seasons = [];
    S.edit = { bvid: null, coverData: null, data: null };
    S.seasonTarget = null;
    bindEvents();
    renderFiles();
    renderTags();
    renderHumanTypes();
    renderUploadSeasons();
    updateCounters();
    updateLangUI();
    updatePreview();
    refreshStatus();
    loadPre();
    loadSeasons();
    if (location.hash === '#manage') switchView('manage');
    // 每 60 秒巡检一次登录态，失效时自动引导扫码
    setInterval(() => { if (!S.submitting) refreshStatus(); }, 60000);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
