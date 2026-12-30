(() => {
  const currencyFmt = new Intl.NumberFormat('vi-VN');

  const SERVICE_CATALOG = {
    email: {
      formValue: 'Email doanh nghiệp',
      title: 'Email doanh nghiệp tên miền riêng',
      summary:
        'Hệ thống thư điện tử chuyên dụng vận hành trên cụm máy chủ IP sạch uy tín cao, tích hợp sẵn SPF, DKIM, DMARC và bộ lọc chống spam chiều đến/đi.',
      specs: [
        ['Chuẩn xác thực', 'SPF · DKIM · DMARC · SSL/TLS'],
        ['Giao thức hỗ trợ', 'Webmail, IMAP, POP3, SMTP'],
        ['Tỷ lệ vào Inbox', 'Trên 99% với IP doanh nghiệp riêng'],
        ['Sao lưu hộp thư', 'Tự động hằng ngày tại Datacenter']
      ],
      tiers: [
        { name: 'Gói E-Starter', price: `${currencyFmt.format(150000)} ₫ / tháng`, meta: '10 tài khoản · 15 GB lưu trữ · Chống spam đa tầng' },
        { name: 'Gói E-Business', price: `${currencyFmt.format(420000)} ₫ / tháng`, meta: '50 tài khoản · 100 GB lưu trữ · Quản trị phân quyền' }
      ]
    },
    cloud: {
      formValue: 'Cloud Server',
      title: 'Cloud Server NVMe Enterprise',
      summary:
        'Máy chủ ảo hiệu năng cao trên hạ tầng ảo hóa KVM và cụm lưu trữ thuần ổ cứng NVMe U.2, mở rộng CPU/RAM tức thì không gián đoạn dịch vụ.',
      specs: [
        ['Vi xử lý', 'Intel Xeon Gold Scalable thế hệ mới'],
        ['Lưu trữ', '100% Enterprise NVMe RAID phân tán'],
        ['Đường truyền mạng', '1 Gbps trong nước · IPv4/IPv6 tĩnh'],
        ['Cam kết Uptime', '99.9% SLA tại Datacenter Tier 3']
      ],
      tiers: [
        { name: 'Cloud Pro 02', price: `${currencyFmt.format(320000)} ₫ / tháng`, meta: '2 vCPU · 4 GB RAM · 60 GB NVMe · 01 IPv4' },
        { name: 'Cloud Pro 04', price: `${currencyFmt.format(640000)} ₫ / tháng`, meta: '4 vCPU · 8 GB RAM · 120 GB NVMe · Backup tuần' }
      ]
    },
    colocation: {
      formValue: 'Chỗ đặt Server',
      title: 'Chỗ đặt Server (Colocation Tier 3)',
      summary:
        'Không gian tủ Rack tiêu chuẩn quốc tế tại Datacenter VNPT và Viettel (Hà Nội, TP.HCM, Bình Dương) với nguồn điện N+1 và hệ thống chữa cháy khí Nitơ N2.',
      specs: [
        ['Tiêu chuẩn phòng máy', 'TIA-942 Tier 3 · Nguồn điện N+1'],
        ['Môi trường chuẩn', 'Nhiệt độ 22±1°C · Độ ẩm 50±10%'],
        ['Phòng cháy tự động', 'Khí Nitơ (N2) an toàn cho phần cứng'],
        ['Hỗ trợ vật lý', 'Nhận thiết bị tận văn phòng · Trực 24/7']
      ],
      tiers: [
        { name: 'Colocation 1U', price: `${currencyFmt.format(1600000)} ₫ / tháng`, meta: 'Không gian 1U · Công suất 300W · 300 Mbps trong nước' },
        { name: 'Half Rack (20U) / Full Rack (42U)', price: 'Báo giá theo tải', meta: 'Khóa từ riêng · Băng thông đối xứng theo yêu cầu' }
      ]
    },
    consulting: {
      formValue: 'Tư vấn giải pháp',
      title: 'Tư vấn & Thiết kế Kiến trúc Hạ tầng',
      summary:
        'Khảo sát hiện trạng và xây dựng kiến trúc hệ thống chịu tải cao: cân bằng tải đa node, cụm cơ sở dữ liệu HA, Private Cloud và trung tâm dự phòng thảm họa (DR).',
      specs: [
        ['Phạm vi thiết kế', 'Load Balancing, HA Cluster, Private Cloud, DR'],
        ['Bảo mật biên mạng', 'Firewall cứng Fortinet · Anti-DDoS lớp 4/7'],
        ['Chuyển đổi hệ thống', 'Lập kịch bản di dời dữ liệu giảm tối đa downtime'],
        ['Hình thức khảo sát', 'Miễn phí khảo sát ban đầu & lên sơ đồ mẫu']
      ],
      tiers: [
        { name: 'Khảo sát & Kiến trúc chuẩn', price: 'Miễn phí ban đầu', meta: 'Đánh giá tải thực tế và đề xuất cấu hình tối ưu chi phí' }
      ]
    },
    dedicated: {
      formValue: 'Thuê máy chủ',
      title: 'Thuê Máy Chủ Vật Lý (Dedicated Server)',
      summary:
        'Toàn quyền khai thác 100% hiệu năng phần cứng máy chủ vật lý Dell PowerEdge và HPE ProLiant chính hãng, không chia sẻ tài nguyên, hỗ trợ thay thế linh kiện nhanh.',
      specs: [
        ['Phần cứng máy chủ', 'Dell PowerEdge / HPE ProLiant chính hãng'],
        ['Quản trị từ xa', 'Toàn quyền iDRAC / iLO qua VPN riêng'],
        ['Ổ cứng tùy chọn', 'SSD Enterprise hoặc NVMe RAID cứng'],
        ['Dự phòng linh kiện', 'Kho linh kiện sẵn tại chỗ thay thế tức thì']
      ],
      tiers: [
        { name: 'Dedicated E-Series', price: `${currencyFmt.format(2400000)} ₫ / tháng`, meta: 'Dual Xeon Silver · 32 GB ECC · 2× 480 GB SSD Enterprise' },
        { name: 'Dedicated Gold NVMe', price: `${currencyFmt.format(4500000)} ₫ / tháng`, meta: 'Dual Xeon Gold · 64 GB DDR4 ECC · 2× 960 GB NVMe' }
      ]
    },
    backup: {
      formValue: 'Cloud Backup',
      title: 'Cloud Backup Tự Động Đa Phiên Bản',
      summary:
        'Sao lưu máy chủ ảo, máy chủ vật lý và cơ sở dữ liệu sang cụm lưu trữ tách biệt địa lý, mã hóa AES-256 giúp khôi phục nhanh khi gặp sự cố hoặc mã độc.',
      specs: [
        ['Cơ chế sao lưu', 'Incremental Backup tự động theo giờ/ngày'],
        ['Mã hóa dữ liệu', 'AES-256 đầu cuối khi truyền và lưu trữ'],
        ['Vị trí lưu trữ', 'Khác cụm Datacenter với máy chủ chạy chính'],
        ['Khôi phục (Restore)', 'Khôi phục từng tệp hoặc toàn bộ Image máy chủ']
      ],
      tiers: [
        { name: 'Backup 200 GB', price: `${currencyFmt.format(250000)} ₫ / tháng`, meta: 'Lưu 7–14 bản lịch sử · Băng thông sao lưu nội mạng miễn phí' },
        { name: 'Backup 1 TB Enterprise', price: `${currencyFmt.format(950000)} ₫ / tháng`, meta: 'Hỗ trợ cơ sở dữ liệu SQL, MySQL, PostgreSQL nóng' }
      ]
    },
    cdn: {
      formValue: 'CDN & Streaming',
      title: 'CDN & Hạ Tầng Streaming Tốc Độ Cao',
      summary:
        'Phân phối tài nguyên web tĩnh, video VOD và sự kiện Livestream tới người dùng cuối qua mạng lưới máy chủ biên tại các trục kết nối lớn ở Việt Nam.',
      specs: [
        ['Ứng dụng chính', 'Tăng tốc Website, E-learning, Livestream sự kiện'],
        ['Giao thức truyền phát', 'HLS, DASH, RTMP, HTTP/3 (QUIC)'],
        ['Bảo vệ luồng phát', 'Token Authentication · Chống hotlink · SSL miễn phí'],
        ['Băng thông', 'Cân tải hàng chục Gbps khi lượng truy cập tăng đột biến']
      ],
      tiers: [
        { name: 'CDN Web Accelerator', price: `Từ ${currencyFmt.format(500000)} ₫ / tháng`, meta: 'Tính theo lưu lượng thực tế hoặc trọn gói băng thông cam kết' }
      ]
    },
    managed: {
      formValue: 'Quản trị Server',
      title: 'Dịch Vụ Quản Trị & Vận Hành Server 24/7',
      summary:
        'Đội ngũ kỹ sư hệ thống 168winwin đảm nhiệm cài đặt, theo dõi cảnh báo 24/7, tối ưu Webserver/Database và xử lý sự cố như phòng IT vận hành riêng của bạn.',
      specs: [
        ['Giám sát chủ động', 'Theo dõi CPU, RAM, Disk, Dịch vụ 24/7 qua NOC'],
        ['Tối ưu phần mềm', 'Nginx/Apache, MariaDB/PostgreSQL, Redis, Docker'],
        ['An toàn bảo mật', 'Cập nhật bản vá định kỳ · Hardening OS · Rà quét mã độc'],
        ['Thời gian phản hồi', 'Xử lý cảnh báo kỹ thuật trong vòng 15 phút']
      ],
      tiers: [
        { name: 'Managed Standard', price: `${currencyFmt.format(800000)} ₫ / máy chủ / tháng`, meta: 'Giám sát 24/7, sao lưu định kỳ và tối ưu hiệu năng trọn gói' }
      ]
    }
  };

  let datacenterNodes = [
    {
      code: 'HAN-DC01',
      operator: 'Data VNPT',
      address: 'Khu CN Nam Thăng Long, Bắc Từ Liêm, Hà Nội',
      power: 'Dự phòng N+1',
      climate: '22±1°C',
      fireSystem: 'Khí Nitơ (N2)',
      latencyMs: 4,
      uptime: '99.98%'
    },
    {
      code: 'SGN-DC02',
      operator: 'Data VNPT',
      address: 'Khu chế xuất Tân Thuận, Quận 7, TP. Hồ Chí Minh',
      power: 'Dự phòng N+1',
      climate: '22±1°C',
      fireSystem: 'Khí Nitơ (N2)',
      latencyMs: 5,
      uptime: '99.97%'
    },
    {
      code: 'HAN-DC03',
      operator: 'Data Viettel',
      address: 'Km1 Pháp Vân – Cầu Giẽ, Hoàng Mai, Hà Nội',
      power: 'Dự phòng 2N',
      climate: '22±1°C',
      fireSystem: 'Khí Nitơ (N2)',
      latencyMs: 3,
      uptime: '99.99%'
    },
    {
      code: 'SGN-DC04',
      operator: 'Data Viettel',
      address: 'Khu Công nghiệp Sóng Thần, Dĩ An, Bình Dương',
      power: 'Dự phòng N+1',
      climate: '22±1°C',
      fireSystem: 'Khí Nitơ (N2)',
      latencyMs: 6,
      uptime: '99.98%'
    }
  ];

  function updateUrlParam(key, value) {
    try {
      const url = new URL(window.location.href);
      if (value === null || value === undefined || value === '') {
        url.searchParams.delete(key);
      } else {
        url.searchParams.set(key, value);
      }
      window.history.replaceState({}, '', url);
    } catch {
      /* Ignore URL replaceState errors in restricted contexts */
    }
  }

  function scrollToElementClean(el) {
    if (!el) return;
    const headerHeight = document.getElementById('site-header')?.offsetHeight || 76;
    const targetTop = el.getBoundingClientRect().top + window.scrollY - headerHeight - 14;
    window.scrollTo(0, Math.max(0, targetTop));
  }

  /* --------------------------------------------------------------------------
     1. Interactive Rack Console & Datacenter Cards Sync
     -------------------------------------------------------------------------- */
  const telemetryEl = document.getElementById('active-node-telemetry');
  const addressEl = document.getElementById('active-node-address');
  const nodesContainer = document.querySelector('.rack-console__nodes');
  const nodeChips = Array.from(document.querySelectorAll('.node-chip'));
  const dcCards = Array.from(document.querySelectorAll('[data-dc-card]'));
  let selectedNodeIndex = 0;

  function renderSelectedNode(index, syncUrl = false) {
    const safeIndex = ((index % datacenterNodes.length) + datacenterNodes.length) % datacenterNodes.length;
    const node = datacenterNodes[safeIndex];
    if (!node || !telemetryEl || !addressEl) return;

    selectedNodeIndex = safeIndex;

    nodeChips.forEach((chip, i) => {
      const selected = i === safeIndex;
      chip.classList.toggle('is-selected', selected);
      chip.setAttribute('aria-selected', selected ? 'true' : 'false');
      chip.setAttribute('tabindex', selected ? '0' : '-1');
    });

    dcCards.forEach((card, i) => {
      card.classList.toggle('is-active', i === safeIndex);
    });

    telemetryEl.innerHTML = '';
    [node.code, node.climate.split(' · ')[0], `Ping ${node.latencyMs}ms`].forEach((item) => {
      const badge = document.createElement('span');
      badge.textContent = item;
      telemetryEl.appendChild(badge);
    });

    addressEl.textContent = `${node.address} · Nguồn ${node.power} · Chống cháy ${node.fireSystem}`;

    if (syncUrl) {
      updateUrlParam('dc', node.code.toLowerCase());
    }
  }

  nodesContainer?.addEventListener('click', (e) => {
    const chip = e.target.closest('.node-chip');
    if (!chip) return;
    const idx = Number(chip.dataset.nodeIndex || 0);
    renderSelectedNode(idx, true);
  });

  nodesContainer?.addEventListener('keydown', (e) => {
    if (!['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(e.key)) return;
    e.preventDefault();
    let nextIdx = selectedNodeIndex;
    if (e.key === 'ArrowRight') nextIdx = (selectedNodeIndex + 1) % nodeChips.length;
    if (e.key === 'ArrowLeft') nextIdx = (selectedNodeIndex - 1 + nodeChips.length) % nodeChips.length;
    if (e.key === 'Home') nextIdx = 0;
    if (e.key === 'End') nextIdx = nodeChips.length - 1;
    renderSelectedNode(nextIdx, true);
    nodeChips[nextIdx]?.focus();
  });

  dcCards.forEach((card) => {
    card.style.cursor = 'pointer';
    card.addEventListener('click', () => {
      const idx = Number(card.dataset.dcCard || 0);
      renderSelectedNode(idx, true);
    });
  });

  // Restore ?dc= query param if present
  const initialParams = new URLSearchParams(window.location.search);
  const initialDc = initialParams.get('dc')?.toUpperCase();
  const matchedDcIdx = initialDc ? datacenterNodes.findIndex((n) => n.code === initialDc) : 0;
  renderSelectedNode(matchedDcIdx >= 0 ? matchedDcIdx : 0, false);

  fetch('/api/datacenter-status')
    .then((res) => (res.ok ? res.json() : null))
    .then((payload) => {
      if (payload && Array.isArray(payload.nodes) && payload.nodes.length === 4) {
        datacenterNodes = payload.nodes;
        renderSelectedNode(selectedNodeIndex, false);
      }
    })
    .catch(() => {
      /* Local telemetry fallback remains active */
    });

  /* --------------------------------------------------------------------------
     2. Interactive Cloud Server Cost Estimator (#bang-gia)
     -------------------------------------------------------------------------- */
  const cpuInput = document.getElementById('cfg-cpu');
  const ramInput = document.getElementById('cfg-ram');
  const diskInput = document.getElementById('cfg-disk');
  const cpuOut = document.getElementById('cfg-cpu-out');
  const ramOut = document.getElementById('cfg-ram-out');
  const diskOut = document.getElementById('cfg-disk-out');
  const summarySpec = document.getElementById('cfg-summary-spec');
  const summaryDc = document.getElementById('cfg-summary-dc');
  const priceValEl = document.getElementById('cfg-price-val');
  const applyConfigBtn = document.getElementById('cfg-apply-btn');
  const presetBtns = Array.from(document.querySelectorAll('.preset-btn'));
  const regionRadios = Array.from(document.querySelectorAll('input[name="cfgRegion"]'));

  const PRESETS = {
    starter: { cpu: 2, ram: 4, disk: 60 },
    business: { cpu: 4, ram: 8, disk: 120 },
    enterprise: { cpu: 8, ram: 16, disk: 240 }
  };

  function getSelectedRegion() {
    return regionRadios.find((r) => r.checked)?.value || 'Hà Nội (VNPT / Viettel)';
  }

  function calculateMonthlyPrice(cpu, ram, disk) {
    // 2 vCPU (120k) + 4 GB RAM (110k) + 60 GB NVMe (90k) = 320.000 ₫
    return cpu * 60000 + ram * 27500 + disk * 1500;
  }

  function syncPresetHighlight(cpu, ram, disk) {
    presetBtns.forEach((btn) => {
      const p = PRESETS[btn.dataset.preset];
      const matches = Boolean(p && p.cpu === cpu && p.ram === ram && p.disk === disk);
      btn.classList.toggle('is-active', matches);
    });
  }

  function renderConfigurator() {
    if (!cpuInput || !ramInput || !diskInput) return;
    const cpu = Number(cpuInput.value);
    const ram = Number(ramInput.value);
    const disk = Number(diskInput.value);
    const region = getSelectedRegion();
    const monthly = calculateMonthlyPrice(cpu, ram, disk);

    if (cpuOut) cpuOut.textContent = `${cpu} Core`;
    if (ramOut) ramOut.textContent = `${ram} GB`;
    if (diskOut) diskOut.textContent = `${currencyFmt.format(disk)} GB`;
    if (summarySpec) summarySpec.textContent = `${cpu} vCPU · ${ram} GB RAM · ${currencyFmt.format(disk)} GB NVMe`;
    if (summaryDc) summaryDc.textContent = `Vận hành tại: ${region}`;
    if (priceValEl) priceValEl.textContent = `${currencyFmt.format(monthly)}\u00A0₫`;

    syncPresetHighlight(cpu, ram, disk);
  }

  [cpuInput, ramInput, diskInput].forEach((input) => {
    input?.addEventListener('input', renderConfigurator);
  });

  regionRadios.forEach((radio) => {
    radio.addEventListener('change', renderConfigurator);
  });

  presetBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      const preset = PRESETS[btn.dataset.preset];
      if (!preset || !cpuInput || !ramInput || !diskInput) return;
      cpuInput.value = String(preset.cpu);
      ramInput.value = String(preset.ram);
      diskInput.value = String(preset.disk);
      renderConfigurator();
    });
  });

  renderConfigurator();

  /* --------------------------------------------------------------------------
     3. Mobile Navigation & Dropdown Menu
     -------------------------------------------------------------------------- */
  const navToggle = document.getElementById('nav-toggle');
  const primaryNav = document.getElementById('primary-nav');
  const dropdownItem = document.querySelector('.primary-nav__dropdown');
  const dropdownTrigger = document.querySelector('.primary-nav__trigger');

  if (navToggle && primaryNav) {
    navToggle.addEventListener('click', () => {
      const isOpen = primaryNav.classList.toggle('is-open');
      navToggle.setAttribute('aria-expanded', String(isOpen));
    });
  }

  if (dropdownItem && dropdownTrigger) {
    dropdownTrigger.addEventListener('click', (e) => {
      e.stopPropagation();
      const isOpen = dropdownItem.classList.toggle('is-open');
      dropdownTrigger.setAttribute('aria-expanded', String(isOpen));
    });

    document.addEventListener('click', (e) => {
      if (!dropdownItem.contains(e.target)) {
        dropdownItem.classList.remove('is-open');
        dropdownTrigger.setAttribute('aria-expanded', 'false');
      }
    });
  }

  document.querySelectorAll('#primary-nav a').forEach((link) => {
    link.addEventListener('click', () => {
      if (primaryNav && primaryNav.classList.contains('is-open')) {
        primaryNav.classList.remove('is-open');
        navToggle?.setAttribute('aria-expanded', 'false');
      }
    });
  });

  /* --------------------------------------------------------------------------
     4. Slide-over Service Technical Spec Drawer (with Focus Trap & URL Sync)
     -------------------------------------------------------------------------- */
  const drawer = document.getElementById('service-drawer');
  const backdrop = document.getElementById('drawer-backdrop');
  const drawerClose = document.getElementById('drawer-close');
  const drawerTitle = document.getElementById('drawer-title');
  const drawerSummary = document.getElementById('drawer-summary');
  const drawerSpecs = document.getElementById('drawer-specs');
  const drawerPackages = document.getElementById('drawer-packages');
  const drawerSelectBtn = document.getElementById('drawer-select-btn');
  const serviceSelect = document.getElementById('service');
  const noteInput = document.getElementById('note');

  let activeServiceKey = 'cloud';
  let lastTriggerEl = null;

  function setSelectServiceValue(formValue) {
    if (!serviceSelect) return;
    Array.from(serviceSelect.options).forEach((opt, idx) => {
      const match = opt.value === formValue;
      opt.selected = match;
      if (match) {
        serviceSelect.selectedIndex = idx;
      }
    });
    serviceSelect.value = formValue;
    serviceSelect.dispatchEvent(new Event('input', { bubbles: true }));
    serviceSelect.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function openServiceDrawer(key, triggerEl, syncUrl = true) {
    const item = SERVICE_CATALOG[key];
    if (!item || !drawer || !backdrop) return;

    activeServiceKey = key;
    drawer.dataset.serviceKey = key;
    lastTriggerEl = triggerEl || null;

    drawerTitle.textContent = item.title;
    drawerSummary.textContent = item.summary;

    drawerSpecs.innerHTML = item.specs
      .map(([term, val]) => `<div class="spec-row"><dt>${term}</dt><dd>${val}</dd></div>`)
      .join('');

    drawerPackages.innerHTML = item.tiers
      .map(
        (tier) => `
        <div class="drawer-tier">
          <div class="drawer-tier__head">
            <span class="drawer-tier__name">${tier.name}</span>
            <span class="drawer-tier__price">${tier.price}</span>
          </div>
          <p class="drawer-tier__meta">${tier.meta}</p>
        </div>`
      )
      .join('');

    backdrop.hidden = false;
    drawer.hidden = false;
    drawer.setAttribute('aria-hidden', 'false');
    if (syncUrl) {
      updateUrlParam('service', key);
    }
    drawerSelectBtn?.focus({ preventScroll: true });
  }

  function closeServiceDrawer(restoreFocus = true) {
    if (!drawer || !backdrop) return;
    drawer.hidden = true;
    backdrop.hidden = true;
    drawer.setAttribute('aria-hidden', 'true');
    updateUrlParam('service', null);
    if (restoreFocus && lastTriggerEl) {
      lastTriggerEl.focus();
    }
  }

  document.querySelectorAll('[data-open-service]').forEach((el) => {
    el.addEventListener('click', (e) => {
      e.preventDefault();
      const key = el.getAttribute('data-open-service');
      openServiceDrawer(key, el, true);
    });
  });

  drawerClose?.addEventListener('click', () => closeServiceDrawer(true));
  backdrop?.addEventListener('click', () => closeServiceDrawer(true));

  document.addEventListener('keydown', (e) => {
    if (!drawer || drawer.hidden) return;
    if (e.key === 'Escape') {
      closeServiceDrawer(true);
      return;
    }
    if (e.key === 'Tab') {
      const focusables = [drawerClose, drawerSelectBtn].filter(Boolean);
      if (focusables.length === 2) {
        const first = focusables[0];
        const last = focusables[1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    }
  });

  drawerSelectBtn?.addEventListener('click', (e) => {
    e.preventDefault();
    e.stopPropagation();
    const key = drawer?.dataset.serviceKey || activeServiceKey;
    const item = SERVICE_CATALOG[key];
    if (item) {
      setSelectServiceValue(item.formValue);
    }
    closeServiceDrawer(false);
    scrollToElementClean(document.getElementById('tu-van'));
    document.getElementById('fullName')?.focus({ preventScroll: true });
  });

  applyConfigBtn?.addEventListener('click', () => {
    const cpu = Number(cpuInput?.value || 2);
    const ram = Number(ramInput?.value || 4);
    const disk = Number(diskInput?.value || 60);
    const region = getSelectedRegion();
    const monthly = calculateMonthlyPrice(cpu, ram, disk);

    setSelectServiceValue('Cloud Server');
    if (noteInput) {
      noteInput.value = `Cấu hình Cloud Server dự kiến: ${cpu} vCPU · ${ram} GB RAM · ${currencyFmt.format(disk)} GB NVMe tại ${region} (Ước tính: ${currencyFmt.format(monthly)} ₫/tháng).`;
    }
    scrollToElementClean(document.getElementById('tu-van'));
    document.getElementById('fullName')?.focus({ preventScroll: true });
  });

  // Restore ?service= deep link if present
  const initialService = initialParams.get('service');
  if (initialService && SERVICE_CATALOG[initialService]) {
    openServiceDrawer(initialService, null, false);
  }

  /* --------------------------------------------------------------------------
     5. Fullstack Consultation Form (#quote-form) — Inline + Summary Validation
     -------------------------------------------------------------------------- */
  const quoteForm = document.getElementById('quote-form');
  const quoteSubmitBtn = document.getElementById('quote-submit-btn');
  const quoteSpinner = document.getElementById('quote-spinner');
  const quoteSubmitLabel = document.getElementById('quote-submit-label');
  const quoteFeedback = document.getElementById('quote-feedback');
  const errorSummary = document.getElementById('quote-error-summary');
  const errorList = document.getElementById('quote-error-list');

  const fullNameInput = document.getElementById('fullName');
  const phoneInput = document.getElementById('phone');
  const emailInput = document.getElementById('email');

  let isQuoteDirty = false;

  quoteForm?.addEventListener('input', () => {
    isQuoteDirty = true;
  });

  window.addEventListener('beforeunload', (e) => {
    if (isQuoteDirty) {
      e.preventDefault();
      e.returnValue = '';
    }
  });

  function validateSingleField(fieldId) {
    if (fieldId === 'fullName') {
      const val = String(fullNameInput?.value || '').trim();
      if (val.length < 2) {
        return 'Nhập họ và tên từ 2 ký tự trở lên để kỹ sư tiện liên hệ.';
      }
      return '';
    }
    if (fieldId === 'phone') {
      const raw = String(phoneInput?.value || '').trim().replace(/[\s.\-()]/g, '');
      if (!raw) {
        return 'Nhập số điện thoại di động hoặc máy bàn để nhận cuộc gọi tư vấn.';
      }
      if (!/^(0|\+84)\d{8,10}$/.test(raw)) {
        return 'Số điện thoại chưa đúng định dạng Việt Nam (ví dụ: 0961319989).';
      }
      return '';
    }
    if (fieldId === 'email') {
      const val = String(emailInput?.value || '').trim();
      if (val && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(val)) {
        return 'Địa chỉ email chưa hợp lệ (ví dụ: it@doanhnghiep.vn).';
      }
      return '';
    }
    return '';
  }

  function renderFieldError(fieldId, message) {
    const input = document.getElementById(fieldId);
    const errEl = document.getElementById(`err-${fieldId}`);
    if (!input || !errEl) return;

    if (message) {
      input.setAttribute('aria-invalid', 'true');
      errEl.textContent = message;
      errEl.hidden = false;
    } else {
      input.removeAttribute('aria-invalid');
      errEl.textContent = '';
      errEl.hidden = true;
    }
  }

  // Non-premature blur validation: only validate on blur if user entered text
  ['fullName', 'phone', 'email'].forEach((fieldId) => {
    const input = document.getElementById(fieldId);
    input?.addEventListener('blur', () => {
      if (String(input.value || '').trim() !== '') {
        renderFieldError(fieldId, validateSingleField(fieldId));
      }
    });
    input?.addEventListener('input', () => {
      if (input.getAttribute('aria-invalid') === 'true') {
        const msg = validateSingleField(fieldId);
        if (!msg) renderFieldError(fieldId, '');
      }
    });
  });

  function showFeedback(el, type, message) {
    if (!el) return;
    el.hidden = false;
    el.className = `form-feedback ${type === 'success' ? 'is-success' : 'is-error'}`;
    el.textContent = message;
  }

  quoteForm?.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!quoteSubmitBtn) return;

    if (quoteFeedback) quoteFeedback.hidden = true;

    const fieldIds = ['fullName', 'phone', 'email'];
    const errors = [];

    fieldIds.forEach((id) => {
      const msg = validateSingleField(id);
      renderFieldError(id, msg);
      if (msg) errors.push({ id, msg });
    });

    if (errors.length > 0) {
      if (errorSummary && errorList) {
        errorList.innerHTML = errors
          .map((err) => `<li><a href="#${err.id}" data-focus-field="${err.id}">${err.msg}</a></li>`)
          .join('');
        errorSummary.hidden = false;
        document.getElementById(errors[0].id)?.focus();
      }
      return;
    }

    if (errorSummary) errorSummary.hidden = true;

    const formData = new FormData(quoteForm);
    const payload = {
      fullName: String(formData.get('fullName') || '').trim(),
      phone: String(formData.get('phone') || '').trim(),
      email: String(formData.get('email') || '').trim(),
      service: String(formData.get('service') || 'Cloud Server'),
      note: String(formData.get('note') || '').trim()
    };

    quoteSubmitBtn.disabled = true;
    if (quoteSpinner) quoteSpinner.hidden = false;
    if (quoteSubmitLabel) quoteSubmitLabel.textContent = 'Đang gửi yêu cầu tư vấn…';

    try {
      const response = await fetch('/api/consultations', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });

      const result = await response.json();

      if (!response.ok || !result.ok) {
        // Preserve entered values on failed submit (UI/UX Pro Max rule)
        if (result.field) {
          renderFieldError(result.field, result.message);
          document.getElementById(result.field)?.focus();
        }
        showFeedback(
          quoteFeedback,
          'error',
          result.message || 'Không thể gửi yêu cầu lúc này. Vui lòng kiểm tra lại hoặc gọi 096.131.9989.'
        );
      } else {
        isQuoteDirty = false;
        showFeedback(quoteFeedback, 'success', result.message);
        quoteForm.reset();
      }
    } catch {
      showFeedback(
        quoteFeedback,
        'error',
        'Kết nối máy chủ gián đoạn. Thông tin bạn nhập vẫn được giữ nguyên — vui lòng thử lại hoặc gọi 096.131.9989.'
      );
    } finally {
      quoteSubmitBtn.disabled = false;
      if (quoteSpinner) quoteSpinner.hidden = true;
      if (quoteSubmitLabel) quoteSubmitLabel.textContent = 'Gửi yêu cầu tư vấn';
    }
  });

  errorList?.addEventListener('click', (e) => {
    const link = e.target.closest('[data-focus-field]');
    if (!link) return;
    e.preventDefault();
    const targetId = link.getAttribute('data-focus-field');
    document.getElementById(targetId)?.focus();
  });

  /* --------------------------------------------------------------------------
     6. Fullstack Newsletter Form (#newsletter-form -> POST /api/newsletter)
     -------------------------------------------------------------------------- */
  const newsletterForm = document.getElementById('newsletter-form');
  const newsletterBtn = document.getElementById('newsletter-submit-btn');
  const newsletterFeedback = document.getElementById('newsletter-feedback');

  newsletterForm?.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!newsletterBtn || !newsletterFeedback) return;

    const subEmailInput = document.getElementById('newsletter-email');
    const email = String(subEmailInput?.value || '').trim();

    newsletterBtn.disabled = true;
    newsletterBtn.textContent = 'Đang lưu…';

    try {
      const response = await fetch('/api/newsletter', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email })
      });
      const result = await response.json();

      newsletterFeedback.hidden = false;
      if (!response.ok || !result.ok) {
        newsletterFeedback.className = 'newsletter-feedback is-error';
        newsletterFeedback.textContent = result.message || 'Vui lòng nhập email hợp lệ.';
      } else {
        newsletterFeedback.className = 'newsletter-feedback is-success';
        newsletterFeedback.textContent = result.message;
        newsletterForm.reset();
      }
    } catch {
      newsletterFeedback.hidden = false;
      newsletterFeedback.className = 'newsletter-feedback is-error';
      newsletterFeedback.textContent = 'Không thể kết nối máy chủ. Vui lòng thử lại sau.';
    } finally {
      newsletterBtn.disabled = false;
      newsletterBtn.textContent = 'Đăng ký';
    }
  });

  /* --------------------------------------------------------------------------
     7. Back to Top Floating Button
     -------------------------------------------------------------------------- */
  const backTopBtn = document.getElementById('back-top-btn');

  if (backTopBtn) {
    window.addEventListener(
      'scroll',
      () => {
        backTopBtn.hidden = window.scrollY < 420;
      },
      { passive: true }
    );

    backTopBtn.addEventListener('click', () => {
      window.scrollTo({ top: 0, behavior: 'auto' });
    });
  }

  /* --------------------------------------------------------------------------
     8. Live Support Chat Widget (#chat-panel -> POST /api/chat)
     -------------------------------------------------------------------------- */
  const chatToggleBtn = document.getElementById('chat-toggle-btn');
  const chatPanel = document.getElementById('chat-panel');
  const chatResetBtn = document.getElementById('chat-reset-btn');
  const chatCloseBtn = document.getElementById('chat-close-btn');
  const chatMessages = document.getElementById('chat-messages');
  const initialChatMarkup = chatMessages ? chatMessages.innerHTML : '';
  const chatForm = document.getElementById('chat-form');
  const chatInput = document.getElementById('chat-input');
  const chatSendBtn = document.getElementById('chat-send-btn');
  const iconOpen = chatToggleBtn?.querySelector('.chat-launcher-btn__icon-open');
  const iconClose = chatToggleBtn?.querySelector('.chat-launcher-btn__icon-close');

  const timeFmt = new Intl.DateTimeFormat('vi-VN', {
    hour: '2-digit',
    minute: '2-digit'
  });

  let chatHistoryRequest = null;
  let lastChatTrigger = null;

  function setChatOpen(open, triggerEl = null) {
    if (!chatPanel || !chatToggleBtn) return;

    if (open) {
      lastChatTrigger = triggerEl || chatToggleBtn;
      chatPanel.hidden = false;
      chatToggleBtn.setAttribute('aria-expanded', 'true');
      chatToggleBtn.setAttribute('aria-label', 'Đóng hội thoại chat trực tuyến');
      if (iconOpen) iconOpen.hidden = true;
      if (iconClose) iconClose.hidden = false;
      updateUrlParam('chat', 'open');
      loadChatHistory();
      chatInput?.focus({ preventScroll: true });
    } else {
      chatPanel.hidden = true;
      chatToggleBtn.setAttribute('aria-expanded', 'false');
      chatToggleBtn.setAttribute('aria-label', 'Mở hội thoại chat trực tuyến 168winwin');
      if (iconOpen) iconOpen.hidden = false;
      if (iconClose) iconClose.hidden = true;
      updateUrlParam('chat', null);
      if (lastChatTrigger) {
        lastChatTrigger.focus({ preventScroll: true });
      }
    }
  }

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

  function dedupeChatSources(sources) {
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

  function renderChatAnswer(bubble, text) {
    const lines = String(text).split(/\r?\n/);
    const columns = (line) => line.trim().replace(/^\||\|$/g, '').split('|').map((cell) => cell.trim());
    let list = null;
    for (let index = 0; index < lines.length; index += 1) {
      const line = lines[index];
      const cells = columns(line);
      const divider = columns(lines[index + 1] || '');
      if (cells.length > 1 && divider.length === cells.length && divider.every((cell) => /^:?-{3,}:?$/.test(cell))) {
        list = null;
        const scroll = document.createElement('div');
        scroll.className = 'chat-table-scroll';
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

  function loadChatHistory() {
    if (!chatHistoryRequest) {
      chatHistoryRequest = fetch('/api/chat/history', { signal: AbortSignal.timeout(5000) })
        .then(async (response) => {
          if (!response.ok) return;
          const history = await response.json();
          for (const message of history.messages || []) {
            const role = message.role === 'assistant' ? 'agent' : 'user';
            appendChatMessage(role, message.content, message);
          }
        })
        .catch(() => {});
    }
    return chatHistoryRequest;
  }

  function formatSourceLabel(s) {
    const title = String(s?.displayTitle || '').trim();
    if (title && !/gcn_|t_i_li_u_|service_plans|\.(md|pdf|txt|docx)\b/i.test(title)) return title;
    const raw = String(s?.file_name || '').trim();
    const lower = raw.toLowerCase();
    if (lower.includes('vps_email')) return 'Tài liệu VPS & Email doanh nghiệp';
    if (lower.includes('dich_vu_bo_sung')) return 'Tài liệu dịch vụ bổ sung';
    if (lower.includes('promotion')) return 'Chính sách khuyến mãi';
    if (lower.includes('sla')) return 'Cam kết chất lượng dịch vụ (SLA)';
    if (lower.includes('t_i_li_u_') || lower.includes('gcn_')) return 'Tài liệu dịch vụ Cloud 168winwin';
    if (lower.includes('datacenter')) return 'Hạ tầng trung tâm dữ liệu';
    if (/bang_gia|service_plans/.test(lower)) return 'Bảng giá dịch vụ 168winwin';
    return raw || 'Tài liệu 168winwin';
  }

  function appendChatMessage(role, text, meta = null) {
    if (!chatMessages) return null;
    const wrap = document.createElement('div');
    wrap.className = `chat-msg chat-msg--${role}`;

    const bubble = document.createElement('div');
    bubble.className = 'chat-msg__bubble';
    if (role === 'agent') renderChatAnswer(bubble, text);
    else bubble.textContent = text;
    wrap.appendChild(bubble);

    const uniqueSources = meta ? dedupeChatSources(meta.sources) : [];
    if (uniqueSources.length > 0) {
      const srcWrap = document.createElement('div');
      srcWrap.className = 'chat-msg__sources';
      uniqueSources.forEach((s) => {
        const tag = document.createElement('span');
        tag.className = 'chat-source-tag';
        const pageLabel = s.source_page == null || String(s.source_page).trim() === '' ? '' : ` (Tr.${s.source_page})`;
        tag.textContent = `Nguồn: ${formatSourceLabel(s)}${pageLabel}`;
        srcWrap.appendChild(tag);
      });
      wrap.appendChild(srcWrap);
    }

    const time = document.createElement('span');
    time.className = 'chat-msg__time';
    const latencyNote = meta && typeof meta.latencyMs === 'number' ? ` · ${meta.latencyMs}ms` : '';
    const timestamp = meta?.timestamp ? new Date(meta.timestamp) : new Date();
    time.textContent = timeFmt.format(Number.isNaN(timestamp.getTime()) ? new Date() : timestamp) + latencyNote;

    wrap.appendChild(time);
    chatMessages.appendChild(wrap);
    chatMessages.scrollTop = chatMessages.scrollHeight;
    return wrap;
  }

  function updateChatMessageMeta(wrap, meta) {
    if (!wrap || !meta) return;
    const existingSources = wrap.querySelector('.chat-msg__sources');
    if (existingSources) existingSources.remove();
    const timeEl = wrap.querySelector('.chat-msg__time');

    const uniqueSources = dedupeChatSources(meta.sources);
    if (uniqueSources.length > 0) {
      const srcWrap = document.createElement('div');
      srcWrap.className = 'chat-msg__sources';
      uniqueSources.forEach((s) => {
        const tag = document.createElement('span');
        tag.className = 'chat-source-tag';
        const pageLabel = s.source_page == null || String(s.source_page).trim() === '' ? '' : ` (Tr.${s.source_page})`;
        tag.textContent = `Nguồn: ${formatSourceLabel(s)}${pageLabel}`;
        srcWrap.appendChild(tag);
      });
      if (timeEl) wrap.insertBefore(srcWrap, timeEl);
      else wrap.appendChild(srcWrap);
    }

    if (timeEl) {
      const latencyNote = typeof meta.latencyMs === 'number' ? ` · ${meta.latencyMs}ms` : '';
      const timestamp = meta.timestamp ? new Date(meta.timestamp) : new Date();
      timeEl.textContent = timeFmt.format(Number.isNaN(timestamp.getTime()) ? new Date() : timestamp) + latencyNote;
    }
  }

  let activeChatAbortController = null;

  async function sendChatMessageFallback(message, typingNode, signal) {
    const response = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message }),
      signal
    });
    const result = await response.json();
    if (typingNode) typingNode.remove();

    if (response.ok && result.ok && result.reply) {
      appendChatMessage('agent', result.reply, {
        sources: result.sources || [],
        latencyMs: result.latencyMs,
        timestamp: result.timestamp,
        intentType: result.intentType
      });
    } else {
      appendChatMessage(
        'agent',
        result.message || 'Hệ thống đang bận trong giây lát. Bạn vui lòng để lại SĐT để kỹ sư liên hệ ngay nhé!'
      );
    }
  }

  async function sendChatMessage(rawText) {
    const message = String(rawText || '').trim();
    if (!message || !chatSendBtn || chatSendBtn.disabled) return;

    chatSendBtn.disabled = true;
    if (chatInput) chatInput.value = '';
    await loadChatHistory();
    appendChatMessage('user', message);

    const typingNode = appendChatMessage('agent', 'Đang truy xuất CSDL & tài liệu RAG…');
    if (typingNode) {
      typingNode.classList.add('chat-msg--typing');
      const tb = typingNode.querySelector('.chat-msg__bubble');
      if (tb) tb.dataset.phase = 'typing';
    }

    const abortController = new AbortController();
    activeChatAbortController = abortController;

    try {
      const response = await fetch('/api/chat/stream', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'text/event-stream'
        },
        body: JSON.stringify({ message }),
        signal: abortController.signal
      });

      const contentType = String(response.headers.get('content-type') || '').toLowerCase();
      if (!response.ok || !response.body || !contentType.includes('text/event-stream')) {
        if (response.status === 404 || response.status === 405) {
          await sendChatMessageFallback(message, typingNode, abortController.signal);
          return;
        }
        let errMsg = '';
        try {
          const errJson = await response.json();
          errMsg = errJson.message || '';
        } catch {
          errMsg = '';
        }
        if (typingNode) typingNode.remove();
        appendChatMessage(
          'agent',
          errMsg || 'Hệ thống đang bận trong giây lát. Bạn vui lòng để lại SĐT để kỹ sư liên hệ ngay nhé!'
        );
        return;
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';
      let streamedText = '';
      let finalPayload = null;
      let streamError = null;
      const bubble = typingNode?.querySelector('.chat-msg__bubble') || null;

      const handleEventBlock = (rawBlock) => {
        const lines = rawBlock.split(/\r?\n/);
        let eventName = 'message';
        const dataLines = [];
        for (const line of lines) {
          if (line.startsWith('event:')) eventName = line.slice(6).trim();
          else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
        }
        if (dataLines.length === 0) return;
        let payload = null;
        try {
          payload = JSON.parse(dataLines.join('\n'));
        } catch {
          return;
        }
        if (eventName === 'token' && payload && typeof payload.delta === 'string') {
          streamedText += payload.delta;
          if (typingNode) typingNode.classList.remove('chat-msg--typing');
          if (bubble) {
            bubble.dataset.phase = 'streaming';
            bubble.textContent = streamedText;
            if (chatMessages) chatMessages.scrollTop = chatMessages.scrollHeight;
          }
        } else if (eventName === 'replace' && payload && typeof payload.reply === 'string') {
          streamedText = payload.reply;
          if (typingNode) typingNode.classList.remove('chat-msg--typing');
          if (bubble) {
            bubble.dataset.phase = 'streaming';
            bubble.innerHTML = '';
            renderChatAnswer(bubble, payload.reply);
            if (chatMessages) chatMessages.scrollTop = chatMessages.scrollHeight;
          }
        } else if (eventName === 'done' && payload) {
          finalPayload = payload;
        } else if (eventName === 'error' && payload) {
          streamError = payload;
        }
      };

      while (true) {
        const { value, done } = await reader.read();
        if (value) {
          buffer += decoder.decode(value, { stream: !done });
          const blocks = buffer.split(/\r?\n\r?\n/);
          buffer = blocks.pop() || '';
          for (const block of blocks) {
            if (block.trim()) handleEventBlock(block);
          }
        }
        if (done) {
          buffer += decoder.decode();
          if (buffer.trim()) handleEventBlock(buffer);
          break;
        }
      }

      if (streamError) {
        if (typingNode) typingNode.remove();
        appendChatMessage(
          'agent',
          streamError.message || 'Hệ thống đang bận trong giây lát. Bạn vui lòng để lại SĐT để kỹ sư liên hệ ngay nhé!'
        );
      } else if (finalPayload && finalPayload.ok && finalPayload.reply) {
        if (typingNode && bubble) {
          typingNode.classList.remove('chat-msg--typing');
          bubble.dataset.phase = 'done';
          bubble.innerHTML = '';
          renderChatAnswer(bubble, finalPayload.reply);
          updateChatMessageMeta(typingNode, {
            sources: finalPayload.sources || [],
            latencyMs: finalPayload.latencyMs,
            timestamp: finalPayload.timestamp,
            intentType: finalPayload.intentType
          });
          if (chatMessages) chatMessages.scrollTop = chatMessages.scrollHeight;
        } else {
          if (typingNode) typingNode.remove();
          appendChatMessage('agent', finalPayload.reply, {
            sources: finalPayload.sources || [],
            latencyMs: finalPayload.latencyMs,
            timestamp: finalPayload.timestamp,
            intentType: finalPayload.intentType
          });
        }
      } else {
        if (typingNode) typingNode.remove();
        appendChatMessage(
          'agent',
          'Kết nối tạm thời gián đoạn trước khi hoàn tất kiểm duyệt câu trả lời. Bạn vui lòng gửi lại tin nhắn nhé!'
        );
      }
    } catch (err) {
      if (err && err.name === 'AbortError') {
        if (typingNode && typingNode.isConnected) typingNode.remove();
        return;
      }
      if (typingNode) typingNode.remove();
      appendChatMessage(
        'agent',
        'Kết nối tạm thời gián đoạn. Bạn có thể để lại yêu cầu tại mục Nhận tư vấn miễn phí hoặc thử gửi lại tin nhắn.'
      );
    } finally {
      if (activeChatAbortController === abortController) {
        activeChatAbortController = null;
      }
      chatSendBtn.disabled = false;
      chatInput?.focus({ preventScroll: true });
    }
  }

  chatToggleBtn?.addEventListener('click', () => {
    const isOpen = chatPanel && !chatPanel.hidden;
    setChatOpen(!isOpen, chatToggleBtn);
  });

  async function resetChatConversation() {
    if (activeChatAbortController) {
      activeChatAbortController.abort();
      activeChatAbortController = null;
    }
    if (chatResetBtn) chatResetBtn.disabled = true;
    try {
      await fetch('/api/chat/reset', {
        method: 'POST',
        signal: AbortSignal.timeout(5000),
      });
    } catch {
      // Ignore network hiccup and still clear local chat UI
    } finally {
      chatHistoryRequest = Promise.resolve();
      if (chatMessages) {
        chatMessages.innerHTML = initialChatMarkup;
        chatMessages.scrollTop = 0;
      }
      if (chatInput) {
        chatInput.value = '';
        chatInput.focus();
      }
      if (chatResetBtn) chatResetBtn.disabled = false;
    }
  }

  chatResetBtn?.addEventListener('click', () => {
    resetChatConversation();
  });

  chatCloseBtn?.addEventListener('click', () => {
    setChatOpen(false);
  });

  document.querySelectorAll('[data-open-chat]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const topic = btn.getAttribute('data-open-chat');
      setChatOpen(true, btn);
      if (topic && chatInput && !chatInput.value) {
        chatInput.placeholder = `Trao đổi về: ${topic}…`;
      }
    });
  });

  document.querySelectorAll('[data-quick-msg]').forEach((chip) => {
    chip.addEventListener('click', () => {
      const msg = chip.getAttribute('data-quick-msg');
      if (msg) sendChatMessage(msg);
    });
  });

  chatForm?.addEventListener('submit', (e) => {
    e.preventDefault();
    sendChatMessage(chatInput?.value || '');
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && chatPanel && !chatPanel.hidden) {
      setChatOpen(false);
    }
  });

  if (initialParams.get('chat') === 'open') {
    setChatOpen(true);
  }
})();
