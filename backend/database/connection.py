import os
import queue
import subprocess
import threading
import time
import weakref
from pathlib import Path
import psycopg
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PG_ENV_PATH = PROJECT_ROOT / ".postgresql" / "connection.env"
ROOT_ENV_PATH = PROJECT_ROOT / ".env"

# Nạp cấu hình PostgreSQL cục bộ trước, sau đó nạp .env dự án
if PG_ENV_PATH.exists():
    load_dotenv(PG_ENV_PATH, override=False)
if ROOT_ENV_PATH.exists():
    load_dotenv(ROOT_ENV_PATH, override=False)

_POOL_MAX_SIZE = max(4, int(os.getenv("DB_POOL_MAX_SIZE", "25")))
_POOL_LOCK = threading.Lock()
_POOL_QUEUE: queue.LifoQueue = queue.LifoQueue(maxsize=_POOL_MAX_SIZE)
_POOL_CREATED = 0
_POOL_SIGNATURE: tuple[str, int, str, str, str] | None = None
_DB_DOWN_UNTIL = 0.0
_DB_COOLDOWN_SEC = float(os.getenv("DB_CIRCUIT_COOLDOWN_SEC", "5.0"))


def get_db_config() -> dict:
    return {
        "host": os.getenv("DB_HOST", "127.0.0.1"),
        "port": int(os.getenv("DB_PORT", "5432")),
        "dbname": os.getenv("DB_NAME", "rag_chatbot"),
        "user": os.getenv("DB_USER", "postgres"),
        "password": os.getenv("DB_PASSWORD", ""),
    }


def _open_raw_connection(cfg: dict):
    timeout_s = 1 if cfg["host"] in ("127.0.0.1", "localhost") else 2
    return psycopg.connect(
        host=cfg["host"],
        port=cfg["port"],
        dbname=cfg["dbname"],
        user=cfg["user"],
        password=cfg["password"],
        connect_timeout=timeout_s,
    )


def is_db_circuit_open() -> bool:
    return time.monotonic() < _DB_DOWN_UNTIL


class _PooledConnection:
    """Thin wrapper that returns healthy connections to the pool on close() / __exit__."""

    def __init__(self, raw_conn, signature: tuple[str, int, str, str, str]):
        self._raw = raw_conn
        self._signature = signature
        self._released = False

    def __getattr__(self, item):
        return getattr(self._raw, item)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None:
            try:
                self._raw.rollback()
            except Exception:
                pass
        self.close()
        return False

    def close(self) -> None:
        if self._released:
            return
        self._released = True
        _release_raw_connection(self._raw, self._signature)


_PGVECTOR_REG_LOCK = threading.Lock()
_PGVECTOR_REGISTERED_CONNS: weakref.WeakSet = weakref.WeakSet()
_HAS_PGVECTOR_COLUMN: bool | None = None


def unwrap_connection(conn):
    """Return underlying psycopg.Connection from _PooledConnection (or conn itself)."""
    return getattr(conn, "_raw", conn)


