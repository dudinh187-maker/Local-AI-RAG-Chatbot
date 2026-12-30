(() => {
  const dtFmt = new Intl.DateTimeFormat('vi-VN', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit'
  });

  const timeShortFmt = new Intl.DateTimeFormat('vi-VN', {
    hour: '2-digit',
    minute: '2-digit',
    day: '2-digit',
    month: '2-digit'
  });

  const numFmt = new Intl.NumberFormat('vi-VN');

  const authScreen = document.getElementById('auth-screen');
  const adminShell = document.getElementById('admin-shell');
  const sidebarBackdrop = document.getElementById('sidebar-backdrop');
  const sidebarCollapseBtn = document.getElementById('sidebar-collapse-btn');
  const mobileMenuBtn = document.getElementById('mobile-menu-btn');
  const sidebarBrandLink = document.getElementById('sidebar-brand-link');

  const workspaceTitle = document.getElementById('workspace-title');
  const workspaceSubtitle = document.getElementById('workspace-subtitle');

  const loginForm = document.getElementById('login-form');
  const loginUsername = document.getElementById('login-username');
  const loginPassword = document.getElementById('login-password');
  const passwordToggle = document.getElementById('password-toggle');
  const loginError = document.getElementById('login-error');
  const loginSubmitBtn = document.getElementById('login-submit-btn');

  const refreshBtn = document.getElementById('refresh-btn');
  const logoutBtn = document.getElementById('logout-btn');
  const adminToast = document.getElementById('admin-toast');

  const statusDbDriver = document.getElementById('status-db-driver');
  const statusPgBridge = document.getElementById('status-pg-bridge');
  const statusAi = document.getElementById('status-ai');

  // Overview DOM
  const kpiNew = document.getElementById('kpi-new');
  const kpiTotal = document.getElementById('kpi-total');
  const kpiProgressSub = document.getElementById('kpi-progress-sub');
  const kpiChats = document.getElementById('kpi-chats');
  const kpiChatsSub = document.getElementById('kpi-chats-sub');
  const kpiRagVectors = document.getElementById('kpi-rag-vectors');
  const kpiSubscribersSub = document.getElementById('kpi-subscribers-sub');

  const dotPg = document.getElementById('dot-pg');
  const overviewPgTitle = document.getElementById('overview-pg-title');
  const overviewPgMeta = document.getElementById('overview-pg-meta');
  const dotLlm = document.getElementById('dot-llm');
  const overviewLlmTitle = document.getElementById('overview-llm-title');
  const overviewLlmMeta = document.getElementById('overview-llm-meta');
  const dotEmbed = document.getElementById('dot-embed');
  const overviewEmbedTitle = document.getElementById('overview-embed-title');
  const overviewEmbedMeta = document.getElementById('overview-embed-meta');
  const overviewRecentLeads = document.getElementById('overview-recent-leads');
  const overviewRecentChats = document.getElementById('overview-recent-chats');

  const badgeConsultations = document.getElementById('badge-consultations');
  const badgeChats = document.getElementById('badge-chats');
  const badgePlans = document.getElementById('badge-plans');
  const badgeRag = document.getElementById('badge-rag');
  const badgeSubscribers = document.getElementById('badge-subscribers');

  const tabs = Array.from(document.querySelectorAll('.admin-tab'));
  const panels = {
    overview: document.getElementById('panel-overview'),
    consultations: document.getElementById('panel-consultations'),
    chats: document.getElementById('panel-chats'),
    plans: document.getElementById('panel-plans'),
    rag: document.getElementById('panel-rag'),
    subscribers: document.getElementById('panel-subscribers')
  };

  const TAB_META = {
    overview: {
      title: 'Tổng quan hệ thống',
      subtitle: 'Giám sát thời gian thực CSDL PostgreSQL 8 bảng, Ollama AI & hoạt động CSKH'
    },
    consultations: {
      title: 'Phiếu yêu cầu tư vấn',
      subtitle: 'Quản lý danh sách khách hàng đăng ký từ biểu mẫu Web và khung Live Chat'
    },
    chats: {
      title: 'Hội thoại AI RAG (CSKH)',
      subtitle: 'Theo dõi lịch sử chat đa lượt, nguồn trích dẫn và tóm tắt nhanh bằng Ollama'
    },
    plans: {
      title: 'Bảng giá dịch vụ SQL (service_plans)',
      subtitle: 'Danh mục 20 gói hạ tầng chuẩn phục vụ truy vấn giá chính xác cho AI'
    },
    rag: {
      title: 'Kho tri thức & Vector RAG',
      subtitle: 'Quản lý tài liệu phê duyệt (rag_documents) và vector 1024 chiều BGE-M3 (rag_chunks)'
    },
    subscribers: {
      title: 'Email đăng ký nhận bản tin',
      subtitle: 'Danh sách khách hàng theo dõi thông báo khuyến mãi và bảo trì hạ tầng'
    }
  };

  const searchConsultations = document.getElementById('search-consultations');
  const filterStatus = document.getElementById('filter-status');
  const filterService = document.getElementById('filter-service');
  const consultationsTbody = document.getElementById('consultations-tbody');
  const consultationsEmpty = document.getElementById('consultations-empty');

  // 2-Column CSKH Chat DOM
  const searchChats = document.getElementById('search-chats');
  const chatsList = document.getElementById('chats-list');
  const chatsEmpty = document.getElementById('chats-empty');
  const chatActiveTitle = document.getElementById('chat-active-title');
  const chatActiveMeta = document.getElementById('chat-active-meta');
  const summarizeChatBtn = document.getElementById('summarize-chat-btn');
  const chatSummaryBox = document.getElementById('chat-summary-box');
  const chatSummaryModel = document.getElementById('chat-summary-model');
  const chatSummaryText = document.getElementById('chat-summary-text');
  const chatSummaryExtracted = document.getElementById('chat-summary-extracted');
  const chatSummaryActions = document.getElementById('chat-summary-actions');
  const closeSummaryBtn = document.getElementById('close-summary-btn');
  const chatThreadMessages = document.getElementById('chat-thread-messages');

  const searchPlans = document.getElementById('search-plans');
  const filterPlanCat = document.getElementById('filter-plan-cat');
  const plansTbody = document.getElementById('plans-tbody');
  const importPlansCsvBtn = document.getElementById('import-plans-csv-btn');
  const importPlansCsvInput = document.getElementById('import-plans-csv-input');
  const restoreClean48Btn = document.getElementById('restore-clean-48-btn');

  const ragDocForm = document.getElementById('rag-doc-form');
  const ragInputMode = document.getElementById('rag-input-mode');
  const ragFileFields = document.getElementById('rag-file-fields');
  const ragTextFields = document.getElementById('rag-text-fields');
  const ragDocumentFile = document.getElementById('rag-document-file');
  const ragOverwriteWrap = document.getElementById('rag-overwrite-wrap');
  const ragOverwriteDup = document.getElementById('rag-overwrite-dup');
  const ragBatchProgress = document.getElementById('rag-batch-progress');
  const ragFileName = document.getElementById('rag-file-name');
  const ragDocStatus = document.getElementById('rag-doc-status');
  const ragDocContent = document.getElementById('rag-doc-content');
  const ragDocError = document.getElementById('rag-doc-error');
  const ragDocSubmit = document.getElementById('rag-doc-submit');
  const ragReplacementNote = document.getElementById('rag-replacement-note');
  const ragCancelReplacement = document.getElementById('rag-cancel-replacement');
  let ragReplacement = null;
  const syncVectorsBtn = document.getElementById('sync-vectors-btn');
  const ragDocsTbody = document.getElementById('rag-docs-tbody');
  const searchChunks = document.getElementById('search-chunks');
  const ragChunksList = document.getElementById('rag-chunks-list');

  const searchSubscribers = document.getElementById('search-subscribers');
  const subscribersTbody = document.getElementById('subscribers-tbody');
  const subscribersEmpty = document.getElementById('subscribers-empty');
  const copyEmailsBtn = document.getElementById('copy-emails-btn');

  const confirmBackdrop = document.getElementById('confirm-backdrop');
  const confirmDialog = document.getElementById('confirm-dialog');
  const confirmDesc = document.getElementById('confirm-desc');
  const confirmCancelBtn = document.getElementById('confirm-cancel-btn');
  const confirmDeleteBtn = document.getElementById('confirm-delete-btn');

  let state = {
    consultations: [],
    chats: [],
    chatSessions: [],
    subscribers: [],
    servicePlans: [],
    ragDocuments: [],
    ragChunks: [],
    diagnostics: null,
    ragEngine: null
  };

  let selectedChatSessionId = null;
  const cachedSummaries = new Map();
  let pendingDeleteAction = null;
  let lastDeleteTrigger = null;
  let toastTimer = null;

  function formatTime(isoStr) {
    if (!isoStr) return '—';
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return isoStr;
    return dtFmt.format(d);
  }

  function formatShortTime(isoStr) {
    if (!isoStr) return '—';
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return isoStr;
    return timeShortFmt.format(d);
  }

  function showToast(message) {
    if (!adminToast) return;
    adminToast.textContent = message;
    adminToast.hidden = false;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      adminToast.hidden = true;
    }, 3600);
  }

  function showAuthView(authenticated) {
    if (authScreen) authScreen.hidden = authenticated;
    if (adminShell) adminShell.hidden = !authenticated;
  }

  /* --------------------------------------------------------------------------
     1. Sidebar Collapse & Mobile Drawer Controls
     -------------------------------------------------------------------------- */
  function setMobileSidebarOpen(open) {
    if (!adminShell || !sidebarBackdrop) return;
    adminShell.classList.toggle('is-mobile-sidebar-open', open);
    sidebarBackdrop.hidden = !open;
  }

  sidebarCollapseBtn?.addEventListener('click', () => {
    if (!adminShell) return;
    const collapsed = adminShell.classList.toggle('is-sidebar-collapsed');
    try {
      localStorage.setItem('168w_sidebar_collapsed', collapsed ? '1' : '0');
    } catch {
      /* Ignore storage error */
    }
  });

  try {
    if (localStorage.getItem('168w_sidebar_collapsed') === '1' && adminShell) {
      adminShell.classList.add('is-sidebar-collapsed');
    }
  } catch {
    /* Ignore */
  }

  mobileMenuBtn?.addEventListener('click', () => {
    const open = !adminShell?.classList.contains('is-mobile-sidebar-open');
    setMobileSidebarOpen(open);
  });

  sidebarBackdrop?.addEventListener('click', () => setMobileSidebarOpen(false));

  sidebarBrandLink?.addEventListener('click', (e) => {
    e.preventDefault();
    selectTab('overview', true);
  });

  /* --------------------------------------------------------------------------
     2. Login / Logout
     -------------------------------------------------------------------------- */
  passwordToggle?.addEventListener('click', () => {
    if (!loginPassword) return;
    const isPassword = loginPassword.type === 'password';
    loginPassword.type = isPassword ? 'text' : 'password';
    passwordToggle.textContent = isPassword ? 'Ẩn' : 'Hiện';
  });

  loginForm?.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!loginSubmitBtn) return;

    const username = String(loginUsername?.value || '').trim();
    const password = String(loginPassword?.value || '');

    if (!username || !password) {
      if (loginError) {
        loginError.textContent = 'Vui lòng nhập đầy đủ tài khoản và mật khẩu quản trị.';
        loginError.hidden = false;
      }
      return;
    }

    if (loginError) loginError.hidden = true;
    loginSubmitBtn.disabled = true;
    loginSubmitBtn.textContent = 'Đang xác thực…';

    try {
      const res = await fetch('/api/admin/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password })
      });
      const data = await res.json();

      if (!res.ok || !data.ok) {
        if (loginError) {
          loginError.textContent = data.message || 'Đăng nhập thất bại. Vui lòng kiểm tra lại.';
          loginError.hidden = false;
        }
      } else {
        loginForm.reset();
        showAuthView(true);
        await loadOverview();
      }
    } catch {
      if (loginError) {
        loginError.textContent = 'Không thể kết nối máy chủ. Vui lòng thử lại.';
        loginError.hidden = false;
      }
    } finally {
      loginSubmitBtn.disabled = false;
      loginSubmitBtn.textContent = 'Đăng nhập hệ thống';
    }
  });

  logoutBtn?.addEventListener('click', async () => {
    try {
      await fetch('/api/admin/logout', { method: 'POST' });
    } catch {
      /* Ignore */
    }
    showAuthView(false);
    loginUsername?.focus();
  });

  /* --------------------------------------------------------------------------
     3. Left-Sidebar Navigation (?tab=...)
     -------------------------------------------------------------------------- */
  let runtimeRequest = null;

  function loadRuntimeMetrics() {
    const label = document.getElementById('overview-runtime');
    if (!label || adminShell?.hidden || panels.overview?.hidden || document.hidden || runtimeRequest) return;
    runtimeRequest = fetch('/api/admin/runtime')
      .then(async (response) => {
        if (!response.ok) return;
        const data = await response.json();
        const gib = (bytes) => new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 1 }).format(bytes / 2 ** 30);
        const current = data.loadedModels?.map((model) => model.name).join(', ');
        const usage = 'CPU ' + data.cpuPercent + '% · RAM ' + gib(data.memoryUsedBytes) + '/' + gib(data.memoryTotalBytes) + ' GiB';
        label.textContent = current ? usage + ' · Đang nạp ' + current : usage;
      })
      .catch(() => {})
      .finally(() => { runtimeRequest = null; });
  }

  window.setInterval(loadRuntimeMetrics, 8000);

  function selectTab(tabKey, syncUrl = true) {
    const validKey = panels[tabKey] ? tabKey : 'overview';
    tabs.forEach((btn) => {
      const active = btn.dataset.tab === validKey;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
      btn.setAttribute('tabindex', active ? '0' : '-1');
    });

    Object.entries(panels).forEach(([key, panel]) => {
      if (panel) panel.hidden = key !== validKey;
    });

    const meta = TAB_META[validKey] || TAB_META.overview;
    if (workspaceTitle) workspaceTitle.textContent = meta.title;
    if (workspaceSubtitle) workspaceSubtitle.textContent = meta.subtitle;

    setMobileSidebarOpen(false);
    if (validKey === 'overview') loadRuntimeMetrics();

    if (syncUrl) {
      const url = new URL(window.location.href);
      if (validKey === 'overview') {
        url.searchParams.delete('tab');
      } else {
        url.searchParams.set('tab', validKey);
      }
      window.history.replaceState({}, '', url);
    }
  }

  tabs.forEach((btn, idx) => {
    btn.addEventListener('click', () => selectTab(btn.dataset.tab, true));
    btn.addEventListener('keydown', (e) => {
      if (!['ArrowDown', 'ArrowUp'].includes(e.key)) return;
      e.preventDefault();
      const nextIdx =
        e.key === 'ArrowDown' ? (idx + 1) % tabs.length : (idx - 1 + tabs.length) % tabs.length;
      selectTab(tabs[nextIdx].dataset.tab, true);
      tabs[nextIdx].focus();
    });
  });

  document.querySelectorAll('[data-jump-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      selectTab(btn.getAttribute('data-jump-tab'), true);
    });
  });

  const initTab = new URLSearchParams(window.location.search).get('tab');
  selectTab(initTab || 'overview', false);

  /* --------------------------------------------------------------------------
     4. Render Diagnostics & Overview Dashboard
     -------------------------------------------------------------------------- */
  function renderDiagnostics(diagnostics, ragEngine) {
    if (statusDbDriver && diagnostics) {
      statusDbDriver.textContent = `CSDL: ${diagnostics.activeDriver}`;
      statusDbDriver.classList.add('is-online');
    }
    if (statusPgBridge && diagnostics?.postgresBridge) {
      const pg = diagnostics.postgresBridge;
      statusPgBridge.textContent = pg.available
        ? `PostgreSQL :${pg.port} · ${pg.database}`
        : `PostgreSQL :${pg.port} · Mất kết nối`;
      statusPgBridge.classList.toggle('is-online', Boolean(pg.available));

      if (dotPg) dotPg.classList.toggle('is-online', Boolean(pg.available));
      if (overviewPgTitle) overviewPgTitle.textContent = `PostgreSQL (${pg.database})`;
      if (overviewPgMeta) {
        const tc = diagnostics.tableCounts || {};
        overviewPgMeta.textContent = pg.available
          ? `Đang kết nối cổng :${pg.port} · ${tc.service_plans || 20} gói SQL · ${tc.approved_documents || 0} tài liệu RAG`
          : 'Không kết nối được PostgreSQL cục bộ';
      }
    }

    if (!ragEngine) return;

    if (ragEngine.provider === 'ollama') {
      const ol = ragEngine.ollama || {};
      if (statusAi) {
        statusAi.textContent = ol.available
          ? `Ollama: ${ragEngine.generationModel}${ol.hasBgeM3 ? ' + bge-m3' : ''}`
          : 'Ollama: Chưa kết nối';
        statusAi.classList.toggle('is-online', Boolean(ol.available && ol.hasQwen));
      }

      if (dotLlm) dotLlm.classList.toggle('is-online', Boolean(ol.available && ol.hasQwen));
      if (overviewLlmTitle) overviewLlmTitle.textContent = `Ollama LLM (${ragEngine.generationModel})`;
      if (overviewLlmMeta) {
        overviewLlmMeta.textContent =
          ol.available && ol.hasQwen
            ? `Trực tuyến tại ${ragEngine.ollamaBaseUrl} · Sinh câu trả lời đa lượt dựa trên CSDL`
            : `Chưa sẵn sàng model ${ragEngine.generationModel} tại ${ragEngine.ollamaBaseUrl}`;
      }

      const tc = diagnostics?.tableCounts || {};
      if (dotEmbed) dotEmbed.classList.toggle('is-online', Boolean(ol.available && ol.hasBgeM3));
      if (overviewEmbedTitle) overviewEmbedTitle.textContent = `Vector ${ragEngine.embeddingModel} (1024 chiều)`;
      if (overviewEmbedMeta) {
        overviewEmbedMeta.textContent = ol.hasBgeM3
          ? `Đã nhúng vector ${tc.vector_chunks || 0}/${tc.rag_chunks || 0} đoạn chunk trong bảng rag_chunks`
          : 'Đang dùng tìm kiếm từ khóa BM25 (chưa bật BGE-M3)';
      }
    } else if (ragEngine.provider === 'openai') {
      const ai = ragEngine.openai || {};
      if (statusAi) {
        statusAi.textContent = `OpenAI (${ai.model})`;
        statusAi.classList.toggle('is-online', ai.available === true);
      }
    }
  }

  function renderOverviewLists() {
    if (overviewRecentLeads) {
      overviewRecentLeads.innerHTML = '';
      const topLeads = state.consultations.slice(0, 5);
      if (topLeads.length === 0) {
        overviewRecentLeads.innerHTML = '<p class="empty-state__desc">Chưa có phiếu yêu cầu tư vấn nào.</p>';
      } else {
        topLeads.forEach((item) => {
          const row = document.createElement('div');
          row.className = 'recent-item recent-item--clickable';
          row.addEventListener('click', () => selectTab('consultations', true));

          const main = document.createElement('div');
          main.className = 'recent-item__main';
          const title = document.createElement('strong');
          title.className = 'recent-item__title';
          title.textContent = `${item.fullName} · ${item.phone}`;
          const sub = document.createElement('span');
          sub.className = 'recent-item__sub';
          sub.textContent = `${item.ticketCode} · ${item.service} · ${formatShortTime(item.createdAt)}`;
          main.append(title, sub);

          const badge = document.createElement('span');
          badge.className = 'service-pill';
          badge.textContent =
            item.status === 'closed' ? 'Đã hoàn tất' : item.status === 'contacted' ? 'Đang tư vấn' : 'Mới';

          row.append(main, badge);
          overviewRecentLeads.appendChild(row);
        });
      }
    }

    if (overviewRecentChats) {
      overviewRecentChats.innerHTML = '';
      const topSessions = state.chatSessions.slice(0, 5);
      if (topSessions.length === 0) {
        overviewRecentChats.innerHTML = '<p class="empty-state__desc">Chưa có phiên hội thoại AI nào.</p>';
      } else {
        topSessions.forEach((sess) => {
          const lastUserMsg = [...sess.messages].reverse().find((m) => m.role === 'user');
          const row = document.createElement('div');
          row.className = 'recent-item recent-item--clickable';
          row.addEventListener('click', () => {
            selectedChatSessionId = sess.sessionId;
            selectTab('chats', true);
            renderChats();
          });

          const main = document.createElement('div');
          main.className = 'recent-item__main';
          const title = document.createElement('strong');
          title.className = 'recent-item__title';
          title.textContent = sess.lead
            ? `${sess.lead.phone} (${sess.lead.ticketCode})`
            : `Phiên: ${sess.sessionId}`;
          const sub = document.createElement('span');
          sub.className = 'recent-item__sub';
          sub.textContent = lastUserMsg ? lastUserMsg.content : 'Cuộc trò chuyện khách hàng';
          main.append(title, sub);

          const count = document.createElement('span');
          count.className = 'cskh-mini-badge';
          count.textContent = `${sess.messages.length} tin`;

          row.append(main, count);
          overviewRecentChats.appendChild(row);
        });
      }
    }
  }

  /* --------------------------------------------------------------------------
     5. Render Consultations Table
     -------------------------------------------------------------------------- */
  function renderConsultations() {
    if (!consultationsTbody || !consultationsEmpty) return;

    const q = String(searchConsultations?.value || '').trim().toLowerCase();
    const statusFilter = filterStatus?.value || 'all';
    const serviceFilter = filterService?.value || 'all';

    const filtered = state.consultations.filter((item) => {
      if (statusFilter !== 'all' && (item.status || 'new') !== statusFilter) return false;
      if (serviceFilter !== 'all' && item.service !== serviceFilter) return false;
      if (!q) return true;
      const hay = [
        item.ticketCode,
        item.fullName,
        item.phone,
        item.email,
        item.service,
        item.note,
        item.adminNote
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return hay.includes(q);
    });

    consultationsTbody.innerHTML = '';
    consultationsEmpty.hidden = filtered.length > 0;

    filtered.forEach((item) => {
      const tr = document.createElement('tr');

      const tdCode = document.createElement('td');
      const codeEl = document.createElement('span');
      codeEl.className = 'ticket-code';
      codeEl.textContent = item.ticketCode || '—';
      const timeEl = document.createElement('span');
      timeEl.className = 'cell-time';
      timeEl.textContent = formatTime(item.createdAt);
      tdCode.append(codeEl, timeEl);

      const tdCustomer = document.createElement('td');
      const nameEl = document.createElement('strong');
      nameEl.className = 'customer-name';
      nameEl.textContent = item.fullName || 'Khách hàng';
      tdCustomer.appendChild(nameEl);

      if (item.phone) {
        const phoneLink = document.createElement('a');
        phoneLink.className = 'customer-contact';
        phoneLink.href = `tel:${item.phone}`;
        phoneLink.textContent = item.phone;
        tdCustomer.appendChild(phoneLink);
      }
      if (item.email) {
        const emailLink = document.createElement('a');
        emailLink.className = 'customer-contact';
        emailLink.href = `mailto:${item.email}`;
        emailLink.textContent = item.email;
        tdCustomer.appendChild(emailLink);
      }

      const tdService = document.createElement('td');
      const pill = document.createElement('span');
      pill.className = 'service-pill';
      pill.textContent = item.service || 'Cloud Server';
      tdService.appendChild(pill);

      const tdNotes = document.createElement('td');
      const demandP = document.createElement('p');
      demandP.className = 'demand-text';
      demandP.textContent = item.note || 'Không có ghi chú cấu hình ban đầu.';

      const noteRow = document.createElement('div');
      noteRow.className = 'admin-note-row';
      const noteInput = document.createElement('input');
      noteInput.type = 'text';
      noteInput.className = 'admin-note-input';
      noteInput.placeholder = 'Ghi chú nội bộ…';
      noteInput.value = item.adminNote || '';
      noteInput.setAttribute('aria-label', `Ghi chú nội bộ cho mã ${item.ticketCode}`);

      const saveNoteBtn = document.createElement('button');
      saveNoteBtn.type = 'button';
      saveNoteBtn.className = 'admin-note-save';
      saveNoteBtn.textContent = 'Lưu';
      saveNoteBtn.addEventListener('click', () => {
        updateConsultation(item.ticketCode, { adminNote: noteInput.value });
      });

      noteRow.append(noteInput, saveNoteBtn);
      tdNotes.append(demandP, noteRow);

      const tdStatus = document.createElement('td');
      const select = document.createElement('select');
      const currentStatus = item.status || 'new';
      select.className = `status-select status-select--${currentStatus}`;
      select.setAttribute('aria-label', `Trạng thái xử lý mã ${item.ticketCode}`);

      [
        ['new', 'Mới tiếp nhận'],
        ['contacted', 'Đang tư vấn'],
        ['closed', 'Đã hoàn tất']
      ].forEach(([val, label]) => {
        const opt = document.createElement('option');
        opt.value = val;
        opt.textContent = label;
        opt.selected = val === currentStatus;
        select.appendChild(opt);
      });

      select.addEventListener('change', () => {
        select.className = `status-select status-select--${select.value}`;
        updateConsultation(item.ticketCode, { status: select.value });
      });
      tdStatus.appendChild(select);

      const tdAction = document.createElement('td');
      const delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'delete-row-btn';
      delBtn.textContent = 'Xóa';
      delBtn.addEventListener('click', () => {
        openConfirmDialog(
          `Bạn chắc chắn muốn xóa phiếu ${item.ticketCode} của khách hàng "${item.fullName}"?`,
          async () => {
            const res = await fetch(`/api/admin/consultations/${encodeURIComponent(item.ticketCode)}`, {
              method: 'DELETE'
            });
            if (res.ok) {
              await loadOverview(false);
              showToast(`Đã xóa phiếu ${item.ticketCode}.`);
            }
          },
          delBtn
        );
      });
      tdAction.appendChild(delBtn);

      tr.append(tdCode, tdCustomer, tdService, tdNotes, tdStatus, tdAction);
      consultationsTbody.appendChild(tr);
    });
  }

  /* --------------------------------------------------------------------------
     6. Render 2-Column CSKH Chat Workspace & Ollama Summary
     -------------------------------------------------------------------------- */
  function appendChatInline(parent, text) {
    const parts = String(text || '').split(/(\*\*(?:(?!\*\*).)+\*\*|\x60[^\x60]+\x60)/g);
    for (const part of parts) {
      if (!part) continue;
      const bold = part.length > 4 && part.startsWith('**') && part.endsWith('**');
      const code = part.length > 2 && part.charCodeAt(0) === 96 && part.charCodeAt(part.length - 1) === 96;
      if (bold || code) {
        const element = document.createElement(bold ? 'strong' : 'code');
        element.textContent = bold ? part.slice(2, -2) : part.slice(1, -1);
        parent.appendChild(element);
      } else {
        parent.appendChild(document.createTextNode(part));
      }
    }
  }

  function renderChatAnswer(bubble, text) {
    const lines = String(text || '').split(/\r?\n/);
    const columns = (line) => line.trim().replace(/^\||\|$/g, '').split('|').map((cell) => cell.trim());
    let list = null;
    for (let index = 0; index < lines.length; index += 1) {
      const line = lines[index];
      const cells = columns(line);
      const divider = columns(lines[index + 1] || '');
      if (cells.length > 1 && divider.length === cells.length && divider.every((cell) => /^:?-{3,}:?$/.test(cell))) {
        list = null;
        const scroll = document.createElement('div');
        scroll.className = 'cskh-table-scroll';
        const table = document.createElement('table');
        const header = table.createTHead().insertRow();
        for (const label of cells) {
          const cell = document.createElement('th');
          cell.scope = 'col';
          appendChatInline(cell, label);
          header.appendChild(cell);
        }
        const body = table.createTBody();
        index += 1;
        while (index + 1 < lines.length && lines[index + 1].includes('|')) {
          const row = columns(lines[index + 1]);
          if (row.length !== cells.length) break;
          index += 1;
          const tr = body.insertRow();
          for (const value of row) appendChatInline(tr.insertCell(), value);
        }
        scroll.appendChild(table);
        bubble.appendChild(scroll);
        continue;
      }

      const item = line.match(/^\s*(?:([-*+•])|(\d+)[.)])\s+(.+)$/);
      if (item) {
        const type = item[2] ? 'OL' : 'UL';
        if (list?.tagName !== type) {
          list = document.createElement(type.toLowerCase());
          if (item[2]) list.start = Number(item[2]);
          bubble.appendChild(list);
        }
        const entry = document.createElement('li');
        appendChatInline(entry, item[3]);
        list.appendChild(entry);
        continue;
      }

      list = null;
      if (!line.trim()) {
        bubble.appendChild(document.createElement('br'));
      } else {
        const block = document.createElement('div');
        appendChatInline(block, line);
        bubble.appendChild(block);
      }
    }
  }

  function dedupeSources(sources) {
    if (!Array.isArray(sources)) return [];
    const deduped = [];
    const indexByKey = new Map();
    for (const s of sources) {
      if (!s || typeof s !== 'object') continue;
      const rawName = String(s.file_name || '').replace(/\s+/g, ' ').trim();
      if (!rawName) continue;
      const canonicalDoc = rawName.toLowerCase().replace(/^service_plans\s*\(sql\)\s*[·•\-|:]\s*/, '');
      const pageKey = s.source_page == null ? '' : String(s.source_page).trim().toLowerCase();
      const key = `${canonicalDoc || rawName.toLowerCase()}#p${pageKey}`;
      const normalized = { ...s, file_name: rawName };
      if (!indexByKey.has(key)) {
        indexByKey.set(key, deduped.length);
        deduped.push(normalized);
      } else {
        const idx = indexByKey.get(key);
        const existingIsSql = String(deduped[idx].file_name || '').toLowerCase().startsWith('service_plans (sql)');
        const incomingIsSql = rawName.toLowerCase().startsWith('service_plans (sql)');
        if (incomingIsSql && !existingIsSql) {
          deduped[idx] = normalized;
        }
      }
    }
    return deduped;
  }

  function renderSelectedChatThread(session) {
    if (!chatThreadMessages || !chatActiveTitle || !chatActiveMeta || !summarizeChatBtn) return;

    if (!session) {
      chatActiveTitle.textContent = 'Chưa chọn phiên hội thoại';
      chatActiveMeta.textContent = 'Chọn một phiên ở cột bên trái để xem toàn bộ lịch sử trao đổi';
      summarizeChatBtn.disabled = true;
      if (chatSummaryBox) chatSummaryBox.hidden = true;
      chatThreadMessages.innerHTML = `
        <div class="empty-state">
          <p class="empty-state__title">Không có cuộc trò chuyện nào đang mở</p>
          <p class="empty-state__desc">Khi khách hàng nhắn tin với trợ lý Ollama AI trên trang chủ, luồng chat sẽ hiển thị tại đây.</p>
        </div>`;
      return;
    }

    summarizeChatBtn.disabled = false;
    chatActiveTitle.textContent = session.lead
      ? `Khách hàng: ${session.lead.phone} · Mã phiếu ${session.lead.ticketCode}`
      : `Phiên khách trực tuyến: ${session.sessionId}`;
    chatActiveMeta.textContent = `Tổng ${session.messages.length} tin nhắn · Cập nhật gần nhất: ${formatTime(
      session.lastActivity || session.createdAt
    )}`;

    // Restore cached AI summary ONLY if it matches the latest message_id in this session (fix stale cachedSummaries)
    const lastMsgObj = session.messages[session.messages.length - 1];
    const currentLastMsgId = lastMsgObj ? lastMsgObj.id : 0;
    const cached = cachedSummaries.get(session.sessionId);
    const cacheIsFresh = cached && (!currentLastMsgId || !cached.lastMessageId || cached.lastMessageId === currentLastMsgId);
    const origBtnLabel = summarizeChatBtn?.querySelector('span');
    if (cacheIsFresh && chatSummaryBox) {
      chatSummaryModel.textContent = `Tóm tắt hội thoại (${cached.model}${cached.cached ? ' · cache' : ''})`;
      chatSummaryText.textContent = cached.summary;
      chatSummaryExtracted.textContent = cached.extractedInfo;
      chatSummaryActions.textContent = cached.nextActions;
      chatSummaryBox.hidden = false;
      if (origBtnLabel) origBtnLabel.textContent = 'Tóm tắt lại';
    } else if (chatSummaryBox) {
      chatSummaryBox.hidden = true;
      if (origBtnLabel) origBtnLabel.textContent = 'Tóm tắt bằng Ollama AI';
    }

    chatThreadMessages.innerHTML = '';
    session.messages.forEach((msg) => {
      const isUser = msg.role === 'user';
      const item = document.createElement('div');
      item.className = `cskh-msg cskh-msg--${isUser ? 'user' : 'assistant'}`;

      const bubble = document.createElement('div');
      bubble.className = 'cskh-msg__bubble';
      if (isUser) {
        bubble.textContent = msg.content || '';
      } else {
        renderChatAnswer(bubble, msg.content || '');
      }
      item.appendChild(bubble);

      const uniqueSources = !isUser ? dedupeSources(msg.citedSources) : [];
      if (uniqueSources.length > 0) {
        const srcRow = document.createElement('div');
        srcRow.className = 'cskh-msg__sources';
        uniqueSources.forEach((s) => {
          const chip = document.createElement('span');
          chip.className = 'cskh-source-chip';
          const pg = s.source_page == null || String(s.source_page).trim() === '' ? '' : ` · Tr.${s.source_page}`;
          const raw = String(s.file_name || '').trim();
          const low = raw.toLowerCase();
          const label = (s.displayTitle && !/gcn_|t_i_li_u_|service_plans|\.(md|pdf|txt|docx)\b/i.test(s.displayTitle))
            ? s.displayTitle
            : low.includes('vps_email') ? 'Tài liệu VPS & Email doanh nghiệp'
            : low.includes('dich_vu_bo_sung') ? 'Tài liệu dịch vụ bổ sung'
            : low.includes('promotion') ? 'Chính sách khuyến mãi'
            : low.includes('sla') ? 'Cam kết chất lượng dịch vụ (SLA)'
            : (low.includes('t_i_li_u_') || low.includes('gcn_')) ? 'Tài liệu dịch vụ Cloud 168winwin'
            : /bang_gia|service_plans/.test(low) ? 'Bảng giá dịch vụ 168winwin'
            : raw;
          chip.textContent = `${label}${pg}`;
          srcRow.appendChild(chip);
        });
        item.appendChild(srcRow);
      }

      const foot = document.createElement('div');
      foot.className = 'cskh-msg__foot';
      if (isUser) {
        foot.textContent = `Khách hàng · ${formatShortTime(msg.createdAt)}`;
      } else {
        const intent = msg.intentType ? ` [${msg.intentType}]` : '';
        const ms = typeof msg.latencyMs === 'number' ? ` · ${msg.latencyMs}ms` : '';
        foot.textContent = `🤖 AI 168winwin${intent} · ${formatShortTime(msg.createdAt)}${ms}`;
      }
      item.appendChild(foot);

      chatThreadMessages.appendChild(item);
    });

    chatThreadMessages.scrollTop = chatThreadMessages.scrollHeight;
  }

  function renderChats() {
    if (!chatsList || !chatsEmpty) return;
    const q = String(searchChats?.value || '').trim().toLowerCase();

    const filtered = state.chatSessions.filter((sess) => {
      if (!q) return true;
      const hay = [
        sess.sessionId,
        sess.lead?.phone,
        sess.lead?.ticketCode,
        sess.lead?.fullName,
        ...sess.messages.map((m) => `${m.content} ${m.intentType || ''}`)
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return hay.includes(q);
    });

    chatsList.innerHTML = '';
    chatsEmpty.hidden = filtered.length > 0;

    if (filtered.length > 0) {
      const stillExists = filtered.some((s) => s.sessionId === selectedChatSessionId);
      if (!stillExists) {
        selectedChatSessionId = filtered[0].sessionId;
      }
    } else {
      selectedChatSessionId = null;
    }

    filtered.forEach((sess) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      const isSelected = sess.sessionId === selectedChatSessionId;
      btn.className = `cskh-session-item${isSelected ? ' is-selected' : ''}`;

      const top = document.createElement('div');
      top.className = 'cskh-session-item__top';
      const name = document.createElement('span');
      name.className = 'cskh-session-item__name';
      name.textContent = sess.lead ? `SĐT: ${sess.lead.phone}` : sess.sessionId;
      const time = document.createElement('span');
      time.className = 'cskh-session-item__time';
      time.textContent = formatShortTime(sess.lastActivity || sess.createdAt);
      top.append(name, time);

      const lastMsg = sess.messages[sess.messages.length - 1];
      const preview = document.createElement('p');
      preview.className = 'cskh-session-item__preview';
      preview.textContent = lastMsg
        ? `${lastMsg.role === 'user' ? 'Khách: ' : 'AI: '}${String(lastMsg.content || '').replace(/\*\*(.+?)\*\*/g, '$1')}`
        : 'Chưa có nội dung';

      const badges = document.createElement('div');
      badges.className = 'cskh-session-item__badges';
      const turnBadge = document.createElement('span');
      turnBadge.className = 'cskh-mini-badge';
      turnBadge.textContent = `${sess.messages.length} tin nhắn`;
      badges.appendChild(turnBadge);

      if (sess.lead) {
        const leadBadge = document.createElement('span');
        leadBadge.className = 'cskh-mini-badge cskh-mini-badge--lead';
        leadBadge.textContent = `Đã lưu SĐT (${sess.lead.ticketCode})`;
        badges.appendChild(leadBadge);
      }

      btn.append(top, preview, badges);
      btn.addEventListener('click', () => {
        selectedChatSessionId = sess.sessionId;
        renderChats();
      });

      chatsList.appendChild(btn);
    });

    const activeObj = filtered.find((s) => s.sessionId === selectedChatSessionId) || null;
    renderSelectedChatThread(activeObj);
  }

  summarizeChatBtn?.addEventListener('click', async () => {
    if (!selectedChatSessionId || summarizeChatBtn.disabled) return;
    const forceRefresh = Boolean(chatSummaryBox && !chatSummaryBox.hidden);
    summarizeChatBtn.disabled = true;
    const origLabel = summarizeChatBtn.querySelector('span');
    if (origLabel) origLabel.textContent = forceRefresh ? 'Đang tóm tắt lại…' : 'Ollama đang tóm tắt…';

    try {
      const qs = forceRefresh ? '?force=true' : '';
      const res = await fetch(`/api/admin/chats/${encodeURIComponent(selectedChatSessionId)}/summarize${qs}`, {
        method: 'POST'
      });
      const data = await res.json();
      if (res.ok && data.ok) {
        cachedSummaries.set(selectedChatSessionId, data);
        if (chatSummaryModel) {
          chatSummaryModel.textContent = `Tóm tắt hội thoại (${data.model}${data.cached ? ' · cache' : ''})`;
        }
        if (chatSummaryText) chatSummaryText.textContent = data.summary;
        if (chatSummaryExtracted) chatSummaryExtracted.textContent = data.extractedInfo;
        if (chatSummaryActions) chatSummaryActions.textContent = data.nextActions;
        if (chatSummaryBox) chatSummaryBox.hidden = false;
        showToast(data.cached ? 'Đã tải tóm tắt từ bộ nhớ đệm DB.' : 'Đã tạo tóm tắt hội thoại bằng Ollama thành công.');
      } else {
        showToast(data.message || 'Không thể tóm tắt hội thoại lúc này.');
      }
    } catch {
      showToast('Lỗi kết nối khi gọi dịch vụ tóm tắt Ollama.');
    } finally {
      summarizeChatBtn.disabled = false;
      const boxVisible = Boolean(chatSummaryBox && !chatSummaryBox.hidden);
      if (origLabel) origLabel.textContent = boxVisible ? 'Tóm tắt lại' : 'Tóm tắt bằng Ollama AI';
    }
  });

  closeSummaryBtn?.addEventListener('click', () => {
    if (chatSummaryBox) chatSummaryBox.hidden = true;
    const origBtnLabel = summarizeChatBtn?.querySelector('span');
    if (origBtnLabel) origBtnLabel.textContent = 'Tóm tắt bằng Ollama AI';
  });

  /* --------------------------------------------------------------------------
     7. Service Plans, RAG Management & Subscribers
     -------------------------------------------------------------------------- */
  function renderServicePlans() {
    if (!plansTbody) return;
    const q = String(searchPlans?.value || '').trim().toLowerCase();
    const cat = filterPlanCat?.value || 'all';
    const allOpt = filterPlanCat?.querySelector('option[value="all"]');
    if (allOpt) allOpt.textContent = `Tất cả nhóm (${state.servicePlans.length} gói)`;

    const filtered = state.servicePlans.filter((p) => {
      if (cat !== 'all' && p.service_category !== cat) return false;
      if (!q) return true;
      const hay = [p.plan_code, p.plan_name, p.service_category, p.cpu_model, p.gpu_model, p.bandwidth, p.service_details, p.promotion]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return hay.includes(q);
    });

    const displayLimit = 200;
    const visible = filtered.slice(0, displayLimit);
    plansTbody.innerHTML = '';
    visible.forEach((p) => {
      const tr = document.createElement('tr');

      const tdCode = document.createElement('td');
      const code = document.createElement('span');
      code.className = 'ticket-code';
      code.textContent = p.plan_code;
      tdCode.appendChild(code);

      const tdCat = document.createElement('td');
      const pill = document.createElement('span');
      pill.className = 'service-pill';
      pill.textContent = p.service_category;
      tdCat.appendChild(pill);

      const tdName = document.createElement('td');
      const strong = document.createElement('strong');
      strong.textContent = p.plan_name;
      tdName.appendChild(strong);

      const tdPrice = document.createElement('td');
      tdPrice.style.fontFamily = 'var(--font-mono)';
      tdPrice.style.fontWeight = '700';
      tdPrice.textContent = p.price_vnd != null ? `${numFmt.format(p.price_vnd)} ₫` : 'Liên hệ báo giá';

      const tdSpec = document.createElement('td');
      const specParts = [];
      if (p.vcpu) specParts.push(`${p.vcpu} vCPU`);
      if (p.ram_base_gb) {
        specParts.push(`${p.ram_base_gb}GB${p.ram_bonus_gb ? ` + ${p.ram_bonus_gb}GB` : ''} RAM`);
      }
      if (p.storage_gb) specParts.push(`${p.storage_gb}GB SSD`);
      if (p.gpu_model) specParts.push(`GPU ${p.gpu_model}`);
      if (p.bandwidth) specParts.push(p.bandwidth);
      tdSpec.textContent = specParts.length > 0 ? specParts.join(' · ') : '—';

      const tdPromo = document.createElement('td');
      const pText = document.createElement('p');
      pText.className = 'demand-text';
      pText.textContent = [p.service_details, p.promotion].filter(Boolean).join(' — ');
      tdPromo.appendChild(pText);

      const tdPage = document.createElement('td');
      tdPage.textContent = `Trang ${p.source_page}`;

      tr.append(tdCode, tdCat, tdName, tdPrice, tdSpec, tdPromo, tdPage);
      plansTbody.appendChild(tr);
    });

    if (filtered.length > displayLimit) {
      const trNote = document.createElement('tr');
      const tdNote = document.createElement('td');
      tdNote.colSpan = 7;
      tdNote.style.textAlign = 'center';
      tdNote.style.fontStyle = 'italic';
      tdNote.textContent = `Đang hiển thị ${displayLimit} / ${filtered.length} gói khớp — hãy nhập mã gói hoặc chọn nhóm dịch vụ để lọc nhanh.`;
      trNote.appendChild(tdNote);
      plansTbody.appendChild(trNote);
    }
  }

  function renderRagManagement() {
    if (ragDocsTbody) {
      ragDocsTbody.innerHTML = '';
      state.ragDocuments.forEach((doc) => {
        const tr = document.createElement('tr');

        const tdFile = document.createElement('td');
        const nameEl = document.createElement('strong');
        nameEl.className = 'customer-name';
        nameEl.textContent = `#${doc.document_id} · ${doc.file_name}`;
        tdFile.append(nameEl);
        if (doc.file_path) {
          const pathEl = document.createElement('span');
          pathEl.className = 'cell-time';
          pathEl.textContent = doc.file_path;
          tdFile.append(pathEl);
        }

        const tdCount = document.createElement('td');
        tdCount.textContent = `${doc.chunk_count} chunks (${doc.vector_count || 0} vector 1024d)`;

        const tdStatus = document.createElement('td');
        const select = document.createElement('select');
        const mapClass =
          doc.status === 'approved' ? 'closed' : doc.status === 'draft' ? 'new' : 'contacted';
        select.className = `status-select status-select--${mapClass}`;
        [
          ['approved', 'Approved (Đang dùng)'],
          ['draft', 'Draft (Bản nháp)'],
          ['archived', 'Archived (Lưu trữ)']
        ].forEach(([val, label]) => {
          const opt = document.createElement('option');
          opt.value = val;
          opt.textContent = label;
          opt.selected = doc.status === val;
          select.appendChild(opt);
        });
        select.addEventListener('change', async () => {
          const res = await fetch(`/api/admin/rag-documents/${doc.document_id}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ status: select.value })
          });
          if (res.ok) {
            await loadOverview(false);
            showToast(`Đã chuyển tài liệu "${doc.file_name}" sang trạng thái ${select.value}.`);
          }
        });
        tdStatus.appendChild(select);

        const tdAction = document.createElement('td');
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'delete-row-btn';
        delBtn.textContent = 'Xóa';
        delBtn.addEventListener('click', () => {
          openConfirmDialog(
            `Xóa tài liệu "${doc.file_name}" và toàn bộ ${doc.chunk_count} đoạn chunk đi kèm?`,
            async () => {
              const res = await fetch(`/api/admin/rag-documents/${doc.document_id}`, {
                method: 'DELETE'
              });
              if (res.ok) {
                await loadOverview(false);
                showToast(`Đã xóa tài liệu ${doc.file_name}.`);
              }
            },
            delBtn
          );
        });
        const replaceBtn = document.createElement('button');
        replaceBtn.type = 'button';
        replaceBtn.className = 'btn btn--secondary btn--xs';
        replaceBtn.textContent = 'Thay nội dung';
        replaceBtn.addEventListener('click', () => {
          if (ragDocSubmit.disabled) return;
          ragDocForm.reset();
          ragReplacement = doc;
          ragFileName.value = doc.file_name;
          ragDocStatus.value = 'draft';
          updateRagInputMode();
          renderRagReplacement();
          ragDocumentFile.focus();
        });
        const actions = document.createElement('div');
        actions.className = 'rag-document-actions';
        actions.append(replaceBtn, delBtn);
        tdAction.appendChild(actions);

        tr.append(tdFile, tdCount, tdStatus, tdAction);
        ragDocsTbody.appendChild(tr);
      });
    }

    if (ragChunksList) {
      const q = String(searchChunks?.value || '').trim().toLowerCase();
      const filtered = state.ragChunks.filter((c) => {
        if (!q) return true;
        return [c.file_name, c.chunk_content].join(' ').toLowerCase().includes(q);
      });

      ragChunksList.innerHTML = '';
      filtered.forEach((c) => {
        const card = document.createElement('article');
        card.className = 'chat-log-card';

        const meta = document.createElement('div');
        meta.className = 'chat-log-card__meta';
        const left = document.createElement('span');
        const pageLabel = c.source_page == null ? '' : ` · Trang ${c.source_page}`;
        left.textContent = `Chunk #${c.chunk_id} (Index ${c.chunk_index}) · Tài liệu: ${c.file_name}${pageLabel}`;
        const right = document.createElement('span');
        right.textContent =
          c.vector_dim === 1024
            ? `Vector BGE-M3 (${c.vector_dim} chiều) · [${c.doc_status}]`
            : `BM25 Lexical Index · [${c.doc_status}]`;
        meta.append(left, right);

        const body = document.createElement('p');
        body.className = 'chat-log-card__reply';
        body.style.whiteSpace = 'pre-line';
        body.textContent = c.chunk_content;

        card.append(meta, body);
        ragChunksList.appendChild(card);
      });
    }
  }

  function renderSubscribers() {
    if (!subscribersTbody || !subscribersEmpty) return;
    const q = String(searchSubscribers?.value || '').trim().toLowerCase();

    const filtered = state.subscribers.filter((s) => {
      if (!q) return true;
      return String(s.email || '').toLowerCase().includes(q);
    });

    subscribersTbody.innerHTML = '';
    subscribersEmpty.hidden = filtered.length > 0;

    filtered.forEach((s, index) => {
      const tr = document.createElement('tr');
      const tdIdx = document.createElement('td');
      tdIdx.textContent = String(index + 1);

      const tdEmail = document.createElement('td');
      const link = document.createElement('a');
      link.className = 'customer-contact';
      link.href = `mailto:${s.email}`;
      link.textContent = s.email;
      tdEmail.appendChild(link);

      const tdTime = document.createElement('td');
      const timeSpan = document.createElement('span');
      timeSpan.className = 'cell-time';
      timeSpan.textContent = formatTime(s.subscribedAt);
      tdTime.appendChild(timeSpan);

      tr.append(tdIdx, tdEmail, tdTime);
      subscribersTbody.appendChild(tr);
    });
  }

  function renderKpis(stats, diagnostics) {
    if (!stats) return;
    if (kpiNew) kpiNew.textContent = numFmt.format(stats.newConsultations || 0);
    if (kpiTotal) kpiTotal.textContent = numFmt.format(stats.totalConsultations || 0);
    if (kpiProgressSub) {
      kpiProgressSub.textContent = `${numFmt.format(stats.inProgressConsultations || 0)} đang tư vấn · ${numFmt.format(stats.closedConsultations || 0)} đã hoàn tất`;
    }
    if (kpiChats) kpiChats.textContent = numFmt.format(stats.totalChats || 0);
    if (kpiChatsSub) {
      kpiChatsSub.textContent = `${numFmt.format(stats.totalChatSessions || 0)} phiên trò chuyện khách hàng`;
    }
    const vecChunks = diagnostics?.tableCounts?.vector_chunks ?? stats.totalRagChunks ?? 0;
    if (kpiRagVectors) kpiRagVectors.textContent = `${numFmt.format(vecChunks)}/${numFmt.format(stats.totalRagChunks || 0)}`;
    if (kpiSubscribersSub) {
      kpiSubscribersSub.textContent = `Đoạn vector · ${numFmt.format(stats.totalSubscribers || 0)} email nhận bản tin`;
    }

    if (badgeConsultations) badgeConsultations.textContent = numFmt.format(stats.totalConsultations || 0);
    if (badgeChats) badgeChats.textContent = numFmt.format(stats.totalChatSessions || stats.totalChats || 0);
    if (badgePlans) badgePlans.textContent = numFmt.format(stats.totalPlans || 0);
    if (badgeRag) badgeRag.textContent = numFmt.format(stats.totalRagChunks || 0);
    if (badgeSubscribers) badgeSubscribers.textContent = numFmt.format(stats.totalSubscribers || 0);
  }

  /* --------------------------------------------------------------------------
     8. API Sync, RAG Document Upload, Vector Sync & Confirmation Modal
     -------------------------------------------------------------------------- */
  async function loadOverview(notify = false) {
    try {
      loadRuntimeMetrics();
      const res = await fetch('/api/admin/overview');
      if (res.status === 401) {
        showAuthView(false);
        return;
      }
      const data = await res.json();
      if (!res.ok || !data.ok) return;

      state = {
        consultations: data.consultations || [],
        chats: data.chats || [],
        chatSessions: data.chatSessions || [],
        subscribers: data.subscribers || [],
        servicePlans: data.servicePlans || [],
        ragDocuments: data.ragDocuments || [],
        ragChunks: data.ragChunks || [],
        diagnostics: data.diagnostics || null,
        ragEngine: data.ragEngine || null
      };

      renderDiagnostics(data.diagnostics, data.ragEngine);
      renderKpis(data.stats, data.diagnostics);
      renderOverviewLists();
      renderConsultations();
      renderChats();
      renderServicePlans();
      renderRagManagement();
      renderSubscribers();

      if (notify) {
        showToast('Đã đồng bộ dữ liệu CSDL PostgreSQL và trạng thái Ollama AI.');
      }
    } catch {
      showToast('Không thể tải dữ liệu lúc này. Vui lòng thử lại.');
    }
  }

  async function updateConsultation(ticketCode, patch) {
    try {
      const res = await fetch(`/api/admin/consultations/${encodeURIComponent(ticketCode)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch)
      });
      if (res.status === 401) {
        showAuthView(false);
        return;
      }
      if (res.ok) {
        await loadOverview(false);
        showToast(`Đã cập nhật phiếu ${ticketCode}.`);
      }
    } catch {
      showToast('Lỗi kết nối khi lưu cập nhật.');
    }
  }

  function showRagDocError(message = '') {
    if (!ragDocError) return;
    ragDocError.textContent = message;
    ragDocError.hidden = !message;
  }

  function showRagBatchProgress(message = '') {
    if (!ragBatchProgress) return;
    ragBatchProgress.textContent = message;
    ragBatchProgress.hidden = !message;
  }

  function updateRagInputMode() {
    if (!ragInputMode || !ragFileFields || !ragTextFields) return;
    const fileMode = ragInputMode.value === 'file';
    ragFileFields.hidden = !fileMode;
    ragTextFields.hidden = fileMode;
    showRagDocError();
    showRagBatchProgress();
  }

  function validateRagFile(file) {
    if (!file) return 'Hãy chọn tệp tài liệu từ máy.';
    if (!/\.(pdf|docx|txt|md)$/i.test(file.name)) return 'Chọn tệp PDF, DOCX, TXT hoặc Markdown (.md).';
    if (!file.size) return 'Tệp đang trống. Hãy chọn tệp có nội dung.';
    if (file.size > 10 * 1024 * 1024) return 'Tệp vượt quá dung lượng tối đa 10 MB.';
    return '';
  }

  function renderRagReplacement() {
    const replacing = Boolean(ragReplacement);
    ragReplacementNote.hidden = !replacing;
    ragReplacementNote.textContent = replacing ? 'Đang thay nội dung của ' + ragReplacement.file_name : '';
    ragCancelReplacement.hidden = !replacing;
    if (ragDocumentFile) ragDocumentFile.multiple = !replacing;
    if (ragOverwriteWrap) ragOverwriteWrap.hidden = replacing;
    ragDocSubmit.textContent = replacing ? 'Lưu nội dung mới' : 'Nạp tài liệu & Tạo Vector';
  }

  ragCancelReplacement?.addEventListener('click', () => {
    if (ragDocSubmit.disabled) return;
    ragReplacement = null;
    ragDocForm.reset();
    updateRagInputMode();
    renderRagReplacement();
    ragInputMode.focus();
  });

  ragInputMode?.addEventListener('change', updateRagInputMode);
  if (ragInputMode) updateRagInputMode();
  ragDocumentFile?.addEventListener('change', () => {
    const files = Array.from(ragDocumentFile.files || []);
    const errors = [];
    files.forEach((f) => {
      const err = validateRagFile(f);
      if (err) errors.push(`${f.name}: ${err}`);
    });
    showRagDocError(errors.join(' | '));
    if (files.length > 1 && errors.length === 0) {
      showRagBatchProgress(`Đã chọn ${files.length} tệp để nạp tuần tự.`);
    } else if (errors.length > 0 && files.length > 1) {
      showRagBatchProgress(`Đã chọn ${files.length} tệp (${errors.length} tệp không hợp lệ sẽ được bỏ qua khi nạp).`);
    } else {
      showRagBatchProgress();
    }
  });

  ragDocForm?.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!ragDocSubmit || ragDocSubmit.disabled) return;
    showRagDocError();
    showRagBatchProgress();

    const fileMode = ragInputMode.value === 'file';
    const status = ragDocStatus.value;

    // Luồng nạp nhiều tệp RAG tuần tự (khi không ở chế độ thay nội dung 1 tài liệu)
    if (fileMode && !ragReplacement) {
      const files = Array.from(ragDocumentFile.files || []);
      if (files.length === 0) {
        showRagDocError('Hãy chọn ít nhất 1 tệp tài liệu từ máy.');
        ragDocumentFile.focus();
        return;
      }

      const existingByName = new Map();
      (state.ragDocuments || []).forEach((doc) => {
        const key = String(doc.file_name || '').trim().toLowerCase();
        if (key) existingByName.set(key, doc);
      });
      const overwriteDup = Boolean(ragOverwriteDup?.checked);

      ragDocSubmit.disabled = true;
      let createdCount = 0;
      let updatedCount = 0;
      let totalChunks = 0;
      let totalVectors = 0;
      const skippedList = [];
      const failedList = [];
      let authExpired = false;

      try {
        for (let i = 0; i < files.length; i++) {
          const file = files[i];
          ragDocSubmit.textContent = `Đang nạp ${i + 1}/${files.length}…`;
          showRagBatchProgress(`Đang xử lý (${i + 1}/${files.length}): ${file.name}…`);

          const vErr = validateRagFile(file);
          if (vErr) {
            failedList.push(`${file.name} (${vErr})`);
            continue;
          }

          const key = String(file.name || '').trim().toLowerCase();
          const existing = existingByName.get(key);
          if (existing && !overwriteDup) {
            skippedList.push(file.name);
            continue;
          }

          const body = new FormData();
          body.append('file', file);
          body.append('status', status);
          const isUpdate = Boolean(existing && overwriteDup);
          const endpoint = '/api/admin/rag-documents' + (isUpdate ? '/' + existing.document_id : '');
          const method = isUpdate ? 'PUT' : 'POST';

          try {
            const res = await fetch(endpoint, { method, body });
            if (res.status === 401) {
              authExpired = true;
              showAuthView(false);
              showToast('Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.');
              break;
            }
            const data = await res.json().catch(() => null);
            if (!res.ok || !data?.ok) {
              failedList.push(`${file.name} (${data?.detail || data?.message || 'Lỗi máy chủ'})`);
              continue;
            }
            if (isUpdate) {
              updatedCount += 1;
            } else {
              createdCount += 1;
            }
            totalChunks += Number(data.chunksCreated || 0);
            totalVectors += Number(data.vectorsCreated ?? data.chunksCreated ?? 0);
            if (data.documentId || existing?.document_id) {
              existingByName.set(key, {
                ...(existing || {}),
                document_id: data.documentId || existing.document_id,
                file_name: file.name
              });
            }
          } catch {
            failedList.push(`${file.name} (Lỗi kết nối máy chủ)`);
          }
        }

        if (!authExpired) {
          ragDocForm.reset();
          ragInputMode.value = 'file';
          updateRagInputMode();
          await loadOverview(false);
          showToast(
            `Nạp mới ${createdCount} · Ghi đè ${updatedCount} · Bỏ qua trùng ${skippedList.length} · Lỗi ${failedList.length} | ${totalChunks} đoạn / ${totalVectors} vector BGE-M3.`
          );
          if (skippedList.length > 0) {
            showRagBatchProgress(`Đã bỏ qua ${skippedList.length} tệp trùng tên: ${skippedList.join(', ')}`);
          }
          if (failedList.length > 0) {
            showRagDocError(`Lỗi ${failedList.length} tệp: ${failedList.join(' | ')}`);
          }
        }
      } finally {
        ragDocSubmit.disabled = false;
        renderRagReplacement();
      }
      return;
    }

    let fileName;
    let request;

    if (fileMode) {
      const file = ragDocumentFile.files[0];
      const error = validateRagFile(file);
      if (error) {
        showRagDocError(error);
        ragDocumentFile.focus();
        return;
      }
      fileName = file.name;
      const body = new FormData();
      body.append('file', file);
      body.append('status', status);
      request = { body };
    } else {
      fileName = ragFileName.value.trim();
      const content = ragDocContent.value.trim();
      if (!fileName || content.length < 15) {
        showRagDocError('Vui lòng nhập tên tài liệu và nội dung từ 15 ký tự trở lên.');
        (fileName ? ragDocContent : ragFileName).focus();
        return;
      }
      request = {
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ fileName, status, content })
      };
    }

    ragDocSubmit.disabled = true;
    ragDocSubmit.textContent = 'Đang tách đoạn & tạo Vector BGE-M3…';

    try {
      const endpoint = '/api/admin/rag-documents' + (ragReplacement ? '/' + ragReplacement.document_id : '');
      const res = await fetch(endpoint, { method: ragReplacement ? 'PUT' : 'POST', ...request });
      if (res.status === 401) {
        showAuthView(false);
        showToast('Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.');
        return;
      }

      const data = await res.json().catch(() => null);
      if (!res.ok || !data?.ok) {
        showRagDocError(data?.message || 'Không thể nạp tài liệu. Vui lòng thử lại.');
        return;
      }

      const action = ragReplacement ? "Đã thay nội dung" : "Đã nạp";
      ragReplacement = null;
      ragDocForm.reset();
      ragInputMode.value = fileMode ? 'file' : 'text';
      updateRagInputMode();
      await loadOverview(false);
      showToast(
        `${action} "${fileName}" (${data.chunksCreated} đoạn · ${data.vectorsCreated ?? data.chunksCreated} vector BGE-M3).`
      );
    } catch {
      showRagDocError('Lỗi kết nối máy chủ khi nạp tài liệu.');
    } finally {
      ragDocSubmit.disabled = false;
      renderRagReplacement();
    }
  });

  syncVectorsBtn?.addEventListener('click', async () => {
    if (syncVectorsBtn.disabled) return;
    syncVectorsBtn.disabled = true;
    syncVectorsBtn.textContent = 'Đang nhúng Vector…';
    try {
      const res = await fetch('/api/admin/rag-sync-vectors', { method: 'POST' });
      const data = await res.json().catch(() => null);
      if (res.ok && data?.ok) {
        await loadOverview(false);
        showToast(
          data.synced > 0
            ? `Đã bổ sung vector BGE-M3 cho ${data.synced} đoạn chunk.`
            : 'Toàn bộ các đoạn rag_chunks đều đã có đầy đủ vector 1024 chiều.'
        );
      } else {
        showToast('Không thể đồng bộ vector lúc này.');
      }
    } catch {
      showToast('Lỗi kết nối khi đồng bộ vector Ollama.');
    } finally {
      syncVectorsBtn.disabled = false;
      syncVectorsBtn.textContent = 'Đồng bộ Vector BGE-M3';
    }
  });

  function openConfirmDialog(description, onConfirm, triggerEl) {
    pendingDeleteAction = onConfirm;
    lastDeleteTrigger = triggerEl || null;
    if (confirmDesc) confirmDesc.textContent = description;
    if (confirmBackdrop) confirmBackdrop.hidden = false;
    if (confirmDialog) confirmDialog.hidden = false;
    confirmCancelBtn?.focus();
  }

  function closeConfirmDialog(restoreFocus = true) {
    pendingDeleteAction = null;
    if (confirmBackdrop) confirmBackdrop.hidden = true;
    if (confirmDialog) confirmDialog.hidden = true;
    if (restoreFocus && lastDeleteTrigger) {
      lastDeleteTrigger.focus();
    }
  }

  confirmCancelBtn?.addEventListener('click', () => closeConfirmDialog(true));
  confirmBackdrop?.addEventListener('click', () => closeConfirmDialog(true));

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if (confirmDialog && !confirmDialog.hidden) {
        closeConfirmDialog(true);
      } else if (adminShell?.classList.contains('is-mobile-sidebar-open')) {
        setMobileSidebarOpen(false);
      }
    }
  });

  confirmDeleteBtn?.addEventListener('click', async () => {
    const fn = pendingDeleteAction;
    closeConfirmDialog(false);
    if (typeof fn === 'function') {
      await fn();
    }
  });

  refreshBtn?.addEventListener('click', () => loadOverview(true));
  searchConsultations?.addEventListener('input', renderConsultations);
  filterStatus?.addEventListener('change', renderConsultations);
  filterService?.addEventListener('change', renderConsultations);
  searchChats?.addEventListener('input', renderChats);
  searchPlans?.addEventListener('input', renderServicePlans);
  filterPlanCat?.addEventListener('change', renderServicePlans);

  importPlansCsvBtn?.addEventListener('click', () => {
    if (importPlansCsvInput) {
      importPlansCsvInput.value = '';
      importPlansCsvInput.click();
    }
  });

  importPlansCsvInput?.addEventListener('change', async () => {
    const file = importPlansCsvInput.files && importPlansCsvInput.files[0];
    if (!file) return;
    if (importPlansCsvBtn) importPlansCsvBtn.disabled = true;
    try {
      const fd = new FormData();
      fd.append('file', file);
      const res = await fetch('/api/admin/service-plans/import-csv', {
        method: 'POST',
        body: fd,
        credentials: 'include'
      });
      const data = await res.json().catch(() => ({}));
      if (res.status === 401) {
        showAuthView(false);
        return;
      }
      if (!res.ok || !data.ok) {
        showToast(data.detail || 'Import CSV bảng giá thất bại.');
        return;
      }
      showToast(`Đã import ${data.imported} gói (${data.elapsedMs} ms). Tổng bảng giá: ${data.totalPlans} gói.`);
      await loadOverview(false);
    } catch {
      showToast('Lỗi kết nối khi import CSV bảng giá.');
    } finally {
      if (importPlansCsvBtn) importPlansCsvBtn.disabled = false;
    }
  });

  restoreClean48Btn?.addEventListener('click', async () => {
    if (!window.confirm('Khôi phục bảng giá SQL về 48 gói gốc (xóa các gói thử nghiệm 168W-SC-* và 168W-BG-*)?')) {
      return;
    }
    if (restoreClean48Btn) restoreClean48Btn.disabled = true;
    try {
      const res = await fetch('/api/admin/service-plans/restore-clean-48', {
        method: 'POST',
        credentials: 'include'
      });
      const data = await res.json().catch(() => ({}));
      if (res.status === 401) {
        showAuthView(false);
        return;
      }
      if (!res.ok || !data.ok) {
        showToast(data.detail || 'Không thể khôi phục 48 gói gốc.');
        return;
      }
      showToast(`Đã xóa ${data.deletedPlans} gói thử nghiệm. Còn lại ${data.totalPlans} gói gốc sạch.`);
      await loadOverview(false);
    } catch {
      showToast('Lỗi kết nối khi khôi phục 48 gói gốc.');
    } finally {
      if (restoreClean48Btn) restoreClean48Btn.disabled = false;
    }
  });
  searchChunks?.addEventListener('input', renderRagManagement);
  searchSubscribers?.addEventListener('input', renderSubscribers);

  copyEmailsBtn?.addEventListener('click', async () => {
    const list = state.subscribers.map((s) => s.email).filter(Boolean);
    if (list.length === 0) {
      showToast('Chưa có email nào để sao chép.');
      return;
    }
    try {
      await navigator.clipboard.writeText(list.join(', '));
      showToast(`Đã sao chép ${list.length} địa chỉ email vào bộ nhớ tạm.`);
    } catch {
      showToast('Trình duyệt không cho phép sao chép tự động.');
    }
  });

  /* --------------------------------------------------------------------------
     9. Initial Session Check
     -------------------------------------------------------------------------- */
  fetch('/api/admin/session')
    .then((r) => r.json())
    .then((session) => {
      if (session && session.authenticated) {
        showAuthView(true);
        loadOverview(false);
      } else {
        showAuthView(false);
      }
    })
    .catch(() => {
      showAuthView(false);
    });
})();
