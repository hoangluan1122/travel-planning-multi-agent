"""Product data: accounts, sessions, saved trips, favourites, places seen, reviews, reports,
daily usage counts, contact messages, cached place searches and the admin audit log, in PostgreSQL (TRAVELMATE_DATABASE_URL=postgresql://…) or, with no
URL, one SQLite file.

Queries are written once with `?` placeholders; `Db` adapts them for psycopg.

Security notes:
- Passwords are hashed with scrypt and a per-user salt; never stored or logged in clear.
- Session and password-reset tokens are random 32-byte values; only their SHA-256 is stored,
  so a copy of the database cannot be used to sign in.
- Every query is parameterised. Calls are synchronous; the API runs them in a worker thread.
"""

# Cơ sở dữ liệu sản phẩm: tài khoản, phiên đăng nhập, chuyến đi, yêu thích, địa điểm, đánh giá, báo cáo,
# lượt dùng AI, tin nhắn liên hệ, bộ nhớ đệm địa điểm và nhật ký admin. Chạy trên PostgreSQL (Render + Neon)
# hoặc một file SQLite khi chạy ở máy, với cùng một bộ câu lệnh SQL. Các hàm ở đây là hàm đồng bộ (chặn);
# API gọi chúng qua asyncio.to_thread để không chặn máy chủ.

import hashlib
import hmac
import json
import logging
import secrets
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core import perf

logger = logging.getLogger(__name__)

SESSION_TTL_S = 30 * 24 * 3600
# PostgreSQL (Neon) ở xa máy chủ: mở kết nối mới tốn bắt tay TLS + xác thực cho mỗi câu lệnh. Giữ vài kết nối
# rảnh để dùng lại; kết nối rảnh quá IDLE_AGE_S thì bỏ (Neon cắt kết nối rảnh, máy chủ có thể đã ngủ).
IDLE_MAX, IDLE_AGE_S, IDLE_PING_S = 4, 60, 10
# Danh sách chuyến đi chỉ cần số ngày và mã yêu cầu trong cột result (JSON ~70 KB mỗi chuyến): cơ sở dữ liệu
# tự rút hai giá trị này, máy chủ không tải cả cột về. Mỗi khoá là (SQLite, PostgreSQL).
JSON_FIELDS = {
    "TRIP_DAYS": ("json_array_length(trips.result, '$.draft.days')",
                  "json_array_length((trips.result::json)->'draft'->'days')"),
    "TRIP_REQUEST_ID": ("json_extract(trips.result, '$.request_id')", "(trips.result::json)->>'request_id'"),
}
# Trang danh sách chuyến đi: mặc định 100, tối đa 200; trang sau đi tiếp bằng con trỏ (không OFFSET).
TRIPS_PAGE, TRIPS_PAGE_MAX = 100, 200
# Yêu thích và đánh giá của tôi: trả tối đa 200 mục mới nhất.
LIST_MAX = 200
# Danh sách địa điểm bị ẩn được đọc ở mọi lượt tìm: nhớ 30 giây (ẩn/hiện trên máy chủ này xoá ngay bản nhớ).
HIDDEN_TTL_S = 30
RESET_TTL_S = 30 * 60
SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL, password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'locked')),
    interests TEXT NOT NULL DEFAULT '[]', created_at DOUBLE PRECISION NOT NULL, last_login DOUBLE PRECISION
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at DOUBLE PRECISION NOT NULL, expires_at DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS resets (
    token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at DOUBLE PRECISION NOT NULL, used INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS trips (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, title TEXT NOT NULL,
    request TEXT NOT NULL, result TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL, updated_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS trips_by_user ON trips(user_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS trip_shares (
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('viewer', 'editor')), created_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (trip_id, user_id)
);
CREATE INDEX IF NOT EXISTS trip_shares_by_user ON trip_shares(user_id);
CREATE TABLE IF NOT EXISTS places (
    id TEXT PRIMARY KEY, data TEXT NOT NULL, hidden INTEGER NOT NULL DEFAULT 0, admin_note TEXT NOT NULL DEFAULT '',
    first_seen DOUBLE PRECISION NOT NULL, last_seen DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS favorites (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, place_id TEXT NOT NULL REFERENCES places(id),
    created_at DOUBLE PRECISION NOT NULL, PRIMARY KEY (user_id, place_id)
);
CREATE TABLE IF NOT EXISTS reviews (
    id TEXT PRIMARY KEY, place_id TEXT NOT NULL REFERENCES places(id),
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5), text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'hidden')),
    moderation_note TEXT NOT NULL DEFAULT '', created_at DOUBLE PRECISION NOT NULL, updated_at DOUBLE PRECISION NOT NULL,
    UNIQUE (place_id, user_id)
);
CREATE INDEX IF NOT EXISTS reviews_by_place ON reviews(place_id, status);
CREATE INDEX IF NOT EXISTS reviews_by_user ON reviews(user_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY, review_id TEXT NOT NULL REFERENCES reviews(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, reason TEXT NOT NULL,
    resolved INTEGER NOT NULL DEFAULT 0, created_at DOUBLE PRECISION NOT NULL, UNIQUE (review_id, user_id)
);
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, title TEXT NOT NULL,
    state TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL, updated_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS chats_by_user ON chats(user_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS audit (
    id {AUTO_ID}, actor_id TEXT, action TEXT NOT NULL, target TEXT NOT NULL, at DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS daily_usage (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, day TEXT NOT NULL, kind TEXT NOT NULL,
    uses INTEGER NOT NULL, PRIMARY KEY (user_id, day, kind)
);
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY, user_id TEXT REFERENCES users(id) ON DELETE CASCADE, name TEXT NOT NULL,
    email TEXT NOT NULL, topic TEXT NOT NULL, text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'done')), created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_by_time ON messages(status, created_at DESC);
CREATE TABLE IF NOT EXISTS place_cache (
    key TEXT PRIMARY KEY, data TEXT NOT NULL, fetched_at DOUBLE PRECISION NOT NULL
);
"""

# Daily limits reset at midnight in Vietnam, where the users are.
VIETNAM = timezone(timedelta(hours=7))


# Ngày hôm nay theo giờ Việt Nam (hạn mức AI reset lúc 0 giờ VN).
def today_vn():
    return datetime.now(VIETNAM).date().isoformat()


# Thư viện PostgreSQL là tuỳ chọn; không cài thì chỉ dùng SQLite.
try:  # PostgreSQL driver is optional (extra "postgres")
    import psycopg
    from psycopg.rows import dict_row

    INTEGRITY_ERRORS = (sqlite3.IntegrityError, psycopg.IntegrityError)
except ImportError:  # pragma: no cover - exercised only without the extra
    psycopg = None
    INTEGRITY_ERRORS = (sqlite3.IntegrityError,)


def is_postgres_url(value):
    return str(value).startswith(("postgresql://", "postgres://"))


# Một kết nối, dùng như nhau trên SQLite và PostgreSQL. Dùng với `with`: thành công thì commit, lỗi thì
# rollback.
class Db:
    """One connection with the same interface on SQLite and PostgreSQL; commits on success."""

    def __init__(self, conn, postgres, release=None):
        self.conn, self.postgres, self.release = conn, postgres, release

    # SQLite dùng dấu ? cho tham số, PostgreSQL dùng %s: đổi tự động.
    def sql(self, statement):
        if self.postgres:
            statement = statement.replace("?", "%s").replace("GROUP_CONCAT(", "string_agg(")
        for token, (lite, pg) in JSON_FIELDS.items():
            statement = statement.replace(token, pg if self.postgres else lite)
        return statement

    def execute(self, statement, params=()):
        started = time.perf_counter()
        try:
            return self.conn.execute(self.sql(statement), params)
        finally:
            perf.add("db", started)

    def executemany(self, statement, rows):
        started = time.perf_counter()
        try:
            if self.postgres:
                with self.conn.cursor() as cursor:
                    cursor.executemany(self.sql(statement), rows)
            else:
                self.conn.executemany(self.sql(statement), rows)
        finally:
            perf.add("db", started)

    # PostgreSQL chạy autocommit: câu đọc lẻ chỉ tốn một vòng mạng (không BEGIN/ROLLBACK đi kèm); khối
    # `with db:` mở giao dịch thật (BEGIN ... COMMIT, lỗi thì ROLLBACK) như trước.
    def __enter__(self):
        if self.postgres:
            self._tx = self.conn.transaction()
            self._tx.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.postgres:
            self._tx.__exit__(exc_type, exc, tb)
        elif exc_type is None:
            self.conn.commit()
        else:
            self.conn.rollback()

    def close(self):
        if self.release is not None:
            self.release(self.conn)  # back to the store's idle connections, if still usable
        else:
            self.conn.close()


# Lỗi nghiệp vụ (email đã dùng, sai mật khẩu...) có câu thông báo an toàn để hiện cho người dùng, kèm mã
# HTTP.
class StoreError(Exception):
    """A business-rule failure with a message safe to show to the user."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# Băm mật khẩu bằng scrypt với muối ngẫu nhiên; không bao giờ lưu mật khẩu gốc.
def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


# So sánh thời gian cố định (compare_digest) để không lộ thông tin qua thời gian.
def check_password(password, stored):
    try:
        _, salt, digest = stored.split("$")
        candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **SCRYPT)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate.hex(), digest)


