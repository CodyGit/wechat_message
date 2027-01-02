/* date: 2026-12-30 17:25 */
/* author: cody */
/* description: 微信聊天记录查看器逻辑：会话列表、消息渲染、媒体展示、搜索 */

(function () {
  'use strict';

  var INDEX = window.__WM_INDEX__ || { account: {}, self: {}, contacts: {}, sessions: [] };
  var CONTACTS = INDEX.contacts || {};
  var SESSIONS = INDEX.sessions || [];
  var SELF = INDEX.self || {};
  var PAGE_SIZE = 200;
  var searchTimer;

  var state = {
    currentUser: null,
    currentSession: null,
    filter: '',
    messages: null,       // 当前会话的消息数组
    matches: [],
    pageEnd: 0,
    sessionFilter: ''
  };

  // ---------------- 工具函数 ----------------
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function displayName(username) {
    var c = CONTACTS[username];
    if (c && c.display_name) return c.display_name;
    return username || '';
  }

  function senderName(msg) {
    if (msg.is_self) return '我';
    if (msg.sender_name) return msg.sender_name;
    return displayName(msg.sender || '');
  }

  function pad2(n) { return n < 10 ? '0' + n : '' + n; }

  function fmtFull(ts) {
    if (!ts) return '';
    var d = new Date(ts * 1000);
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) +
      ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function fmtShort(ts) {
    if (!ts) return '';
    var d = new Date(ts * 1000);
    var now = new Date();
    if (d.toDateString() === now.toDateString()) {
      return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
    }
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' +
      pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function fmtSize(n) {
    if (n === null || n === undefined || isNaN(n)) return '';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1024 / 1024).toFixed(1) + ' MB';
  }

  function hashHue(text) {
    var h = 0;
    for (var i = 0; i < text.length; i++) {
      h = (h * 31 + text.charCodeAt(i)) >>> 0;
    }
    return h % 360;
  }

  function avatarNode(name, className) {
    var label = (name || '?').trim().charAt(0) || '?';
    var node = el('div', 'avatar ' + (className || ''));
    node.textContent = label;
    node.style.background = 'hsl(' + hashHue(name || '?') + ', 45%, 55%)';
    return node;
  }

  function safeHttpUrl(u) {
    if (!u) return null;
    return /^https?:\/\//i.test(u) ? u : null;
  }

  // ---------------- 会话列表 ----------------
  function renderSessions() {
    var list = document.getElementById('session-list');
    list.innerHTML = '';
    var q = state.sessionFilter.trim().toLowerCase();
    var shown = 0;

    SESSIONS.forEach(function (s) {
      var name = s.display_name || displayName(s.username) || s.username;
      if (q) {
        var hay = (name + ' ' + s.username + ' ' + (s.summary || '')).toLowerCase();
        if (hay.indexOf(q) < 0) return;
      }
      shown++;
      var item = el('div', 'session-item' + (state.currentUser === s.username ? ' active' : ''));
      item.appendChild(avatarNode(name));
      var main = el('div', 'session-main');
      var top = el('div', 'session-top');
      top.appendChild(el('span', 'session-name', name));
      top.appendChild(el('span', 'session-time', fmtShort(s.sort_time || s.last_time || 0)));
      main.appendChild(top);
      main.appendChild(el('div', 'session-summary', s.summary || ''));
      item.appendChild(main);
      item.addEventListener('click', function () { selectSession(s.username); });
      list.appendChild(item);
    });

    if (!shown) {
      list.appendChild(el('div', 'empty', q ? '没有匹配的会话' : '没有会话'));
    }
  }

  // ---------------- 会话选择与消息加载 ----------------
  function selectSession(username) {
    clearTimeout(searchTimer);
    state.currentUser = username;
    state.currentSession = SESSIONS.filter(function (s) { return s.username === username; })[0] || null;
    state.filter = '';
    state.messages = null;
    state.matches = [];
    document.getElementById('message-pager').hidden = true;
    document.getElementById('message-search').value = '';
    renderSessions();
    updateChatHeader();
    var list = document.getElementById('message-list');
    list.innerHTML = '';
    list.appendChild(el('div', 'empty', '正在加载消息…'));

    loadMessages(state.currentSession).then(function (messages) {
      if (state.currentUser !== username) return;
      state.messages = messages || [];
      filterMessages();
    }).catch(function (err) {
      if (state.currentUser !== username) return;
      list.innerHTML = '';
      list.appendChild(el('div', 'empty', '加载消息失败: ' + (err && err.message ? err.message : err)));
    });
  }

  function loadMessages(session) {
    if (!session) return Promise.resolve([]);
    var cached = window.__WM_MESSAGES && window.__WM_MESSAGES[session.username];
    if (cached) return Promise.resolve(cached.messages || []);
    return new Promise(function (resolve, reject) {
      if (!session.key) { reject(new Error('缺少消息数据 key')); return; }
      var script = document.createElement('script');
      script.src = 'data/messages/' + session.key + '.js';
      script.onload = function () {
        script.remove();
        var got = window.__WM_MESSAGES && window.__WM_MESSAGES[session.username];
        if (!got) { reject(new Error('消息数据为空')); return; }
        // 只保留当前会话的引用，切换时允许浏览器回收上一份数据。
        delete window.__WM_MESSAGES[session.username];
        resolve(got.messages || []);
      };
      script.onerror = function () {
        script.remove();
        reject(new Error('无法加载 ' + script.src));
      };
      document.head.appendChild(script);
    });
  }

  function updateChatHeader() {
    var title = document.getElementById('chat-title');
    var count = document.getElementById('chat-count');
    var s = state.currentSession;
    if (!s) {
      title.textContent = '选择一个会话';
      count.textContent = '';
      return;
    }
    title.textContent = s.display_name || displayName(s.username) || s.username;
    var n = state.messages ? state.messages.length : (s.message_count || 0);
    count.textContent = state.filter && state.messages
      ? ('匹配 ' + state.matches.length + ' / ' + n + ' 条')
      : (n ? (n + ' 条消息') : '');
  }

  // ---------------- 消息渲染 ----------------
  function matchesFilter(msg) {
    var parts = [msg.content || '', msg.raw || '', senderName(msg)];
    if (msg.data) {
      try { parts.push(JSON.stringify(msg.data)); } catch (e) { /* ignore */ }
    }
    return parts.join('\n').toLowerCase().indexOf(state.filter) >= 0;
  }

  function filterMessages() {
    state.filter = document.getElementById('message-search').value.trim().toLowerCase();
    state.matches = state.filter ? state.messages.filter(matchesFilter) : state.messages;
    state.pageEnd = state.matches.length;
    updateChatHeader();
    renderMessages();
  }

  function renderMessages(scrollToTop) {
    var list = document.getElementById('message-list');
    list.innerHTML = '';
    var total = state.matches.length;
    var start = Math.max(0, state.pageEnd - PAGE_SIZE);
    document.getElementById('message-pager').hidden = total <= PAGE_SIZE;
    if (!total) {
      list.appendChild(el('div', 'empty',
        state.messages.length ? '没有匹配的消息' : '这个会话还没有消息'));
      return;
    }
    document.getElementById('older').disabled = start === 0;
    document.getElementById('newer').disabled = state.pageEnd === total;
    document.getElementById('message-range').textContent =
      (start + 1) + '–' + state.pageEnd + ' / ' + total;
    var prevTs = 0;
    state.matches.slice(start, state.pageEnd).forEach(function (msg) {
      var ts = msg.timestamp || 0;
      if (!prevTs || ts - prevTs > 300) {
        list.appendChild(el('div', 'time-sep', fmtFull(ts)));
      }
      prevTs = ts;
      if (msg.type === 'system') {
        list.appendChild(el('div', 'system-msg', msg.content || ''));
        return;
      }
      list.appendChild(renderMessageRow(msg));
    });
    list.scrollTop = scrollToTop ? 0 : list.scrollHeight;
  }

  function renderMessageRow(msg) {
    var row = el('div', 'msg-row ' + (msg.is_self ? 'self' : 'other'));
    var name = senderName(msg);
    row.appendChild(avatarNode(name, 'msg-avatar'));
    var body = el('div', 'msg-body');
    var isGroup = state.currentSession && state.currentSession.is_group;
    if (!msg.is_self && isGroup) {
      body.appendChild(el('div', 'msg-sender', name));
    }
    var bubble = el('div', 'bubble');
    renderContent(bubble, msg);
    body.appendChild(bubble);
    row.appendChild(body);
    return row;
  }

  function placeholder(bubble, text) {
    bubble.appendChild(el('span', 'placeholder', text));
  }

  function renderContent(bubble, msg) {
    var media = msg.media || {};
    var path = media.path;
    var type = msg.type;

    if (type === 'text') {
      bubble.textContent = msg.content || '';
      return;
    }

    if (type === 'image') {
      if (path) {
        var img = document.createElement('img');
        img.className = 'chat-img';
        img.loading = 'lazy';
        img.src = path;
        img.alt = '图片';
        img.addEventListener('click', function () { openLightbox(path); });
        bubble.appendChild(img);
      } else {
        placeholder(bubble, '[图片]（本地没有缓存）');
      }
      return;
    }

    if (type === 'video') {
      if (path) {
        var video = document.createElement('video');
        video.controls = true;
        video.preload = 'metadata';
        video.src = path;
        bubble.appendChild(video);
      } else {
        placeholder(bubble, '[视频]（本地没有缓存）');
      }
      return;
    }

    if (type === 'voice') {
      if (path) {
        var audio = document.createElement('audio');
        audio.controls = true;
        audio.preload = 'none';
        audio.src = path;
        bubble.appendChild(audio);
      } else {
        placeholder(bubble, '[语音]（本地没有缓存）');
      }
      return;
    }

    if (type === 'file') {
      var card = el('div', 'file-card');
      var fileName = media.name || msg.content || '文件';
      card.appendChild(el('div', 'file-name', fileName));
      var meta = fmtSize(media.size);
      card.appendChild(el('div', 'file-meta', meta || '文件'));
      if (path) {
        var a = document.createElement('a');
        a.href = path;
        a.target = '_blank';
        a.textContent = '打开文件';
        card.appendChild(a);
      } else {
        card.appendChild(el('div', 'file-meta', '本地没有缓存'));
      }
      bubble.appendChild(card);
      return;
    }

    if (type === 'link') {
      var lc = el('div', 'link-card');
      var d = msg.data || {};
      if (msg.content) lc.appendChild(el('div', 'link-title', msg.content));
      if (d.des) lc.appendChild(el('div', 'link-desc', d.des));
      var url = safeHttpUrl(d.url);
      if (url) {
        var la = document.createElement('a');
        la.href = url;
        la.target = '_blank';
        la.rel = 'noopener noreferrer';
        la.textContent = url;
        la.className = 'link-url';
        lc.appendChild(la);
      }
      bubble.appendChild(lc);
      return;
    }

    if (type === 'quote') {
      bubble.appendChild(document.createTextNode(msg.content || '[引用消息]'));
      var q = (msg.data || {}).quote || {};
      if (q.content) {
        var qb = el('div', 'quote-block');
        qb.appendChild(el('div', 'quote-name',
          '引用 ' + (q.displayname || q.sender || '')));
        qb.appendChild(document.createTextNode(q.content));
        bubble.appendChild(qb);
      }
      return;
    }

    if (type === 'forward') {
      var details = document.createElement('details');
      details.className = 'forward-card';
      var summary = document.createElement('summary');
      summary.textContent = msg.content || '[聊天记录]';
      details.appendChild(summary);
      var items = (msg.data || {}).items || [];
      items.forEach(function (it) {
        details.appendChild(el('div', 'forward-item', it));
      });
      bubble.appendChild(details);
      return;
    }

    // emoji / location / card / call / app / other
    bubble.textContent = msg.content || '[' + type + ']';
  }

  // ---------------- 灯箱 ----------------
  function openLightbox(src) {
    var box = document.getElementById('lightbox');
    var img = document.getElementById('lightbox-img');
    img.src = src;
    box.hidden = false;
  }

  function initLightbox() {
    var box = document.getElementById('lightbox');
    box.addEventListener('click', function () {
      box.hidden = true;
      document.getElementById('lightbox-img').src = '';
    });
  }

  // ---------------- 初始化 ----------------
  function init() {
    var meName = SELF.display_name || SELF.username || (INDEX.account && INDEX.account.nickname) || '微信';
    var meAvatar = document.getElementById('me-avatar');
    meAvatar.textContent = (meName || '?').trim().charAt(0) || '?';
    meAvatar.style.background = 'hsl(' + hashHue(meName) + ', 45%, 55%)';
    document.getElementById('me-name').textContent = meName;
    document.getElementById('me-sub').textContent =
      (INDEX.account && INDEX.account.export_time) ? ('导出时间 ' + INDEX.account.export_time) : '';

    document.getElementById('session-search').addEventListener('input', function (e) {
      state.sessionFilter = e.target.value || '';
      renderSessions();
    });

    document.getElementById('message-search').addEventListener('input', function () {
      clearTimeout(searchTimer);
      if (state.messages) searchTimer = setTimeout(filterMessages, 150);
    });
    document.getElementById('older').addEventListener('click', function () {
      state.pageEnd -= PAGE_SIZE;
      renderMessages();
    });
    document.getElementById('newer').addEventListener('click', function () {
      state.pageEnd += PAGE_SIZE;
      renderMessages(true);
    });

    initLightbox();
    renderSessions();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
