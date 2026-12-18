INSERT INTO customer_contracts (
    contract_code,
    customer_name,
    customer_phone,
    customer_email,
    plan_code,
    service_summary,
    start_date,
    end_date,
    billing_cycle,
    total_amount,
    status,
    notes
) VALUES
-- 1. EMAIL_SERVER (Gói EMAIL_STARTER: 420.000đ/tháng x 12 tháng + 8% VAT = 5.443.200đ)
(
    'HNSV260101',
    'CÔNG TY TNHH LOGISTICS Á CHÂU VIỆT NAM',
    '0912345601',
    'it-admin@achau-logistics.vn',
    'EMAIL_STARTER',
    'Email Server Starter (120GB lưu trữ, Anti-Spam độc lập, backup định kỳ hàng tuần 2 bản, hỗ trợ TLS/SMTP & forwarding Gmail).',
    '2026-10-01',
    '2027-09-30',
    'yearly',
    5443200.00,
    'active',
    'Đơn giá 420.000 VNĐ/tháng x 12 tháng (đã gồm 8% VAT). Tự động gia hạn nếu không thông báo trước 30 ngày.'
),
-- 2. DEDICATED_SERVER (Gói DEDICATED_2: 16 vCPU, 48GB RAM, 960GB SSD - giá hợp đồng riêng 2.600.000đ/tháng x 24 tháng + 10% VAT)
(
    'HNSV260102',
    'CÔNG TY CỔ PHẦN CÔNG NGHỆ NOVA HOLDINGS',
    '0912345602',
    'infra@novaholdings.vn',
    'DEDICATED_2',
    'Dedicated Server 2 (16 Core/vCPU, 48GB RAM ECC, 960GB SSD Enterprise), 01 IP tĩnh, đặt tại DC FPT Duy Tân, 300Mbps trong nước / 15Mbps quốc tế.',
    '2026-03-30',
    '2028-03-30',
    'semi_annual',
    68640000.00,
    'active',
    'Hợp đồng 24 tháng (2.600.000 VNĐ/tháng, thanh toán 6 tháng/lần, đã gồm 10% VAT). Bảo hành thay thế linh kiện miễn phí.'
),
-- 3. EMAIL_SERVER (Gói EMAIL_ADVANCED: 580.000đ/tháng x 6 tháng + 8% VAT = 3.758.400đ)
(
    'HNSV260103',
    'CÔNG TY TNHH ĐẦU TƯ VÀ THƯƠNG MẠI MINH PHÁT',
    '0912345603',
    'quantri@minhphat-invest.vn',
    'EMAIL_ADVANCED',
    'Email Server Advanced (200GB lưu trữ, quản trị tài khoản mail, cập nhật Antivirus hàng tuần, giới hạn SSH/RDP & lọc spam).',
    '2026-04-01',
    '2027-03-31',
    'semi_annual',
    3758400.00,
    'active',
    'Đơn giá 580.000 VNĐ/tháng, thanh toán 6 tháng/lần (đã gồm 8% VAT). Hỗ trợ kỹ thuật 24/7.'
),
-- 4. CLOUD_SERVER (Gói CS_B: 8 vCPU, 8GB RAM, 150GB SSD - 1.390.000đ/tháng x 12 tháng + 8% VAT = 18.014.400đ)
(
    'HNSV260104',
    'CÔNG TY CỔ PHẦN BÁN LẺ SỐ SAO MAI',
    '0912345604',
    'devops@saomairetail.vn',
    'CS_B',
    'SSD Cloud Server B (8 vCPU, 8GB RAM, 150GB SSD CEPH HA), IP tĩnh 103.142.26.45, Firewall lớp hạ tầng & Snapshot định kỳ.',
    '2026-01-10',
    '2027-01-09',
    'yearly',
    18014400.00,
    'expiring_soon',
    'Đơn giá 1.390.000 VNĐ/tháng x 12 tháng (đã gồm 8% VAT). Sắp hết hạn vào 09/01/2027.'
),
-- 5. CLOUD_VPS Việt Nam (Gói VPS_E: 5 vCPU, 4GB RAM, 80GB SSD - 669.000đ/tháng x 6 tháng + 8% VAT = 4.335.120đ)
(
    'HNSV260105',
    'CÔNG TY TNHH GIẢI PHÁP PHẦN MỀM KẾT NỐI TRẺ',
    '0912345605',
    'tech@ketnoitre.io',
    'VPS_E',
    'SSD Cloud VPS E (5 vCPU, 4GB RAM, 80GB SSD Enterprise), Ubuntu 22.04 LTS, IP tĩnh 103.142.26.88.',
    '2026-07-01',
    '2026-12-31',
    'semi_annual',
    4335120.00,
    'expiring_soon',
    'Đơn giá 669.000 VNĐ/tháng x 6 tháng (đã gồm 8% VAT). Khách đang cân nhắc nâng cấp lên gói CS_A khi gia hạn.'
),
-- 6. CLOUD_VPS Global Singapore (Gói VPS_SG_E: 4 vCPU, 8GB RAM, 160GB SSD - 1.450.000đ/tháng x 12 tháng + 8% VAT = 18.792.000đ)
(
    'HNSV260106',
    'CÔNG TY TNHH THƯƠNG MẠI XUYÊN BIÊN GIỚI PACIFIC',
    '0912345606',
    'ops@pacific-crossborder.com',
    'VPS_SG_E',
    'VPS Global E Singapore (4 vCPU, 8GB RAM, 160GB SSD), IP Singapore 45.118.132.19, tối ưu kết nối quốc tế & API thanh toán.',
    '2026-06-15',
    '2027-06-14',
    'yearly',
    18792000.00,
    'active',
    'Đơn giá 1.450.000 VNĐ/tháng x 12 tháng (đã gồm 8% VAT).'
),
-- 7. CLOUD_GPU (Gói CLOUD_GPU_D: 3 vCPU, 30GB RAM, 700GB SSD - 16.517.000đ/tháng x 6 tháng + 8% VAT = 107.030.160đ)
(
    'HNSV260107',
    'CÔNG TY CỔ PHẦN TRÍ TUỆ NHÂN TẠO ĐẠI VIỆT AI',
    '0912345607',
    'ml-team@daivietai.vn',
    'CLOUD_GPU_D',
    'CLOUD GPU D (vGPU NVIDIA A100, 3 vCPU, 30GB RAM, 700GB SSD), cài sẵn CUDA 12.2 & Docker phục vụ suy luận LLM/OCR.',
    '2026-09-01',
    '2027-02-28',
    'semi_annual',
    107030160.00,
    'active',
    'Đơn giá 16.517.000 VNĐ/tháng x 6 tháng (đã gồm 8% VAT). Hỗ trợ kỹ thuật 24/7.'
),
-- 8. GPU_SERVER (Gói GPU_SERVER_2: 20 vCPU, 64GB RAM, 960GB SSD - giá hợp đồng riêng 14.000.000đ/tháng x 12 tháng + 8% VAT)
(
    'HNSV260108',
    'VIỆN NGHIÊN CỨU DỮ LIỆU VÀ THỊ GIÁC MÁY TÍNH HÀ NỘI',
    '0912345608',
    'lab@hanoicv-research.org.vn',
    'GPU_SERVER_2',
    'GPU SERVER 2 (20 Core/vCPU, 64GB RAM ECC, 960GB SSD NVMe, card GPU rời chuyên dụng), IP tĩnh 103.142.27.12.',
    '2026-05-01',
    '2027-04-30',
    'yearly',
    181440000.00,
    'active',
    'Hợp đồng nghiên cứu 12 tháng (14.000.000 VNĐ/tháng, đã gồm 8% VAT).'
),
-- 9. COLOCATION (Gói COLO_A500: 3.000.000đ/tháng x 12 tháng + 8% VAT = 38.880.000đ)
(
    'HNSV260109',
    'CÔNG TY CỔ PHẦN CHỨNG KHOÁN VÀ TÀI CHÍNH AN BÌNH',
    '0912345609',
    'datacenter@abfinance.vn',
    'COLO_A500',
    'Colo A - 500 (Thuê chỗ đặt máy chủ tại Datacenter Tier III, nguồn điện dự phòng N+1 công suất 500W, IP tĩnh & cổng mạng tốc độ cao).',
    '2026-02-01',
    '2027-01-31',
    'yearly',
    38880000.00,
    'active',
    'Đơn giá 3.000.000 VNĐ/tháng x 12 tháng (đã gồm 8% VAT). Hỗ trợ KVM và reboot vật lý 24/7.'
),
-- 10. CLOUD_STORAGE (Gói CLOUD_STORAGE_1TB: 1024GB - 299.000đ/tháng x 12 tháng + 8% VAT = 3.875.040đ)
(
    'HNSV260110',
    'CÔNG TY TNHH CHUỖI BÁN LẺ VÀ CAMERA GIÁM SÁT BẮC VIỆT',
    '0912345610',
    'storage@bacvietsecurity.vn',
    'CLOUD_STORAGE_1TB',
    'Cloud Storage (1 TB/Tháng - 1024GB lưu trữ đám mây S3-Compatible đồng bộ dữ liệu nội bộ & camera).',
    '2026-08-15',
    '2027-08-14',
    'yearly',
    3875040.00,
    'active',
    'Đơn giá 299.000 VNĐ/tháng x 12 tháng (đã gồm 8% VAT).'
),
-- 11. CLOUD_BACKUP (Gói CLOUD_BACKUP_E: 80GB - 201.000đ/tháng x 12 tháng + 8% VAT = 2.604.960đ)
(
    'HNSV260111',
    'CÔNG TY CỔ PHẦN GIÁO DỤC TRỰC TUYẾN EDULIVE',
    '0912345611',
    'backup@edulive.edu.vn',
    'CLOUD_BACKUP_E',
    'Cloud Backup - Cloud VPS E (80GB dung lượng sao lưu tự động định kỳ off-site cho hệ thống web & cơ sở dữ liệu).',
    '2026-11-01',
    '2027-10-31',
    'yearly',
    2604960.00,
    'active',
    'Đơn giá 201.000 VNĐ/tháng x 12 tháng (đã gồm 8% VAT).'
),
-- 12. CLOUD_VPS hết hạn (Gói VPS_C: 3 vCPU, 2GB RAM, 50GB SSD - 339.000đ/tháng x 6 tháng + 8% VAT = 2.196.720đ)
(
    'HNSV260112',
    'CÔNG TY TNHH KIẾN TRÚC VÀ XÂY DỰNG TÂN ĐÔ',
    '0912345612',
    'admin@tando-arch.vn',
    'VPS_C',
    'SSD Cloud VPS C (3 vCPU, 2GB RAM, 50GB SSD), IP tĩnh 103.142.26.199.',
    '2026-06-01',
    '2026-12-01',
    'semi_annual',
    2196720.00,
    'expired',
    'Đơn giá 339.000 VNĐ/tháng x 6 tháng (đã gồm 8% VAT). Đã hết hạn ngày 01/12/2026, đang ở trạng thái tạm khóa chờ gia hạn.'
)
ON CONFLICT (contract_code) DO NOTHING;
