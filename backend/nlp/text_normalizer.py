from __future__ import annotations

import difflib
import re
import unicodedata

# Common Vietnamese chat abbreviations & IT domain shorthand (post tone-stripping)
ABBREVIATIONS: dict[str, str] = {
    "ko": "khong",
    "k": "khong",
    "kh": "khong",
    "hok": "khong",
    "dc": "duoc",
    "dk": "dang ky",
    "dky": "dang ky",
    "dki": "dang ky",
    "bn": "bao nhieu",
    "bnh": "bao nhieu",
    "nhiu": "nhieu",
    "nv": "nhan vien",
    "kt": "ky thuat",
    "ktv": "ky thuat vien",
    "dv": "dich vu",
    "sp": "san pham",
    "km": "khuyen mai",
    "ht": "ho tro",
    "tt": "thanh toan",
    "ck": "chuyen khoan",
    "hd": "hop dong",
    "thg": "thang",
    "th": "thang",
    "cs": "cloud server",
    "colo": "colocation",
    "hdh": "he dieu hanh",
    "win": "windows",
    "cskh": "cham soc khach hang",
    "sl": "so luong",
    "ntn": "nhu the nao",
    "vs": "voi",
    "mk": "mat khau",
    "tk": "tai khoan",
    "sd": "su dung",
    "tvan": "tu van",
    "tv": "tu van",
    "nc": "nang cap",
    "hc": "ha cap",
    "gh": "gia han",
    "ncc": "nha cung cap",
    "bnk": "bao nhieu",
    "dt": "dien thoai",
    "sdt": "so dien thoai",
    "ll": "lien lac",
    "lh": "lien he",
    "gap": "gap",
    "k8s": "kubernetes",
    "sg": "singapore",
    "hcm": "ho chi minh",
    "hn": "ha noi",
    "bd": "binh duong",
    "bw": "bang thong",
    "dc": "duoc",
    "km": "khuyen mai",
    "bk": "backup",
    "dl": "du lieu",
    "cty": "cong ty",
    "dn": "doanh nghiep",
}

# Common domain/Vietnamese typos (post tone-stripping)
COMMON_TYPOS: dict[str, str] = {
    "clould": "cloud",
    "clod": "cloud",
    "colud": "cloud",
    "sever": "server",
    "sevre": "server",
    "serer": "server",
    "sevr": "server",
    "colocaton": "colocation",
    "colocaton": "colocation",
    "colocasion": "colocation",
    "emai": "email",
    "emial": "email",
    "cauhinh": "cau hinh",
    "cauhnh": "cau hinh",
    "khuyenmai": "khuyen mai",
    "khuyem": "khuyen",
    "baomat": "bao mat",
    "hieunang": "hieu nang",
    "ondinh": "on dinh",
    "tuvan": "tu van",
    "sosanh": "so sanh",
    "nangcap": "nang cap",
    "hacap": "ha cap",
    "giahan": "gia han",
    "hoantien": "hoan tien",
    "thanhtoan": "thanh toan",
    "dangky": "dang ky",
    "nhanvien": "nhan vien",
    "khieunai": "khieu nai",
    "chuyendoi": "chuyen doi",
    "chuyen": "chuyen",
    "thang": "thang",
    "thangg": "thang",
    "giaca": "gia ca",
    "ngansach": "ngan sach",
    "doanhnghep": "doanh nghiep",
    "canhan": "ca nhan",
    "ubntu": "ubuntu",
    "ubutu": "ubuntu",
    "ubunut": "ubuntu",
    "windown": "windows",
    "windos": "windows",
    "centos": "centos",
    "deban": "debian",
}

# Curated vocabulary for fuzzy token matching on subtle typos
DOMAIN_FUZZY_VOCAB: tuple[str, ...] = (
    "cloud",
    "server",
    "colocation",
    "email",
    "vps",
    "cau",
    "hinh",
    "gia",
    "khuyen",
    "mai",
    "uu",
    "dai",
    "tu",
    "van",
    "so",
    "sanh",
    "hieu",
    "nang",
    "bao",
    "mat",
    "on",
    "dinh",
    "dang",
    "ky",
    "thanh",
    "toan",
    "ho",
    "tro",
    "ky",
    "thuat",
    "nang",
    "cap",
    "ha",
    "gia",
    "han",
    "huy",
    "hoan",
    "tien",
    "chuyen",
    "doi",
    "nha",
    "cung",
    "cap",
    "khieu",
    "nai",
    "nhan",
    "vien",
    "dich",
    "vu",
    "ngan",
    "sach",
    "doanh",
    "nghiep",
    "ca",
    "nhan",
    "ubuntu",
    "windows",
    "debian",
    "centos",
    "linux",
    "location",
    "local",
)


def strip_vietnamese_tones(text: str) -> str:
    """Remove Vietnamese diacritics and normalize đ/Đ to d/D."""
    if not text:
        return ""
    replaced = text.replace("đ", "d").replace("Đ", "D")
    normalized = unicodedata.normalize("NFD", replaced)
    return "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")


_DOMAIN_FUZZY_VOCAB_LONG: tuple[str, ...] = tuple(w for w in DOMAIN_FUZZY_VOCAB if len(w) >= 5)


def fuzzy_correct_token(token: str, cutoff: float = 0.84) -> str:
    """Correct minor character typos against curated domain vocabulary (5+ char tokens only)."""
    if len(token) < 5 or not token.isalpha():
        return token
    if token in DOMAIN_FUZZY_VOCAB:
        return token
    matches = difflib.get_close_matches(token, _DOMAIN_FUZZY_VOCAB_LONG, n=1, cutoff=cutoff)
    return matches[0] if matches else token


def normalize_vietnamese_text(text: str, enable_fuzzy: bool = True) -> str:
    """
    Normalize customer text for NLU:
    - Lowercase & strip Vietnamese tones
    - Preserve numbers and units (e.g., 500k, 1.5tr, 16gb, 1tb)
    - Expand common chat abbreviations and fix curated typos
    """
    if not text:
        return ""

    cleaned = strip_vietnamese_tones(text).lower()
    # Keep alphanumeric, dots inside numbers/versions, slashes, +, -, and spaces
    cleaned = re.sub(r"[^\w\s.+/-]", " ", cleaned)
    # Normalize spaces around punctuation except decimal/version dots
    cleaned = re.sub(r"(?<!\d)\.(?!\d)", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    if not cleaned:
        return ""

    tokens = cleaned.split()
    expanded_tokens: list[str] = []

    for tok in tokens:
        if tok in ABBREVIATIONS:
            expanded = ABBREVIATIONS[tok].split()
            expanded_tokens.extend(expanded)
            continue
        if tok in COMMON_TYPOS:
            expanded = COMMON_TYPOS[tok].split()
            expanded_tokens.extend(expanded)
            continue
        if enable_fuzzy:
            tok = fuzzy_correct_token(tok)
        expanded_tokens.append(tok)

    return re.sub(r"\s+", " ", " ".join(expanded_tokens)).strip()