def detect_pgvector_column(conn) -> bool:
    """Detect whether public.rag_chunks has a pgvector `embedding` column (cached for real psycopg connections)."""
    global _HAS_PGVECTOR_COLUMN
    is_real_pg = isinstance(unwrap_connection(conn), psycopg.Connection)
    if is_real_pg and _HAS_PGVECTOR_COLUMN is not None:
        return _HAS_PGVECTOR_COLUMN

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'rag_chunks'
                  AND column_name = 'embedding'
            );
            """
        )
        detected = bool(cur.fetchone()[0])
    if is_real_pg:
        _HAS_PGVECTOR_COLUMN = detected
    return detected


def register_pgvector(conn) -> None:
    """Safely register pgvector adapters on the underlying psycopg.Connection (idempotent per raw conn)."""
    raw_conn = unwrap_connection(conn)
    with _PGVECTOR_REG_LOCK:
        if raw_conn in _PGVECTOR_REGISTERED_CONNS:
            return
    from pgvector.psycopg import register_vector

    register_vector(raw_conn)
    with _PGVECTOR_REG_LOCK:
        _PGVECTOR_REGISTERED_CONNS.add(raw_conn)


def _reset_pool_if_needed(sig: tuple[str, int, str, str, str]) -> None:
    global _POOL_SIGNATURE, _POOL_CREATED
    if _POOL_SIGNATURE == sig:
        return
    with _POOL_LOCK:
        if _POOL_SIGNATURE == sig:
            return
        while True:
            try:
                old = _POOL_QUEUE.get_nowait()
                try:
                    old.close()
                except Exception:
                    pass
            except queue.Empty:
                break
        _POOL_CREATED = 0
        _POOL_SIGNATURE = sig


def _release_raw_connection(raw_conn, sig: tuple[str, int, str, str, str]) -> None:
    global _POOL_CREATED
    if raw_conn is None:
        return
    try:
        if getattr(raw_conn, "closed", False) or _POOL_SIGNATURE != sig:
            with _POOL_LOCK:
                if _POOL_CREATED > 0 and _POOL_SIGNATURE == sig:
                    _POOL_CREATED -= 1
            try:
                raw_conn.close()
            except Exception:
                pass
            return
        try:
            raw_conn.rollback()
        except Exception:
            pass
        _POOL_QUEUE.put_nowait(raw_conn)
    except Exception:
        with _POOL_LOCK:
            if _POOL_CREATED > 0 and _POOL_SIGNATURE == sig:
                _POOL_CREATED -= 1
        try:
            raw_conn.close()
        except Exception:
            pass


def get_connection():
    """Trả về kết nối PostgreSQL từ connection pool an toàn đa luồng kèm circuit breaker."""
    global _POOL_CREATED, _DB_DOWN_UNTIL
    now = time.monotonic()
    if now < _DB_DOWN_UNTIL:
        raise psycopg.OperationalError("PostgreSQL circuit breaker open (cooldown).")

    cfg = get_db_config()
    sig = (cfg["host"], cfg["port"], cfg["dbname"], cfg["user"], cfg["password"])
    _reset_pool_if_needed(sig)

    while True:
        try:
            raw_conn = _POOL_QUEUE.get_nowait()
        except queue.Empty:
            raw_conn = None

        if raw_conn is not None:
            if not getattr(raw_conn, "closed", False):
                return _PooledConnection(raw_conn, sig)
            with _POOL_LOCK:
                if _POOL_CREATED > 0:
                    _POOL_CREATED -= 1
            continue

        create_new = False
        with _POOL_LOCK:
            if time.monotonic() < _DB_DOWN_UNTIL:
                raise psycopg.OperationalError("PostgreSQL circuit breaker open (cooldown).")
            if _POOL_CREATED < _POOL_MAX_SIZE:
                _POOL_CREATED += 1
                create_new = True

        if create_new:
            try:
                raw_conn = _open_raw_connection(cfg)
                _DB_DOWN_UNTIL = 0.0
                return _PooledConnection(raw_conn, sig)
            except Exception:
                with _POOL_LOCK:
                    _DB_DOWN_UNTIL = time.monotonic() + _DB_COOLDOWN_SEC
                    if _POOL_CREATED > 0:
                        _POOL_CREATED -= 1
                raise

        # Pool saturated: wait up to 15s for a connection to return
        raw_conn = _POOL_QUEUE.get(timeout=15)
        if not getattr(raw_conn, "closed", False):
            return _PooledConnection(raw_conn, sig)
        with _POOL_LOCK:
            if _POOL_CREATED > 0:
                _POOL_CREATED -= 1


def ensure_local_postgresql_started() -> bool:
    """
    Kiểm tra kết nối PostgreSQL; nếu chưa bật và có sẵn cụm .postgresql/cluster cục bộ
    thì tự động khởi chạy pg_ctl.exe an toàn (không làm mất hay ghi đè dữ liệu).
    """
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
                return True
    except Exception:
        pass

    if os.getenv("DB_RUNTIME") == "docker":
        return False

    runtime_dir = PROJECT_ROOT / ".postgresql"
    cluster_dir = runtime_dir / "cluster"
    pg_ctl = runtime_dir / "pgsql" / "bin" / "pg_ctl.exe"
    log_file = runtime_dir / "postgresql.log"

    if not (cluster_dir / "PG_VERSION").exists() or not pg_ctl.exists():
        return False

    cfg = get_db_config()
    subprocess.run(
        [
            str(pg_ctl),
            "-D",
            str(cluster_dir),
            "-l",
            str(log_file),
            "-o",
            f"-p {cfg['port']} -h 127.0.0.1",
            "-w",
            "start",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )

    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
                return True
    except Exception:
        return False