# Chỉ lưu bản băm SHA-256 của token phiên: lộ cơ sở dữ liệu cũng không đăng nhập được.
def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


# Thông tin người dùng được phép trả ra ngoài (không có mật khẩu).
def public_user(row):
    return {"id": row["id"], "email": row["email"], "name": row["name"], "role": row["role"],
            "status": row["status"], "interests": json.loads(row["interests"]), "created_at": row["created_at"],
            "last_login": row["last_login"]}


# Mọi thao tác dữ liệu của sản phẩm. Mỗi hàm mở một kết nối, làm việc trong một giao dịch rồi đóng.
class Store:
    def __init__(self, location, admin_email=""):
        """location: a postgresql:// URL, or a path to a SQLite file."""
        self.postgres = is_postgres_url(location)
        if self.postgres and psycopg is None:
            raise ValueError("PostgreSQL needs the postgres extra: uv sync --extra postgres")
        self.location = str(location) if self.postgres else Path(location)
        self.admin_email = admin_email.strip().casefold()
        self._idle, self._idle_lock = [], threading.Lock()  # [(connection, released at)]
        self._hidden = None  # (read at, ids)
        schema = SCHEMA.replace("{AUTO_ID}", "BIGSERIAL PRIMARY KEY" if self.postgres
                                else "INTEGER PRIMARY KEY AUTOINCREMENT")
        with closing(self.connect()) as db, db:
            if self.postgres:
                db.conn.execute(schema)
            else:
                db.conn.executescript(schema)

    @property
    def backend(self):
        return "postgresql" if self.postgres else "sqlite"

    # Mở kết nối mới tới PostgreSQL hoặc SQLite.
    def connect(self):
        if self.postgres:
            conn = self._reused()
            if conn is None:
                started = time.perf_counter()
                conn = psycopg.connect(self.location, row_factory=dict_row, connect_timeout=10, autocommit=True)
                logger.info("db connect backend=postgresql ms=%d", (time.perf_counter() - started) * 1000)
            return Db(conn, True, self._release)
        conn = sqlite3.connect(self.location, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        return Db(conn, False)

    # Kết nối rảnh còn dùng được (mới nhất trước); rảnh lâu thì thử một câu SELECT 1 trước khi trả.
    def _reused(self):
        while True:
            with self._idle_lock:
                if not self._idle:
                    return None
                conn, released = self._idle.pop()
            idle = time.monotonic() - released
            if idle > IDLE_AGE_S or conn.closed:
                conn.close()
                continue
            if idle > IDLE_PING_S:
                try:
                    conn.execute("SELECT 1")
                except Exception:
                    conn.close()
                    continue
            return conn

    # Trả kết nối về: giao dịch đọc còn mở thì rollback; lỗi hoặc đầy thì đóng hẳn.
    def _release(self, conn):
        try:
            status = conn.info.transaction_status
            if status in (psycopg.pq.TransactionStatus.INTRANS, psycopg.pq.TransactionStatus.INERROR):
                conn.rollback()
            usable = not conn.closed and conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
        except Exception:
            usable = False
        with self._idle_lock:
            if usable and len(self._idle) < IDLE_MAX:
                self._idle.append((conn, time.monotonic()))
                return
        conn.close()

    # Ghi nhật ký thao tác của admin (ai, làm gì, với đối tượng nào).
    def audit(self, db, actor_id, action, target):
        db.execute("INSERT INTO audit (actor_id, action, target, at) VALUES (?, ?, ?, ?)",
                   (actor_id, action, target, time.time()))

    # --- accounts --------------------------------------------------------------------------

    # Tài khoản đăng ký bằng TRAVELMATE_ADMIN_EMAIL thành admin.
    def signup(self, email, password, name):
        email = email.strip().casefold()
        role = "admin" if self.admin_email and email == self.admin_email else "user"
        user_id = str(uuid.uuid4())
        with closing(self.connect()) as db, db:
            try:
                db.execute(
                    "INSERT INTO users (id, email, name, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (user_id, email, name.strip(), hash_password(password), role, time.time()))
            except INTEGRITY_ERRORS:
                raise StoreError("Email này đã có tài khoản.", 409) from None
            self.audit(db, user_id, "signup", user_id)
        return self.login(email, password)

    # Đúng mật khẩu thì tạo token phiên mới; tài khoản bị khoá thì từ chối. Email không tồn tại vẫn băm mật
    # khẩu một lần, để thời gian phản hồi không cho biết email nào có tài khoản.
    def login(self, email, password):
        email = email.strip().casefold()
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            if row is None or not check_password(password, row["password_hash"]):
                if row is None:
                    hash_password(password)  # same cost either way: no account enumeration by timing
                raise StoreError("Email hoặc mật khẩu không đúng.", 401)
            if row["status"] == "locked":
                raise StoreError("Tài khoản đang bị khoá. Liên hệ quản trị viên.", 403)
            token = secrets.token_urlsafe(32)
            now = time.time()
            db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (token_hash(token), row["id"], now, now + SESSION_TTL_S))
            db.execute("UPDATE users SET last_login = ? WHERE id = ?", (now, row["id"]))
            db.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
            row = db.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
        return token, public_user(row)

    # Người dùng của một token phiên còn hạn, hoặc None.
    def user_for_token(self, token):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT users.* FROM sessions JOIN users ON users.id = sessions.user_id "
                "WHERE token_hash = ? AND expires_at > ? AND users.status = 'active'",
                (token_hash(token), time.time())).fetchone()
        return public_user(row) if row else None

    def logout(self, token):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))

    def get_user(self, user_id):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise StoreError("Không tìm thấy người dùng.", 404)
        return public_user(row)

    def update_profile(self, user_id, name=None, interests=None):
        with closing(self.connect()) as db, db:
            if name is not None:
                db.execute("UPDATE users SET name = ? WHERE id = ?", (name.strip(), user_id))
            if interests is not None:
                db.execute("UPDATE users SET interests = ? WHERE id = ?",
                           (json.dumps(interests, ensure_ascii=False), user_id))
        return self.get_user(user_id)

    def change_password(self, user_id, current, new, keep_token=None):
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None or not check_password(current, row["password_hash"]):
                raise StoreError("Mật khẩu hiện tại không đúng.", 400)
            db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new), user_id))
            # Sign out every other device.
            db.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                       (user_id, token_hash(keep_token or "")))
            self.audit(db, user_id, "change_password", user_id)

    def delete_account(self, user_id, password):
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None or not check_password(password, row["password_hash"]):
                raise StoreError("Mật khẩu không đúng.", 400)
            db.execute("DELETE FROM users WHERE id = ?", (user_id,))
            self.audit(db, None, "delete_account", user_id)

    # Tạo token đặt lại mật khẩu dùng một lần, hết hạn sau 30 phút.
    def create_reset(self, email=None, user_id=None, actor_id=None):
        """Return (user, token) for a password reset, or (None, None) for an unknown email."""
        with closing(self.connect()) as db, db:
            if user_id:
                row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            else:
                row = db.execute("SELECT * FROM users WHERE email = ?", ((email or "").strip().casefold(),)).fetchone()
            if row is None:
                return None, None
            token = secrets.token_urlsafe(32)
            db.execute("INSERT INTO resets VALUES (?, ?, ?, 0)", (token_hash(token), row["id"], time.time() + RESET_TTL_S))
            self.audit(db, actor_id or row["id"], "reset_requested", row["id"])
        return public_user(row), token

    # Đặt mật khẩu mới bằng token; mọi phiên cũ bị đăng xuất.
    def reset_password(self, token, password):
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT * FROM resets WHERE token_hash = ? AND used = 0 AND expires_at > ?",
                             (token_hash(token), time.time())).fetchone()
            if row is None:
                raise StoreError("Link đặt lại mật khẩu không hợp lệ hoặc đã hết hạn.", 400)
            db.execute("UPDATE resets SET used = 1 WHERE token_hash = ?", (row["token_hash"],))
            db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), row["user_id"]))
            db.execute("DELETE FROM sessions WHERE user_id = ?", (row["user_id"],))
            self.audit(db, row["user_id"], "reset_password", row["user_id"])

    # --- places seen by the app ---------------------------------------------------------------

    # Lưu/cập nhật địa điểm đã hiển thị cho người dùng.
    def remember_places(self, places):
        """Upsert place snapshots (a Place model's JSON) so detail pages, favourites and reviews have data."""
        if not places:
            return
        now = time.time()
        with closing(self.connect()) as db, db:
            db.executemany(
                "INSERT INTO places (id, data, first_seen, last_seen) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET data = excluded.data, last_seen = excluded.last_seen",
                [(p["id"], json.dumps(p, ensure_ascii=False), now, now) for p in places])

    # Bộ nhớ đệm tìm địa điểm (dùng bởi CachingProvider).
    def cached_entry(self, key):
        """(JSON dict, fetched_at epoch seconds) stored by cache_places, or None; the caller judges the age."""
        with closing(self.connect()) as db:
            row = db.execute("SELECT data, fetched_at FROM place_cache WHERE key = ?", (key,)).fetchone()
        return None if row is None else (json.loads(row["data"]), row["fetched_at"])

    def cached_places(self, key, max_age_s):
        """A place search result (JSON dict) stored by cache_places, if younger than max_age_s."""
        with closing(self.connect()) as db:
            row = db.execute("SELECT data, fetched_at FROM place_cache WHERE key = ?", (key,)).fetchone()
        if row is None or time.time() - row["fetched_at"] > max_age_s:
            return None
        return json.loads(row["data"])

    def cache_places(self, key, data):
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO place_cache (key, data, fetched_at) VALUES (?, ?, ?) "
                       "ON CONFLICT(key) DO UPDATE SET data = excluded.data, fetched_at = excluded.fetched_at",
                       (key, json.dumps(data, ensure_ascii=False), time.time()))

    # Id các địa điểm admin đã ẩn.
    def hidden_place_ids(self):
        hidden = self._hidden
        if hidden is not None and time.monotonic() - hidden[0] < HIDDEN_TTL_S:
            return set(hidden[1])
        with closing(self.connect()) as db:
            ids = {r["id"] for r in db.execute("SELECT id FROM places WHERE hidden = 1")}
        self._hidden = (time.monotonic(), frozenset(ids))
        return ids

    # Trang địa điểm: thông tin, điểm đánh giá, các đánh giá đã duyệt.
    def place(self, place_id, viewer=None, see_hidden=False):
        with closing(self.connect()) as db:
            # Địa điểm, số đánh giá, điểm trung bình và "đã yêu thích" trong một câu (một vòng mạng).
            row = db.execute(
                "SELECT places.*, (SELECT COUNT(*) FROM reviews WHERE place_id = places.id AND status = 'approved') AS n, "
                "(SELECT AVG(rating) FROM reviews WHERE place_id = places.id AND status = 'approved') AS avg, "
                "(SELECT COUNT(*) FROM favorites WHERE user_id = ? AND place_id = places.id) AS favorite "
                "FROM places WHERE places.id = ?", ((viewer or {}).get("id", ""), place_id)).fetchone()
            if row is None or (row["hidden"] and not see_hidden):
                raise StoreError("Không tìm thấy địa điểm.", 404)
            reviews = db.execute(
                "SELECT reviews.*, users.name AS author FROM reviews JOIN users ON users.id = reviews.user_id "
                "WHERE reviews.place_id = ? AND (reviews.status = 'approved' OR reviews.user_id = ?) "
                "ORDER BY reviews.updated_at DESC LIMIT 50",
                (place_id, (viewer or {}).get("id", ""))).fetchall()
        return {
            "place": json.loads(row["data"]), "hidden": bool(row["hidden"]), "admin_note": row["admin_note"],
            "review_count": row["n"], "average_rating": None if row["avg"] is None else round(float(row["avg"]), 1),
            "reviews": [self.review_view(r, viewer) for r in reviews], "favorite": bool(viewer) and bool(row["favorite"]),
        }

    @staticmethod
    def review_view(row, viewer=None):
        mine = bool(viewer) and row["user_id"] == viewer["id"]
        return {"id": row["id"], "place_id": row["place_id"], "rating": row["rating"], "text": row["text"],
                "status": row["status"], "author": row["author"], "mine": mine,
                "moderation_note": row["moderation_note"] if mine else "", "updated_at": row["updated_at"]}

    # --- favourites --------------------------------------------------------------------------

    def favorites(self, user_id, limit=None):
        """Visible favourites, newest first; at most `limit` when given (the list page), all for checks."""
        with closing(self.connect()) as db:
            rows = db.execute("SELECT places.data FROM favorites JOIN places ON places.id = favorites.place_id "
                              "WHERE favorites.user_id = ? AND places.hidden = 0 ORDER BY favorites.created_at DESC"
                              + (" LIMIT ?" if limit else ""), (user_id, limit) if limit else (user_id,)).fetchall()
        return [json.loads(r["data"]) for r in rows]

    def set_favorite(self, user_id, place_id, on):
        with closing(self.connect()) as db, db:
            if on:
                if db.execute("SELECT 1 FROM places WHERE id = ? AND hidden = 0", (place_id,)).fetchone() is None:
                    raise StoreError("Không tìm thấy địa điểm.", 404)
                db.execute("INSERT INTO favorites VALUES (?, ?, ?) ON CONFLICT DO NOTHING", (user_id, place_id, time.time()))
            else:
                db.execute("DELETE FROM favorites WHERE user_id = ? AND place_id = ?", (user_id, place_id))

    # --- trips -------------------------------------------------------------------------------

    # Lưu một chuyến đi (yêu cầu + kết quả) vào tài khoản.
    def save_trip(self, user_id, request, result, title):
        trip_id = str(uuid.uuid4())
        now = time.time()
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO trips VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (trip_id, user_id, title, json.dumps(request, ensure_ascii=False),
                        json.dumps(result, ensure_ascii=False), now, now))
        return self.trip(user_id, trip_id)

    def trip_list(self, user_id, limit=TRIPS_PAGE, cursor=None):
        """(own then shared trips, newest first, at most `limit`; cursor of the next page or None).

        One query whatever the number of trips. The cursor is the sort key of the last item
        (keyset), so a later page never repeats or skips a trip the way OFFSET can.
        """
        limit = max(1, min(int(limit), TRIPS_PAGE_MAX))
        after, params = "", [user_id, user_id]
        if cursor:
            try:
                group, updated_at, trip_id = cursor.split(":", 2)
                group, updated_at = int(group), float(updated_at)
            except ValueError:
                raise StoreError("Con trỏ trang không hợp lệ.", 422) from None
            after = "WHERE grp > ? OR (grp = ? AND (updated_at < ? OR (updated_at = ? AND id < ?)))"
            params += [group, group, updated_at, updated_at, trip_id]
        columns = ("trips.id, trips.title, trips.request, trips.created_at, trips.updated_at, "
                   "TRIP_DAYS AS days, TRIP_REQUEST_ID AS request_id")
        with closing(self.connect()) as db:
            rows = db.execute(
                f"SELECT * FROM (SELECT {columns}, 0 AS grp, 'owner' AS access, NULL AS owner_name FROM trips "
                "WHERE trips.user_id = ? "
                f"UNION ALL SELECT {columns}, 1 AS grp, trip_shares.role AS access, users.name AS owner_name "
                "FROM trip_shares JOIN trips ON trips.id = trip_shares.trip_id JOIN users ON users.id = trips.user_id "
                f"WHERE trip_shares.user_id = ?) AS listed {after} ORDER BY grp, updated_at DESC, id DESC LIMIT ?",
                (*params, limit + 1)).fetchall()
        page = []
        for r in rows[:limit]:
            request = json.loads(r["request"])
            item = {"id": r["id"], "title": r["title"], "destination": request.get("destination"),
                    "start_date": request.get("start_date"), "end_date": request.get("end_date"),
                    "days": r["days"] or 0, "request_id": r["request_id"], "created_at": r["created_at"],
                    "updated_at": r["updated_at"], "access": r["access"]}
            if r["grp"]:
                item["owner_name"] = r["owner_name"]
            page.append(item)
        last = rows[limit - 1] if len(rows) > limit else None
        return page, (f"{last['grp']}:{last['updated_at']!r}:{last['id']}" if last else None)

    def trip(self, user_id, trip_id):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM trips WHERE id = ? AND user_id = ?", (trip_id, user_id)).fetchone()
        if row is None:
            raise StoreError("Không tìm thấy chuyến đi.", 404)
        return self.trip_view(row)

    @staticmethod
    def trip_view(row):
        request, result = json.loads(row["request"]), json.loads(row["result"])
        return {"id": row["id"], "title": row["title"], "destination": request.get("destination"),
                "start_date": request.get("start_date"), "end_date": request.get("end_date"),
                "days": len(result.get("draft", {}).get("days", [])), "request_id": result.get("request_id"),
                "created_at": row["created_at"], "updated_at": row["updated_at"], "request": request, "result": result}

    # Sửa tên hoặc lịch của chuyến đi; chỉ chủ sở hữu sửa được.
    def update_trip(self, user_id, trip_id, title=None, result=None, request=None):
        with closing(self.connect()) as db, db:
            if db.execute("SELECT 1 FROM trips WHERE id = ? AND user_id = ?", (trip_id, user_id)).fetchone() is None:
                raise StoreError("Không tìm thấy chuyến đi.", 404)
            if title is not None:
                db.execute("UPDATE trips SET title = ? WHERE id = ?", (title, trip_id))
            if result is not None:
                db.execute("UPDATE trips SET result = ? WHERE id = ?", (json.dumps(result, ensure_ascii=False), trip_id))
            if request is not None:
                db.execute("UPDATE trips SET request = ? WHERE id = ?", (json.dumps(request, ensure_ascii=False), trip_id))
            db.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (time.time(), trip_id))
        return self.trip(user_id, trip_id)

    def delete_trip(self, user_id, trip_id):
        with closing(self.connect()) as db, db:
            if db.execute("DELETE FROM trips WHERE id = ? AND user_id = ?", (trip_id, user_id)).rowcount == 0:
                raise StoreError("Không tìm thấy chuyến đi.", 404)

    # --- trip sharing (ReBAC: who is related to a trip, and how) ----------------------------

    # Những gì phân quyền cần biết về một chuyến đi: chủ, ngày kết thúc, ai được chia sẻ với vai trò gì.
    # Ghi nhật ký mỗi lượt xuất PDF (ai, chuyến nào), như các thao tác tài khoản khác.
    def log_export(self, actor_id, trip_id):
        with closing(self.connect()) as db, db:
            self.audit(db, actor_id, "export_pdf", trip_id)

    def trip_access(self, trip_id):
        """{owner_id, end_date, shares: {user_id: role}} for app/trust/policy.py; 404 if no such trip."""
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT trips.user_id, trips.request, trip_shares.user_id AS share_user, trip_shares.role FROM trips "
                "LEFT JOIN trip_shares ON trip_shares.trip_id = trips.id WHERE trips.id = ?", (trip_id,)).fetchall()
        if not rows:
            raise StoreError("Không tìm thấy chuyến đi.", 404)
        return {"owner_id": rows[0]["user_id"], "end_date": json.loads(rows[0]["request"]).get("end_date"),
                "shares": {r["share_user"]: r["role"] for r in rows if r["share_user"] is not None}}

    def trip_shares(self, trip_id):
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT users.id, users.email, users.name, trip_shares.role FROM trip_shares "
                "JOIN users ON users.id = trip_shares.user_id WHERE trip_id = ? ORDER BY trip_shares.created_at",
                (trip_id,)).fetchall()
        return [{"user_id": r["id"], "email": r["email"], "name": r["name"], "role": r["role"]} for r in rows]

    # Mời một người (theo email đã đăng ký) xem hoặc cùng sửa chuyến đi; mời lại thì đổi vai trò.
    def share_trip(self, actor_id, trip_id, email, role):
        with closing(self.connect()) as db, db:
            trip = db.execute("SELECT user_id FROM trips WHERE id = ?", (trip_id,)).fetchone()
            if trip is None:
                raise StoreError("Không tìm thấy chuyến đi.", 404)
            user = db.execute("SELECT id FROM users WHERE email = ?", (email.strip().casefold(),)).fetchone()
            if user is None:
                raise StoreError("Chưa có tài khoản nào dùng email này.", 404)
            if user["id"] == trip["user_id"]:
                raise StoreError("Đây là chủ chuyến đi.", 400)
            db.execute("DELETE FROM trip_shares WHERE trip_id = ? AND user_id = ?", (trip_id, user["id"]))
            db.execute("INSERT INTO trip_shares (trip_id, user_id, role, created_at) VALUES (?, ?, ?, ?)",
                       (trip_id, user["id"], role, time.time()))
            self.audit(db, actor_id, f"share_trip:{role}", f"{trip_id}:{user['id']}")
        return self.trip_shares(trip_id)

    def unshare_trip(self, actor_id, trip_id, user_id):
        with closing(self.connect()) as db, db:
            if db.execute("DELETE FROM trip_shares WHERE trip_id = ? AND user_id = ?", (trip_id, user_id)).rowcount == 0:
                raise StoreError("Người này không được chia sẻ chuyến đi.", 404)
            self.audit(db, actor_id, "unshare_trip", f"{trip_id}:{user_id}")

    # --- chats --------------------------------------------------------------------------------

    # Lưu (hoặc cập nhật) một cuộc chat của người dùng.
    def save_chat(self, user_id, chat_id, title, state):
        now = time.time()
        with closing(self.connect()) as db, db:
            owner = db.execute("SELECT user_id FROM chats WHERE id = ?", (chat_id,)).fetchone()
            if owner is not None and owner["user_id"] != user_id:
                raise StoreError("Không tìm thấy cuộc trò chuyện.", 404)
            db.execute(
                "INSERT INTO chats VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET state = excluded.state, "
                "updated_at = excluded.updated_at", (chat_id, user_id, title, json.dumps(state, ensure_ascii=False), now, now))

    def chats(self, user_id):
        with closing(self.connect()) as db:
            rows = db.execute("SELECT id, title, created_at, updated_at FROM chats WHERE user_id = ? "
                              "ORDER BY updated_at DESC LIMIT 50", (user_id,)).fetchall()
        return [dict(r) for r in rows]

    def chat(self, user_id, chat_id):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM chats WHERE id = ? AND user_id = ?", (chat_id, user_id)).fetchone()
        if row is None:
            raise StoreError("Không tìm thấy cuộc trò chuyện.", 404)
        return {"id": row["id"], "title": row["title"], "state": json.loads(row["state"]),
                "updated_at": row["updated_at"]}

    def delete_chat(self, user_id, chat_id):
        with closing(self.connect()) as db, db:
            if db.execute("DELETE FROM chats WHERE id = ? AND user_id = ?", (chat_id, user_id)).rowcount == 0:
                raise StoreError("Không tìm thấy cuộc trò chuyện.", 404)

    # --- reviews and reports -----------------------------------------------------------------

    # Mỗi người một đánh giá cho một địa điểm; viết lại thì cập nhật.
    def upsert_review(self, user_id, place_id, rating, text):
        now = time.time()
        with closing(self.connect()) as db, db:
            if db.execute("SELECT 1 FROM places WHERE id = ? AND hidden = 0", (place_id,)).fetchone() is None:
                raise StoreError("Không tìm thấy địa điểm.", 404)
            db.execute(
                "INSERT INTO reviews (id, place_id, user_id, rating, text, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(place_id, user_id) DO UPDATE SET rating = excluded.rating, "
                "text = excluded.text, status = 'pending', moderation_note = '', updated_at = excluded.updated_at",
                (str(uuid.uuid4()), place_id, user_id, rating, text.strip(), now, now))
            row = db.execute("SELECT reviews.*, users.name AS author FROM reviews JOIN users ON users.id = reviews.user_id "
                             "WHERE reviews.place_id = ? AND reviews.user_id = ?", (place_id, user_id)).fetchone()
        return self.review_view(row, {"id": user_id})

    def delete_review(self, user_id, place_id):
        with closing(self.connect()) as db, db:
            if db.execute("DELETE FROM reviews WHERE place_id = ? AND user_id = ?", (place_id, user_id)).rowcount == 0:
                raise StoreError("Bạn chưa đánh giá địa điểm này.", 404)

    def my_reviews(self, user_id):
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT reviews.*, users.name AS author, places.data AS place FROM reviews "
                "JOIN users ON users.id = reviews.user_id JOIN places ON places.id = reviews.place_id "
                "WHERE reviews.user_id = ? ORDER BY reviews.updated_at DESC LIMIT ?", (user_id, LIST_MAX)).fetchall()
        return [{**self.review_view(r, {"id": user_id}), "place_name": json.loads(r["place"])["name"]} for r in rows]

    # Báo cáo một đánh giá (mỗi người một lần, không tự báo cáo đánh giá của mình); admin xem trong hàng chờ
    # kiểm duyệt.
    def report_review(self, user_id, review_id, reason):
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT user_id FROM reviews WHERE id = ? AND status = 'approved'", (review_id,)).fetchone()
            if row is None:
                raise StoreError("Không tìm thấy đánh giá.", 404)
            if row["user_id"] == user_id:
                raise StoreError("Bạn không thể báo cáo đánh giá của chính mình.", 400)
            try:
                db.execute("INSERT INTO reports VALUES (?, ?, ?, ?, 0, ?)",
                           (str(uuid.uuid4()), review_id, user_id, reason.strip(), time.time()))
            except INTEGRITY_ERRORS:
                raise StoreError("Bạn đã báo cáo đánh giá này.", 409) from None

    # --- daily usage (AI quotas) ----------------------------------------------------------------

    # Hạn mức AI: số lượt đã dùng hôm nay theo loại.
    def usage_today(self, user_id):
        """{kind: count} for today (Vietnam time)."""
        with closing(self.connect()) as db:
            rows = db.execute("SELECT kind, uses FROM daily_usage WHERE user_id = ? AND day = ?",
                              (user_id, today_vn())).fetchall()
        return {r["kind"]: r["uses"] for r in rows}

    def add_usage(self, user_id, kind):
        """Count one use of kind today; returns today's new count."""
        day = today_vn()
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO daily_usage (user_id, day, kind, uses) VALUES (?, ?, ?, 1) "
                       "ON CONFLICT (user_id, day, kind) DO UPDATE SET uses = daily_usage.uses + 1", (user_id, day, kind))
            return db.execute("SELECT uses FROM daily_usage WHERE user_id = ? AND day = ? AND kind = ?",
                              (user_id, day, kind)).fetchone()["uses"]

    # --- contact messages ----------------------------------------------------------------------

    # Tin nhắn từ trang Liên hệ, admin đọc ở mục Quản trị.
    def add_message(self, name, email, topic, text, user_id=None):
        message_id = str(uuid.uuid4())
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO messages (id, user_id, name, email, topic, text, created_at) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (message_id, user_id, name.strip(), email.strip(), topic, text.strip(), time.time()))
        return message_id

    def messages(self, status=None):
        with closing(self.connect()) as db:
            if status:
                rows = db.execute("SELECT * FROM messages WHERE status = ? ORDER BY created_at DESC LIMIT 200",
                                  (status,)).fetchall()
            else:
                rows = db.execute("SELECT * FROM messages ORDER BY created_at DESC LIMIT 200").fetchall()
        return [{k: r[k] for k in ("id", "user_id", "name", "email", "topic", "text", "status", "created_at")}
                for r in rows]

    def update_message(self, actor_id, message_id, status):
        with closing(self.connect()) as db, db:
            if db.execute("SELECT 1 FROM messages WHERE id = ?", (message_id,)).fetchone() is None:
                raise StoreError("Không tìm thấy tin nhắn.", 404)
            db.execute("UPDATE messages SET status = ? WHERE id = ?", (status, message_id))
            self.audit(db, actor_id, f"message:{status}", message_id)

    def delete_message(self, actor_id, message_id):
        with closing(self.connect()) as db, db:
            if db.execute("SELECT 1 FROM messages WHERE id = ?", (message_id,)).fetchone() is None:
                raise StoreError("Không tìm thấy tin nhắn.", 404)
            db.execute("DELETE FROM messages WHERE id = ?", (message_id,))
            self.audit(db, actor_id, "message:delete", message_id)

    # --- admin -------------------------------------------------------------------------------

    # Số liệu cho trang tổng quan của admin.
    def stats(self):
        with closing(self.connect()) as db:
            one = lambda sql: db.execute(sql.replace("COUNT(*)", "COUNT(*) AS n", 1)).fetchone()["n"]  # noqa: E731
            recent = db.execute("SELECT audit.*, users.email AS actor FROM audit LEFT JOIN users ON users.id = actor_id "
                                "ORDER BY audit.id DESC LIMIT 15").fetchall()
            return {
                "users": one("SELECT COUNT(*) FROM users"),
                "admins": one("SELECT COUNT(*) FROM users WHERE role = 'admin'"),
                "locked_users": one("SELECT COUNT(*) FROM users WHERE status = 'locked'"),
                "trips": one("SELECT COUNT(*) FROM trips"),
                "places": one("SELECT COUNT(*) FROM places"),
                "hidden_places": one("SELECT COUNT(*) FROM places WHERE hidden = 1"),
                "reviews": one("SELECT COUNT(*) FROM reviews"),
                "pending_reviews": one("SELECT COUNT(*) FROM reviews WHERE status = 'pending'"),
                "open_reports": one("SELECT COUNT(*) FROM reports WHERE resolved = 0"),
                "new_messages": one("SELECT COUNT(*) FROM messages WHERE status = 'new'"),
                "recent": [{"action": r["action"], "target": r["target"], "actor": r["actor"], "at": r["at"]}
                           for r in recent],
            }

    def users(self, query=""):
        like = f"%{query.strip().casefold()}%"
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT users.*, (SELECT COUNT(*) FROM trips WHERE trips.user_id = users.id) AS trip_count, "
                "(SELECT COUNT(*) FROM reviews WHERE reviews.user_id = users.id) AS review_count FROM users "
                "WHERE lower(email) LIKE ? OR lower(name) LIKE ? ORDER BY created_at DESC LIMIT 200",
                (like, like)).fetchall()
        return [{**public_user(r), "trip_count": r["trip_count"], "review_count": r["review_count"]} for r in rows]

    # Admin đổi vai trò hoặc khoá tài khoản (có ghi nhật ký).
    def admin_update_user(self, actor_id, user_id, role=None, status=None):
        if user_id == actor_id and (role == "user" or status == "locked"):
            raise StoreError("Bạn không thể tự hạ quyền hoặc tự khoá tài khoản của mình.", 400)
        with closing(self.connect()) as db, db:
            if db.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
                raise StoreError("Không tìm thấy người dùng.", 404)
            if role is not None:
                db.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
                self.audit(db, actor_id, f"set_role:{role}", user_id)
            if status is not None:
                db.execute("UPDATE users SET status = ? WHERE id = ?", (status, user_id))
                if status == "locked":
                    db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
                self.audit(db, actor_id, f"set_status:{status}", user_id)
        return self.get_user(user_id)

    def admin_places(self, query="", hidden=None):
        like = f"%{query.strip().casefold()}%"
        sql = ("SELECT places.*, (SELECT COUNT(*) FROM reviews WHERE reviews.place_id = places.id) AS review_count, "
               "(SELECT COUNT(*) FROM favorites WHERE favorites.place_id = places.id) AS favorite_count "
               "FROM places WHERE lower(data) LIKE ?")
        args = [like]
        if hidden is not None:
            sql += " AND hidden = ?"
            args.append(int(hidden))
        with closing(self.connect()) as db:
            rows = db.execute(sql + " ORDER BY last_seen DESC LIMIT 200", args).fetchall()
        return [{"place": json.loads(r["data"]), "hidden": bool(r["hidden"]), "admin_note": r["admin_note"],
                 "review_count": r["review_count"], "favorite_count": r["favorite_count"],
                 "last_seen": r["last_seen"]} for r in rows]

    # Admin ẩn/hiện địa điểm, ghi chú (có ghi nhật ký).
    def admin_update_place(self, actor_id, place_id, hidden=None, admin_note=None):
        with closing(self.connect()) as db, db:
            if db.execute("SELECT 1 FROM places WHERE id = ?", (place_id,)).fetchone() is None:
                raise StoreError("Không tìm thấy địa điểm.", 404)
            if hidden is not None:
                db.execute("UPDATE places SET hidden = ? WHERE id = ?", (int(hidden), place_id))
                self.audit(db, actor_id, "hide_place" if hidden else "show_place", place_id)
                self._hidden = None  # searches on this server see the change at once
            if admin_note is not None:
                db.execute("UPDATE places SET admin_note = ? WHERE id = ?", (admin_note.strip(), place_id))
                self.audit(db, actor_id, "note_place", place_id)
        self._hidden = None  # again after the commit: a search in between may have read the old list
        return self.place(place_id, {"role": "admin", "id": actor_id}, see_hidden=True)

    # Các đánh giá bị báo cáo đang chờ admin xem.
    def moderation_queue(self):
        with closing(self.connect()) as db:
            pending = db.execute(
                "SELECT reviews.*, users.name AS author, users.email AS author_email, places.data AS place "
                "FROM reviews JOIN users ON users.id = reviews.user_id JOIN places ON places.id = reviews.place_id "
                "WHERE reviews.status = 'pending' ORDER BY reviews.updated_at").fetchall()
            reported = db.execute(
                "SELECT reviews.*, users.name AS author, users.email AS author_email, places.data AS place, "
                "COUNT(reports.id) AS report_count, GROUP_CONCAT(reports.reason, ' | ') AS reasons "
                "FROM reports JOIN reviews ON reviews.id = reports.review_id JOIN users ON users.id = reviews.user_id "
                "JOIN places ON places.id = reviews.place_id WHERE reports.resolved = 0 "
                "GROUP BY reviews.id, users.name, users.email, places.data ORDER BY MIN(reports.created_at)").fetchall()

        def view(row, extra=None):
            return {**self.review_view(row), "author_email": row["author_email"],
                    "place_name": json.loads(row["place"])["name"], **(extra or {})}

        return {"pending": [view(r) for r in pending],
                "reported": [view(r, {"report_count": r["report_count"], "reasons": r["reasons"]}) for r in reported]}

    # Admin giữ hoặc ẩn một đánh giá bị báo cáo.
    def moderate(self, actor_id, review_id, action, note=""):
        status = {"approve": "approved", "reject": "rejected", "hide": "hidden"}[action]
        with closing(self.connect()) as db, db:
            if db.execute("SELECT 1 FROM reviews WHERE id = ?", (review_id,)).fetchone() is None:
                raise StoreError("Không tìm thấy đánh giá.", 404)
            db.execute("UPDATE reviews SET status = ?, moderation_note = ? WHERE id = ?", (status, note.strip(), review_id))
            db.execute("UPDATE reports SET resolved = 1 WHERE review_id = ?", (review_id,))
            self.audit(db, actor_id, f"moderate:{action}", review_id)
