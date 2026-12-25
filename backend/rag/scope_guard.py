import re
import unicodedata


"""
Scope Guard for IT Services Customer Support Chatbot.
"""

SERVICE_KEYWORDS = [
    # Cloud Server / Cloud VPS / VPS Global
    "cloud server", "cloud servers", "cloud vps", "cloud vps global",
    "vps", "vps global", "vps quoc te", "vps singapore",
    "may chu ao", "may chu cloud", "thue vps", "thue cloud server",

    # Cloud GPU & GPU Server
    "cloud gpu", "gpu cloud", "gpu server", "gpu servers", "may chu gpu",
    "vgpu", "nvidia a100", "nvidia quadro", "tesla l4", "tesla t4",
    "rtx a6000", "vram",

    # Dedicated Server
    "dedicated server", "dedicated servers", "server vat ly",
    "may chu vat ly", "thue may chu rieng", "may chu rieng", "bare metal",

    # Email Server
    "email server", "mail server", "may chu email", "email doanh nghiep",

    # Colocation
    "colocation", "co-location", "thue cho dat", "cho dat may chu",

    # CDN & Streaming
    "cdn", "content delivery network", "cdn streaming", "streaming",
    "livestream", "live stream", "video on demand", "vod",
    "mang phan phoi noi dung",

    # Cloud Storage & Cloud Backup
    "cloud storage", "luu tru dam may", "object storage", "block storage",
    "personal cloud", "enterprise cloud", "private cloud", "hybrid cloud",
    "cloud nas", "cloud camera", "cloud backup", "backup cloud",
    "sao luu cloud", "sao luu may chu", "disaster recovery",
]

TECHNICAL_KEYWORDS = [
    "cpu", "vcpu", "core", "cores", "thread", "threads", "ram", "vram",
    "gpu", "nvidia", "intel xeon", "amd", "xeon gold",
    "ssd", "nvme", "hdd", "disk", "storage", "dung luong", "luu tru", "o cung",
    "bandwidth", "bang thong", "traffic", "luu luong", "network", "mang",
    "latency", "do tre", "ping", "ip", "ipv4", "ipv6", "cap bien", "quoc te",
    "firewall", "ddos", "bao mat", "ssl", "tls", "ma hoa", "vnc",
    "openstack", "ceph", "ao hoa", "hypervisor", "proxmox", "vmware",
    "kubernetes", "docker", "linux", "ubuntu", "debian", "centos",
    "rocky linux", "freebsd", "windows server",
    "tri tue nhan tao", "artificial intelligence", "machine learning",
    "deep learning", "training ai", "huan luyen ai", "big data",
    "render 3d", "render video", "ldplayer", "bluestacks", "noxplayer",
    "gia lap android", "database", "co so du lieu", "web server",
    "website", "hosting", "mysql", "postgresql", "sql server",
]

# Chỉ giữ các cụm từ tư vấn gắn với bối cảnh dịch vụ/hệ thống (tránh từ đơn chung chung như "giá", "tư vấn")
DOMAIN_CONSULTATION_KEYWORDS = [
    "cung cap nhung dich vu gi", "cung cap dich vu nao",
    "cac dich vu cua ben ban", "dich vu ben ban", "dich vu cua cong ty",
    "dich vu 168winwin", "168winwin cung cap", "ben ban co dich vu",
    "goi dich vu", "bang gia dich vu", "cau hinh nao",
    "bao nhieu user", "bao nhieu nguoi dung", "nguoi dung dong thoi",
    "user dong thoi", "chiu tai", "kha nang chiu tai",
    "bao nhieu ram", "bao nhieu cpu", "bao nhieu vcpu",
    "bao nhieu gpu", "bao nhieu vram", "bao nhieu ssd",
    "bao nhieu dung luong", "bao nhieu bang thong",
    "hop dong", "gia han", "het han", "uptime", "sla",
    # Bổ sung từ khóa khuyến mãi, chiết khấu & thanh toán/pháp lý
    "khuyen mai", "uu dai", "giam gia", "chiet khau", "voucher",
    "chuong trinh khuyen mai", "hoan tien", "hoa don vat", "xuat hoa don",
    "ma so thue", "mst", "tam ngung", "boi thuong", "khieu nai",
]

GENERAL_IT_KEYWORDS = [
    "may chu", "server", "ha tang", "dich vu it", "dich vu cntt",
    "cloud", "dam may", "datacenter", "data center", "trung tam du lieu",
    "backup", "sao luu", "khoi phuc du lieu", "trien khai he thong",
]

OUT_OF_SCOPE_MESSAGE = (
    "Xin lỗi, tôi là trợ lý tư vấn dịch vụ hạ tầng CNTT của doanh nghiệp. "
    "Tôi có thể hỗ trợ các nội dung liên quan đến Cloud Server, Cloud VPS (Việt Nam & Global Singapore), "
    "Cloud GPU, GPU Server, Dedicated Server, Cloud Storage, Cloud Backup, "
    "CDN & Streaming, Email Server và Colocation. "
    "Bạn có thể đặt câu hỏi về dịch vụ, cấu hình, báo giá hoặc nhu cầu triển khai hệ thống nhé."
)


def normalize_text(text: str) -> str:
    text = text.lower().strip()
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = text.replace("đ", "d")
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _compile_patterns(keywords: list[str]) -> list[tuple[str, re.Pattern]]:
    compiled = []
    for kw in keywords:
        norm_kw = normalize_text(kw)
        if norm_kw:
            pattern = re.compile(r"(?<![a-z0-9])" + re.escape(norm_kw) + r"(?![a-z0-9])")
            compiled.append((kw, pattern))
    return compiled


_SERVICE_PATTERNS = _compile_patterns(SERVICE_KEYWORDS)
_TECHNICAL_PATTERNS = _compile_patterns(TECHNICAL_KEYWORDS)
_CONSULTATION_PATTERNS = _compile_patterns(DOMAIN_CONSULTATION_KEYWORDS)
_GENERAL_IT_PATTERNS = _compile_patterns(GENERAL_IT_KEYWORDS)


def _match_patterns(normalized_question: str, patterns: list[tuple[str, re.Pattern]]) -> list[str]:
    return [raw_kw for raw_kw, pat in patterns if pat.search(normalized_question)]


def check_scope(question: str) -> dict:
    """
    Kiểm tra câu hỏi có thuộc phạm vi chatbot hay không.
    """
    if not question or not question.strip():
        raise ValueError("Câu hỏi không được để trống.")

    norm_q = normalize_text(question)

    for reason, patterns in (
        ("service_related", _SERVICE_PATTERNS),
        ("technical_related", _TECHNICAL_PATTERNS),
        ("consultation_related", _CONSULTATION_PATTERNS),
        ("general_it_related", _GENERAL_IT_PATTERNS),
    ):
        matches = _match_patterns(norm_q, patterns)
        if matches:
            return {
                "in_scope": True,
                "reason": reason,
                "matched_keywords": matches,
            }

    return {
        "in_scope": False,
        "reason": "out_of_scope",
        "matched_keywords": [],
    }