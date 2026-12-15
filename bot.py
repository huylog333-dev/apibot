# -*- coding: utf-8 -*-
"""
KEY SHOP BOT - Telegram bot bán key / nạp tiền / gifcode / feedback / góp ý (hòm thư admin) / CSKH / share tool
Chạy:  pip install -r requirements.txt  ->  python bot.py
Cấu hình trong file config.env (+ tab "Bot Tele" ở panel sunviw: giá, link game, CSKH, box, admin... — panel được ưu tiên)

KEY được SINH BỞI TOOL SUNVIW (cùng hệ key với panel) qua API ẩn + ký HMAC — xem sunclient.py.
  · Game nào có BẤT KỲ bàn nào OFF server  ->  tự biến mất khỏi "Mua Key" cho tới khi bàn đó ONLINE lại.
  · Admin phụ = key admin phụ (admin chính tạo ở panel) + Chat ID của họ; admin chính cấp thêm quyền ngay trên panel.
"""
import asyncio
import hashlib
import html
import io
import json
import logging
import os
import random
import re
import secrets
import shutil
import sqlite3
import string
import time
import unicodedata
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv
from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup as K
from telegram import InputMediaPhoto, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, ChatMigrated, Forbidden, NetworkError, RetryAfter, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    Defaults,
    MessageHandler,
    filters,
)

BASE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE, "config.env"))

from sunclient import DEFINITIVE, ApiDown, SunClient  # noqa: E402

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("keyshop")

# ============================== CẤU HÌNH ==============================


def _ints(s):
    return [int(x) for x in re.findall(r"-?\d+", s or "")]


def _chat_val(s):
    """'@kenh' | '-1001234567890' | '' -> str | int | None."""
    s = str(s if s is not None else "").strip()
    return s if re.fullmatch(r"@[A-Za-z0-9_]{5,32}", s) else (int(s) if re.fullmatch(r"-?\d+", s) else None)


TOKEN = os.getenv("BOT_TOKEN", "").strip()

# Kết nối tool sunviw: key bán ra do sunviw sinh. SUNVIW_BOT_SECRET phải GIỐNG HỆT biến SUNVIW_BOT_SECRET ở server sunviw.
SUNVIW_URL = os.getenv("SUNVIW_URL", "").strip()
SUNVIW_BOT_SECRET = os.getenv("SUNVIW_BOT_SECRET", "").strip()
api = SunClient(SUNVIW_URL, SUNVIW_BOT_SECRET, allow_http=os.getenv("SUNVIW_ALLOW_HTTP", "0").strip() == "1")

# Giá trị mặc định (config.env). Panel sunviw (tab "Bot Tele") GHI ĐÈ khi có -> xem apply_cfg().
ENV_CFG = {
    "bot_name": os.getenv("BOT_NAME", "KEY SHOP").strip(),
    "admin_ids": _ints(os.getenv("ADMIN_CHAT_IDS")),  # ID đầu tiên = admin chính; các ID sau = admin phụ cũ (quyền mặc định)
    "cskh_username": os.getenv("CSKH_USERNAME", "").strip().lstrip("@"),
    "cskh_id": os.getenv("CSKH_ID", "").strip(),
    "bank_name": os.getenv("BANK_NAME", "MB Bank"),
    "bank_code": os.getenv("BANK_CODE", "MB"),
    "bank_account": os.getenv("BANK_ACCOUNT", "666666660108"),
    "bank_owner": os.getenv("BANK_OWNER", "VU DUY MANH"),
    "min_deposit": int(os.getenv("MIN_DEPOSIT", "10000")),
    "max_deposit": int(os.getenv("MAX_DEPOSIT", "50000000")),
    "use_dynamic_qr": os.getenv("USE_DYNAMIC_QR", "0").strip() == "1",
    "feedback_chat": os.getenv("FEEDBACK_CHAT_ID", "").strip(),
    "feedback_thread": os.getenv("FEEDBACK_THREAD_ID", "").strip(),
    "feedback_mask": os.getenv("FEEDBACK_MASK_NAME", "0").strip() == "1",
    "notify_chat": os.getenv("NOTIFY_CHAT_ID", "").strip(),
    "notify_thread": os.getenv("NOTIFY_THREAD_ID", "").strip(),
}
QR_FILE = os.path.join(BASE, os.getenv("QR_FILE", "qr.jpg"))
# (tuỳ chọn) mẫu link QR động riêng, được thử TRƯỚC các nguồn có sẵn. Dùng {acc} {bank} {amount} {des} {holder}, vd:
# QR_URL_TEMPLATE=https://vietqr.app/img?acc={acc}&bank={bank}&amount={amount}&des={des}&holder={holder}
QR_URL_TEMPLATE = os.getenv("QR_URL_TEMPLATE", "").strip()

# ---- TỰ ĐỘNG DUYỆT NẠP QUA API NGÂN HÀNG (để trống BANK_API_URL / BANK_API_TOKEN = quay về duyệt tay) ----
# BANK_API_URL: link lấy lịch sử giao dịch của nhà cung cấp API bank, dùng {token} và {acc} (số tài khoản) làm chỗ điền, vd:
#   BANK_API_URL=https://<nha-cung-cap>/.../{acc}/{token}
# Nhà cung cấp dùng header thay vì nằm trong link -> BANK_API_HEADER=Authorization: Bearer {token}
# Nhà cung cấp dùng POST -> BANK_API_METHOD=POST và BANK_API_BODY={"token":"{token}","account":"{acc}"}
BANK_API_TOKEN = os.getenv("BANK_API_TOKEN", "").strip()
BANK_API_URL = os.getenv("BANK_API_URL", "").strip()
BANK_API_METHOD = os.getenv("BANK_API_METHOD", "GET").strip().upper()
BANK_API_HEADER = os.getenv("BANK_API_HEADER", "").strip()
BANK_API_BODY = os.getenv("BANK_API_BODY", "").strip()
BANK_POLL_SEC = max(5, int(os.getenv("BANK_POLL_SEC", "15") or 15))  # bao nhiêu giây dò 1 lần
BANK_MAX_AGE = max(1, int(os.getenv("BANK_MAX_AGE_H", "72") or 72)) * 3600  # bỏ qua giao dịch cũ hơn N giờ
FB_MAX = 600  # độ dài tối đa nội dung feedback
FB_PHOTOS_MAX = 10  # số ảnh tối đa mỗi feedback (Telegram cho tối đa 10 ảnh / album)
FB_ALBUM_WAIT = 1.5  # giây đợi các ảnh của cùng 1 lần gửi (album) về đủ rồi mới xử lý
SG_MAX = 1000  # độ dài tối đa 1 góp ý (gửi riêng cho admin, vào hòm thư)
SG_COOLDOWN = 30  # giây tối thiểu giữa 2 lần gửi góp ý của cùng 1 khách
SG_PER_DAY = 10  # số góp ý tối đa / khách / 24 giờ
MAIL_PER_PAGE = 5  # số góp ý mỗi trang trong hòm thư admin
TOOL_NAME_MAX = 40  # độ dài tối đa tên 1 tool trong Share Tool
TOOLS_PER_PAGE = 8  # số tool mỗi trang (khách xem)
TOOLS_ADM_PER_PAGE = 6  # số tool mỗi trang (admin quản lý)
TOOL_DL_PER_PAGE = 8  # số khách mỗi trang trong danh sách "ai đã tải"
# Share Tool kiểu HTML: bot đọc file .html, chạy chính JavaScript trong file đó (Node + jsdom, xem tool_runner.js).
# CHỈ CẦN 1 FILE bot.py: mã chạy tool (tool_runner.js) nằm ngay trong file này, bot tự ghi ra thư mục .tool_runner/
# và tự chạy "npm install jsdom" ở lần khởi động đầu. Server chỉ cần có Node.js + npm (khuyên Node >= 22.13) và có mạng lúc cài.
# Tuỳ chọn env: TOOL_NODE / TOOL_NPM (đường dẫn node / npm), TOOL_RUNNER (dùng file runner riêng, bot không ghi đè),
# TOOL_ALLOW_NET=1 (cho tool gọi API công khai; mặc định chặn mạng), TOOL_CDN_ALLOW (host CDN được nạp <script src>).
TOOL_HTML_MAX = 3 * 1024 * 1024  # dung lượng file HTML tối đa
TOOL_FIELD_MAX = 3500  # số ký tự tối đa khách nhập vào 1 ô
TOOL_OPT_MAX = 40  # số lựa chọn tối đa hiện thành nút cho 1 ô chọn
TOOL_COOLDOWN = 1  # giây tối thiểu giữa 2 lần chạy tool của cùng 1 khách
TOOL_HIST_MAX = 60  # số lượt tối đa giữ trong 1 phiên dùng tool (mỗi ván = 1 lượt dự đoán + 1 lượt đúng/sai; quá thì bỏ ván CŨ NHẤT); số ván tối thiểu của từng tool do bot TỰ ĐỌC từ logic file HTML (detectNeed), không cố định
TOOL_NEED_MAX = 30  # số ván tối thiểu lớn nhất bot còn tin là "điều kiện tích ván" khi đọc logic (lớn hơn = coi là hằng số khác, vd độ dài MD5)
TOOL_TIMEOUT = 30  # quá số giây này tool bị dừng
TOOL_PARALLEL = 2  # số tool chạy cùng lúc tối đa (tránh quá tải server)
TOOL_NODE = os.getenv("TOOL_NODE", "").strip() or "node"
TOOL_DIR = os.path.join(BASE, ".tool_runner")  # bot tự tạo: tool_runner.js + package.json + node_modules (jsdom)
TOOL_RUNNER_CUSTOM = os.getenv("TOOL_RUNNER", "").strip()
TOOL_RUNNER = TOOL_RUNNER_CUSTOM or os.path.join(TOOL_DIR, "tool_runner.js")
SG_REPLY_MAX = 1000  # độ dài tối đa 1 tin admin trả lời góp ý (gửi riêng cho đúng khách đã góp ý)
_exp_h = os.getenv("EXPIRY_REMIND_HOURS", "24").strip()
EXPIRY_REMIND = (int(_exp_h) if re.fullmatch(r"\d+", _exp_h) else 24) * 3600  # nhắc khách khi key còn dưới N giờ (0 = tắt nhắc)
EXPIRY_TICK = 300  # giây giữa 2 lượt quét nhắc hết hạn
EXPIRY_BATCH = 80  # số khách tối đa hỏi sunviw mỗi lượt quét
CM_PER_PAGE = 6  # số khách mỗi trang trong Quản lý khách
CM_ADJ_MAX = 1_000_000_000  # tối đa 1 lần cộng / trừ tiền
DB_PATH = os.getenv("DB_PATH", os.path.join(BASE, "shop.db"))

# Các biến dưới đây do apply_cfg() điền (config.env + panel):
BOT_NAME = ""
ADMIN_IDS, MAIN_ADMIN = [], None
CSKH_USERNAME = CSKH_ID = ""
BANK_NAME = BANK_CODE = BANK_ACCOUNT = BANK_OWNER = ""
MIN_DEPOSIT, MAX_DEPOSIT, USE_DYNAMIC_QR = 10000, 50000000, False
FEEDBACK_CHAT = FEEDBACK_THREAD_ID = None
FEEDBACK_MASK_NAME = False
# Game hiện ở bước "Gửi feedback". Key giờ dùng chung cho mọi game (trừ Auto cược) nên danh mục key chỉ còn 2 mục,
# còn feedback vẫn phải chọn ĐÚNG game (BetVip, LC79...). Sửa bằng biến FEEDBACK_GAMES trong config.env:
#   FEEDBACK_GAMES=BetVip|https://link-betvip,LC79|https://link-lc79,Sun.Win,Hit Club     (phần |link là tuỳ chọn)
FB_GAMES_DEFAULT = "BetVip,LC79,Sun.Win,Hit Club,789Club"
FB_GAMES_RAW = os.getenv("FEEDBACK_GAMES", FB_GAMES_DEFAULT)
FB_GAMES = {}  # code -> {"name", "link"}; apply_cfg() điền
NOTIFY_CHAT = NOTIFY_THREAD_ID = None


def apply_cfg(remote=None):
    """Gộp config.env (mặc định) + cấu hình panel sunviw (ưu tiên nếu có, ô trống = dùng config.env) -> biến toàn cục."""
    global BOT_NAME, ADMIN_IDS, MAIN_ADMIN, CSKH_USERNAME, CSKH_ID, BANK_NAME, BANK_CODE, BANK_ACCOUNT, BANK_OWNER
    global MIN_DEPOSIT, MAX_DEPOSIT, USE_DYNAMIC_QR, FEEDBACK_CHAT, FEEDBACK_THREAD_ID, FEEDBACK_MASK_NAME
    global NOTIFY_CHAT, NOTIFY_THREAD_ID, FB_GAMES
    r = remote if isinstance(remote, dict) else {}

    def pick(k):
        v = r.get(k)
        return ENV_CFG[k] if v is None or v == "" or v == [] else v

    def num(k, lo, default):
        try:
            n = int(pick(k))
            return n if n >= lo else default
        except (TypeError, ValueError):
            return default

    BOT_NAME = str(pick("bot_name"))[:40] or "KEY SHOP"
    ids = []
    for x in pick("admin_ids"):
        try:
            if int(x) not in ids:
                ids.append(int(x))
        except (TypeError, ValueError):
            pass
    ADMIN_IDS = ids
    MAIN_ADMIN = ids[0] if ids else None
    CSKH_USERNAME = str(pick("cskh_username")).strip().lstrip("@")
    CSKH_ID = str(pick("cskh_id")).strip() or (str(MAIN_ADMIN) if MAIN_ADMIN else "")
    BANK_NAME, BANK_CODE = str(pick("bank_name")), str(pick("bank_code"))
    BANK_ACCOUNT, BANK_OWNER = str(pick("bank_account")), str(pick("bank_owner"))
    MIN_DEPOSIT = num("min_deposit", 1000, 10000)
    MAX_DEPOSIT = max(num("max_deposit", 1000, 50000000), MIN_DEPOSIT)
    USE_DYNAMIC_QR = True  # QR luôn là QR ĐỘNG (tự điền sẵn số tiền + nội dung CK); QR tĩnh chỉ là phương án cuối khi mọi nguồn QR đều lỗi
    FEEDBACK_CHAT = _chat_val(pick("feedback_chat"))
    FEEDBACK_THREAD_ID = (_ints(str(pick("feedback_thread"))) or [None])[0]  # chỉ cần nếu box bật Topics
    FEEDBACK_MASK_NAME = bool(pick("feedback_mask"))  # True = ẩn tên khách: D***
    nc = _chat_val(pick("notify_chat"))
    if nc is not None:  # box thông báo nạp / mua riêng; không điền = dùng chung box feedback
        NOTIFY_CHAT, NOTIFY_THREAD_ID = nc, (_ints(str(pick("notify_thread"))) or [None])[0]
    else:
        NOTIFY_CHAT, NOTIFY_THREAD_ID = FEEDBACK_CHAT, FEEDBACK_THREAD_ID
    raw = r.get("feedback_games")
    FB_GAMES = parse_fb_games(raw if isinstance(raw, str) and raw.strip() else FB_GAMES_RAW)
    if "build_prompts" in globals():
        build_prompts()


def parse_fb_games(raw):
    """'BetVip|https://x,LC79' -> {'betvip': {'name': 'BetVip', 'link': 'https://x'}, 'lc79': {...}}."""
    out = {}
    for part in re.split(r"[,;\n]+", raw or ""):
        name, _, link = part.strip().partition("|")
        name, link = name.strip()[:30], link.strip()
        code = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:20]
        if name and code and code not in out:
            out[code] = {"name": name, "link": link if re.fullmatch(r"https?://\S{4,300}", link) else ""}
    return out


apply_cfg()

VN = timezone(timedelta(hours=7))
LINE = "━━━━━━━━━━━━━━━━━━"
QUICK_AMOUNTS = [10000, 20000, 50000, 100000, 200000, 500000]

# ============================== DATABASE ==============================

db = sqlite3.connect(DB_PATH, isolation_level=None, check_same_thread=False)
db.row_factory = sqlite3.Row
db.execute("PRAGMA journal_mode=WAL")


@contextmanager
def tx():
    """Giao dịch an toàn (chống mua trùng key / cộng tiền 2 lần)."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


db.executescript(
    """
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY, name TEXT, username TEXT,
    balance INTEGER NOT NULL DEFAULT 0, total_deposit INTEGER NOT NULL DEFAULT 0,
    created INTEGER);
CREATE TABLE IF NOT EXISTS games(
    code TEXT PRIMARY KEY, name TEXT NOT NULL, online INTEGER NOT NULL DEFAULT 1,
    sort INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS packages(
    id INTEGER PRIMARY KEY AUTOINCREMENT, game TEXT NOT NULL, code TEXT NOT NULL,
    price INTEGER NOT NULL, UNIQUE(game, code));
CREATE TABLE IF NOT EXISTS keys(
    id INTEGER PRIMARY KEY AUTOINCREMENT, game TEXT NOT NULL, pkg_code TEXT NOT NULL,
    key_text TEXT NOT NULL UNIQUE, sold_to INTEGER, sold_at INTEGER);
CREATE TABLE IF NOT EXISTS orders(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, amount INTEGER NOT NULL,
    status TEXT NOT NULL, code TEXT, msg_id INTEGER, created INTEGER, submitted INTEGER,
    handled_by INTEGER, handled_at INTEGER);
CREATE TABLE IF NOT EXISTS giftcodes(
    code TEXT PRIMARY KEY, kind TEXT NOT NULL, amount INTEGER NOT NULL DEFAULT 0,
    game TEXT, pkg_code TEXT, max_uses INTEGER NOT NULL DEFAULT 1,
    used_count INTEGER NOT NULL DEFAULT 0, created_by INTEGER, created INTEGER);
CREATE TABLE IF NOT EXISTS giftcode_uses(
    code TEXT NOT NULL, user_id INTEGER NOT NULL, at INTEGER, PRIMARY KEY(code, user_id));
CREATE TABLE IF NOT EXISTS gift_posts(
    id INTEGER PRIMARY KEY AUTOINCREMENT, grp TEXT NOT NULL, part INTEGER NOT NULL DEFAULT 1,
    chat_id INTEGER NOT NULL, msg_id INTEGER NOT NULL, codes TEXT NOT NULL,
    uses INTEGER NOT NULL DEFAULT 1, reward TEXT, h TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS gift_post_codes(
    code TEXT NOT NULL, post_id INTEGER NOT NULL, PRIMARY KEY(code, post_id));
CREATE INDEX IF NOT EXISTS idx_gift_posts_grp ON gift_posts(grp);
CREATE TABLE IF NOT EXISTS logs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, kind TEXT NOT NULL,
    detail TEXT, extra TEXT, amount INTEGER NOT NULL DEFAULT 0, at INTEGER);
CREATE TABLE IF NOT EXISTS feedback(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, text TEXT, at INTEGER);
CREATE TABLE IF NOT EXISTS suggestions(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, text TEXT NOT NULL,
    at INTEGER, read_by INTEGER, read_at INTEGER);
CREATE TABLE IF NOT EXISTS key_reminders(
    key_text TEXT PRIMARY KEY, user_id INTEGER NOT NULL, exp INTEGER, at INTEGER);
CREATE TABLE IF NOT EXISTS promos(
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, value INTEGER NOT NULL,
    game TEXT, pkg_code TEXT, min_amount INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1, ends INTEGER, created INTEGER);
CREATE INDEX IF NOT EXISTS idx_logs_user ON logs(user_id, id);
CREATE INDEX IF NOT EXISTS idx_logs_at ON logs(at);
CREATE TABLE IF NOT EXISTS broadcasts(
    id INTEGER PRIMARY KEY AUTOINCREMENT, panel_id TEXT, text TEXT, by_name TEXT, at INTEGER NOT NULL,
    sent INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'sending',
    deleted INTEGER NOT NULL DEFAULT 0, del_failed INTEGER NOT NULL DEFAULT 0, del_by INTEGER, del_at INTEGER);
CREATE TABLE IF NOT EXISTS bc_msgs(
    bc_id INTEGER NOT NULL, chat_id INTEGER NOT NULL, msg_id INTEGER NOT NULL, PRIMARY KEY(bc_id, chat_id, msg_id));
CREATE TABLE IF NOT EXISTS purchases(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ref TEXT NOT NULL UNIQUE, user_id INTEGER NOT NULL,
    game TEXT NOT NULL, pkg_code TEXT NOT NULL, days INTEGER NOT NULL,
    base INTEGER NOT NULL DEFAULT 0, paid INTEGER NOT NULL DEFAULT 0, gift TEXT, src TEXT NOT NULL DEFAULT 'buy',
    status TEXT NOT NULL, key_text TEXT, link TEXT, from_use INTEGER, fail TEXT,
    chat_id INTEGER, msg_id INTEGER, created INTEGER, done INTEGER, tries INTEGER NOT NULL DEFAULT 0, last_try INTEGER,
    alerted INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_pur_status ON purchases(status);
CREATE TABLE IF NOT EXISTS order_msgs(
    order_id INTEGER NOT NULL, chat_id INTEGER NOT NULL, msg_id INTEGER NOT NULL,
    PRIMARY KEY(order_id, chat_id, msg_id));
CREATE TABLE IF NOT EXISTS fb_msgs(
    fb_id INTEGER NOT NULL, chat_id INTEGER NOT NULL, msg_id INTEGER NOT NULL,
    PRIMARY KEY(fb_id, chat_id, msg_id));
CREATE TABLE IF NOT EXISTS bank_tx(
    tx_id TEXT PRIMARY KEY, order_id INTEGER, amount INTEGER NOT NULL DEFAULT 0,
    descr TEXT, status TEXT NOT NULL, at INTEGER);
CREATE TABLE IF NOT EXISTS share_tools(
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, file_id TEXT NOT NULL, file_unique_id TEXT,
    file_name TEXT, file_size INTEGER NOT NULL DEFAULT 0, mime TEXT, added_by INTEGER, created INTEGER, updated INTEGER);
CREATE TABLE IF NOT EXISTS share_tool_dl(
    tool_id INTEGER NOT NULL, user_id INTEGER NOT NULL, cnt INTEGER NOT NULL DEFAULT 1,
    first_at INTEGER, last_at INTEGER, PRIMARY KEY(tool_id, user_id));
CREATE TABLE IF NOT EXISTS tool_ses(
    user_id INTEGER NOT NULL, tool_id INTEGER NOT NULL, ver INTEGER, seed INTEGER, hist TEXT, meta TEXT, updated INTEGER,
    PRIMARY KEY(user_id, tool_id));
"""
)


def _ensure_cols(table, cols):
    """Nâng cấp DB cũ: thêm cột còn thiếu (không mất dữ liệu)."""
    have = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
    for name, ddl in cols.items():
        if name not in have:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


_ensure_cols(
    "feedback",
    {"photo_id": "TEXT", "status": "TEXT", "msg_id": "INTEGER", "submitted": "INTEGER",
     "handled_by": "INTEGER", "handled_at": "INTEGER"},
)


_ensure_cols(
    "orders",
    {
        "bonus": "INTEGER NOT NULL DEFAULT 0",  # tiền tặng thêm (ưu đãi sự kiện + gifcode) chốt lúc tạo đơn
        "gift": "TEXT",  # gifcode "nạp tặng thêm %" đã dùng cho đơn này
    },
)

# Nâng cấp từ bản cũ (kho key nội bộ): game / gói giờ là bản sao danh mục từ sunviw (đồng bộ mỗi vài giây).
_ensure_cols(
    "games",
    {
        "api": "INTEGER NOT NULL DEFAULT 0",  # 1 = game lấy từ sunviw; 0 = game mẫu cũ (ẩn hẳn khỏi bot)
        "sell": "INTEGER NOT NULL DEFAULT 1",  # panel bật/tắt bán game này
        "link": "TEXT",  # link game (panel chỉnh) — hiện sau khi mua key + dưới bài feedback ở box
        "offt": "TEXT",  # tên các bàn đang OFF server (chỉ admin xem)
    },
)
# Game THẬT trong tool (Sun · Hit · LC79 · BetVip · Max789...) lấy từ catalog của sunviw_api.py (khóa "tools"): is_off = bất kỳ bàn nào OFF server.
# Feedback và "Game Đã Mua Key" đều theo bảng này (không còn danh sách FEEDBACK_GAMES gõ tay).
db.execute(
    "CREATE TABLE IF NOT EXISTS tool_games("
    "code TEXT PRIMARY KEY, name TEXT NOT NULL, link TEXT, is_off INTEGER NOT NULL DEFAULT 0, offt TEXT, sort INTEGER NOT NULL DEFAULT 0, "
    "shared INTEGER NOT NULL DEFAULT 1)"
)
_ensure_cols("tool_games", {"shared": "INTEGER NOT NULL DEFAULT 1"})  # shared = 1: game đang DÙNG KEY CHUNG (key ALL-…) · 0: dùng key riêng của game (vd LC79-…)
_ensure_cols("share_tools", {"kind": "TEXT NOT NULL DEFAULT 'file'", "html": "TEXT", "schema": "TEXT"})  # kind 'html' = tool chạy trong bot (html = mã nguồn, schema = ô nhập / nút bot đọc được)
_ensure_cols("share_tools", {"boxed": "INTEGER NOT NULL DEFAULT 0"})  # thời điểm đã thông báo tool lên box (0 = chưa) — chống đăng trùng
_ensure_cols("feedback", {"game": "TEXT"})  # game khách chọn khi gửi feedback
_ensure_cols("feedback", {"tool": "TEXT"})  # feedback Tool Free: tên tool khách chọn (lưu tên, tool bị xóa vẫn còn)
_ensure_cols("feedback", {"photos": "TEXT", "album": "TEXT"})  # photos = JSON list file_id (nhiều ảnh); album = JSON list message_id album ở chat khách (để xóa)
_ensure_cols("giftcodes", {"batch": "TEXT"})  # mã lô: gifcode tạo hàng loạt cùng 1 lần có chung batch (NULL = mã lẻ)
_ensure_cols("users", {"blocked": "INTEGER NOT NULL DEFAULT 0"})  # khách đã chặn bot -> broadcast bỏ qua
_ensure_cols("users", {"banned": "INTEGER NOT NULL DEFAULT 0"})  # admin chính khóa tài khoản khách (không dùng được bot)
_ensure_cols("suggestions", {"reply": "TEXT", "replied_by": "INTEGER", "replied_at": "INTEGER"})  # admin trả lời góp ý (gửi riêng cho khách đó)


# ============================== TIỆN ÍCH ==============================


def esc(s):
    return html.escape(str(s or ""))


def money(n):
    return f"{int(n):,}".replace(",", ".") + "đ"


def fmt_time(ts):
    return datetime.fromtimestamp(ts, VN).strftime("%H:%M %d/%m")


def fmt_size(n):
    """1536 -> '1.5 KB'."""
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


DAY_LABEL = {1: "1 Ngày", 3: "3 Ngày", 7: "1 Tuần", 30: "1 Tháng", 60: "2 Tháng", 90: "3 Tháng"}


def pkg_label(code):
    """'30d' -> '1 Tháng' · '1d' -> '1 Ngày' · '12h' -> '12 Giờ' (gói do sunviw đặt tên theo số ngày)."""
    m = re.fullmatch(r"(\d+)([hd])", (code or "").lower())
    if not m:
        return (code or "").upper()
    n = int(m.group(1))
    if m.group(2) == "h":
        return f"{n} Giờ"
    return DAY_LABEL.get(n, f"{n} Ngày")


def pkg_days(code):
    """'30d' -> 30. Gói không phải dạng ngày -> None."""
    m = re.fullmatch(r"(\d+)d", (code or "").lower())
    return int(m.group(1)) if m else None


GIFT_HOURS_MAX = 720  # gifcode tặng key theo GIỜ: tối đa 720 giờ (30 ngày) — khớp SUNVIW_BOT_GIFT_HOURS_MAX ở server sunviw
GIFT_BULK_MAX = 500  # tạo hàng loạt: tối đa số mã / 1 lần
GIFT_CHUNK = 100  # gửi / đăng lô gifcode: tối đa số mã trong 1 tin (tránh vượt giới hạn 4096 ký tự của Telegram)


def pkg_hours(code):
    """'6h' -> 6 (gói tặng theo GIỜ, chỉ dùng cho gifcode). Không phải dạng giờ -> None."""
    m = re.fullmatch(r"(\d{1,4})h", (code or "").lower())
    return int(m.group(1)) if m and int(m.group(1)) >= 1 else None


def pkg_secs(code):
    """'30d' -> 2592000 · '6h' -> 21600 (thời lượng gói, giây). Sai định dạng -> None."""
    m = re.fullmatch(r"(\d+)([hd])", (code or "").lower())
    return int(m.group(1)) * (3600 if m.group(2) == "h" else 86400) if m else None


def parse_amount(s):
    """'50000' / '50.000' / '50k' / '1tr' -> int. Sai định dạng -> None."""
    s = (s or "").lower().replace("đ", "").replace("d", "").replace(" ", "").replace(",", "").replace(".", "")
    m = re.fullmatch(r"(\d+)(k|tr)?", s)
    if not m:
        return None
    n = int(m.group(1))
    return n * {"k": 1000, "tr": 1_000_000, None: 1}[m.group(2)]


def gen_code(prefix="GC", n=8):
    return prefix + "".join(random.choices(string.ascii_uppercase + string.digits, k=n))


# ---------- Vai trò & quyền ----------
# Admin chính  = ID đầu tiên trong danh sách admin (config.env hoặc panel). Có MỌI quyền.
# Admin phụ    = người dùng KEY admin phụ (admin chính tạo ở panel sunviw) + đã khai Chat ID khi nhập key. Quyền do admin chính tích ở panel
#                (mặc định: duyệt đơn nạp · duyệt feedback · broadcast) — đổi quyền có hiệu lực trong vài giây, không cần làm gì ở bot.
# Các ID sau ID đầu trong danh sách admin cũ (config.env) vẫn được giữ như admin phụ với quyền mặc định.
PERM_NAME = {
    "deposit": "Duyệt đơn nạp tiền", "feedback": "Duyệt feedback", "broadcast": "Thông báo toàn bot (broadcast)",
    "gift": "Tạo / xóa gifcode", "promo": "Tạo / sửa ưu đãi",
    "txhistory": "Xem lịch sử giao dịch (nạp tiền + mua key)",
    "bcdel": "Xóa tin nhắn thông báo đã gửi",
    "mail": "Hòm thư góp ý (đọc & trả lời)",
    "customers": "Quản lý khách (tìm / xem hồ sơ)",
}
# Luôn CHỈ admin chính (không cấp được): cộng / trừ tiền khách · khóa / mở khóa tài khoản · phân quyền · thông tin ngân hàng.
BOT_PERMS = tuple(PERM_NAME)  # các quyền có tác dụng ở bot (các quyền còn lại của admin chính chỉ có ở panel)
DEFAULT_PERMS = ("deposit", "feedback", "broadcast")
SUBS = {}  # chat_id -> {"name": ..., "perms": set(...)}  (đồng bộ từ sunviw)
SUBS_TTL = 600  # mất liên lạc sunviw quá lâu -> admin phụ tạm mất quyền (admin chính vẫn dùng được)
SYNC = {"ok_at": 0.0, "seeded": False, "err": ""}
SYNC_FRESH = 45  # quá số giây này chưa đồng bộ được với sunviw -> coi như bảo trì (không bán key)


def api_fresh():
    return api.ready and time.time() - SYNC["ok_at"] <= SYNC_FRESH


def is_main(uid):
    return MAIN_ADMIN is not None and uid == MAIN_ADMIN


def sub_of(uid):
    s = SUBS.get(uid)
    return s if s and time.time() - SYNC["ok_at"] <= SUBS_TTL else None


def role_of(uid):
    if is_main(uid):
        return "main"
    return "sub" if (sub_of(uid) or uid in ADMIN_IDS) else None


def perms_of(uid):
    if is_main(uid):
        return set(BOT_PERMS)
    out = set()
    if uid in ADMIN_IDS:
        out |= set(DEFAULT_PERMS)
    s = sub_of(uid)
    if s:
        out |= set(s["perms"]) & set(BOT_PERMS)
    return out


def has_perm(uid, perm):
    return perm in perms_of(uid)


def is_admin(uid):
    return role_of(uid) is not None


def admins_with(perm):
    """Chat ID mọi admin có quyền `perm` (admin chính + admin phụ)."""
    ids = list(ADMIN_IDS) + [i for i in SUBS if i not in ADMIN_IDS]
    return [i for i in ids if has_perm(i, perm)]


def role_text(uid):
    r = role_of(uid)
    if r == "main":
        return "Admin chính"
    if r == "sub":
        s = sub_of(uid)
        return "Admin phụ" + (f" · {esc(s['name'])}" if s and s.get("name") else "")
    return ""


def cskh_url():
    if CSKH_USERNAME:
        return f"https://t.me/{CSKH_USERNAME}"
    if CSKH_ID:
        return f"tg://user?id={CSKH_ID}"
    return None


def get_user(tg_user):
    db.execute(
        "INSERT INTO users(id,name,username,created) VALUES(?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET name=excluded.name, username=excluded.username, blocked=0",
        (tg_user.id, tg_user.full_name or "Bạn", tg_user.username, int(time.time())),
    )
    return db.execute("SELECT * FROM users WHERE id=?", (tg_user.id,)).fetchone()


def reload_user(uid):
    return db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


def add_log(c, uid, kind, detail="", extra="", amount=0):
    c.execute(
        "INSERT INTO logs(user_id,kind,detail,extra,amount,at) VALUES(?,?,?,?,?,?)",
        (uid, kind, detail, extra, amount, int(time.time())),
    )


# --- Game & gói: bản sao danh mục từ sunviw (đồng bộ mỗi vài giây — xem sync_catalog). ---
# games.online = 1 chỉ khi: panel đang bật bán + KHÔNG bàn nào của game bị OFF server + có gói có giá. Game OFF -> biến mất khỏi "Mua Key".
def games_online():
    if not api_fresh():
        return []
    return db.execute("SELECT * FROM games WHERE api=1 AND sell=1 AND online=1 ORDER BY sort, code").fetchall()


def games_all():
    return db.execute("SELECT * FROM games WHERE api=1 ORDER BY sort, code").fetchall()


def game_link(code):
    r = db.execute("SELECT link FROM games WHERE code=?", (code,)).fetchone()
    return (r["link"] or "").strip() if r else ""


def tool_games_all():
    """Game thật trong tool, theo đúng thứ tự file API (kèm cờ is_off). Rỗng = file API bản cũ chưa có danh sách -> dùng cách cũ."""
    return db.execute("SELECT * FROM tool_games ORDER BY sort, code").fetchall()


def tool_game(code):
    return db.execute("SELECT * FROM tool_games WHERE code=?", (code or "",)).fetchone()


def tool_link(t):
    """Link game: panel sunviw (Game trong bot); chưa đặt thì dùng link cũ trong FEEDBACK_GAMES nếu trùng mã."""
    return (t["link"] or "").strip() or (FB_GAMES.get(t["code"]) or {}).get("link", "")


def fb_game_info(code):
    """(tên, link) của game trong feedback: theo danh sách game của file API; không có (feedback cũ) thì FEEDBACK_GAMES, rồi danh mục key."""
    if not code:
        return None, ""
    t = tool_game(code)
    if t:
        return t["name"], tool_link(t)
    g = FB_GAMES.get(code)
    if g:
        return g["name"], g["link"] or game_link(code)
    r = db.execute("SELECT name FROM games WHERE code=?", (code,)).fetchone()
    return (r["name"] if r else None), game_link(code)


def is_auto_game(g):
    """Mục key 'Auto cược' (mã hoặc tên có chữ auto); mục còn lại là key dùng chung mọi game."""
    name = re.sub(r"\(.*?\)|\btrừ\b.*", "", str(g["name"]).lower())  # "Mọi game (trừ Auto cược)" KHÔNG phải mục Auto cược
    return "auto" in f"{g['code']} {name}".lower()


def buy_label(g, games):
    """Nhãn nút mua: 'Mua Key' / 'Mua Key Auto Cược'. Nếu có >1 mục cùng loại thì ghi thêm tên để khỏi nhầm."""
    auto = is_auto_game(g)
    same = [x for x in games if is_auto_game(x) == auto]
    base = "Mua Key Auto Cược" if auto else "Mua Key"
    return base if len(same) == 1 else f"{base} · {g['name']}"


# ============================== ƯU ĐÃI ==============================
# kind: key_pct  = giảm X% giá key | key_flat = giảm X đồng mỗi key | dep_pct = nạp tặng thêm X% giá trị nạp
# game / pkg_code = NULL -> áp dụng mọi game / mọi gói.   ends = NULL -> không hết hạn.
# Nhiều ưu đãi cùng loại trùng nhau: lấy cái có lợi nhất cho khách (KHÔNG cộng dồn).
PROMO_KINDS = {"keypct": "key_pct", "keyflat": "key_flat", "dep": "dep_pct"}


def active_promos(kinds=None):
    t = int(time.time())
    rows = db.execute(
        "SELECT * FROM promos WHERE active=1 AND (ends IS NULL OR ends>?) ORDER BY id", (t,)
    ).fetchall()
    return [p for p in rows if not kinds or p["kind"] in kinds]


def promo_discount(p, base):
    """Số tiền giảm của 1 ưu đãi giảm giá key trên giá gốc `base`."""
    d = base * p["value"] // 100 if p["kind"] == "key_pct" else p["value"]
    return max(0, min(d, base))


def key_price(game, pkg_code, base):
    """Giá key sau ưu đãi -> (giá, ưu đãi đang áp dụng hoặc None)."""
    best, best_d = None, 0
    for p in active_promos(("key_pct", "key_flat")):
        if p["game"] not in (None, game) or p["pkg_code"] not in (None, pkg_code):
            continue
        d = promo_discount(p, base)
        if d > best_d:
            best, best_d = p, d
    return base - best_d, best


def dep_bonus(amount):
    """Tiền tặng thêm khi nạp `amount` -> (bonus, ưu đãi đang áp dụng hoặc None)."""
    best, best_b = None, 0
    for p in active_promos(("dep_pct",)):
        if amount < p["min_amount"]:
            continue
        b = amount * p["value"] // 100
        if b > best_b:
            best, best_b = p, b
    return best_b, best


def promo_tag(p):
    return f"-{p['value']}%" if p["kind"] == "key_pct" else f"-{money(p['value'])}"


def promo_scope(p):
    if p["game"]:
        g = db.execute("SELECT name FROM games WHERE code=?", (p["game"],)).fetchone()
        s = g["name"] if g else p["game"]
    else:
        s = "tất cả game"
    if p["pkg_code"]:
        s += f" · gói {pkg_label(p['pkg_code'])}"
    return s


def promo_left(p):
    if not p["ends"]:
        return ""
    s = p["ends"] - int(time.time())
    if s <= 0:
        return "đã hết hạn"
    if s >= 86400:
        return f"còn {s // 86400} ngày"
    if s >= 3600:
        return f"còn {s // 3600} giờ"
    return f"còn {max(1, s // 60)} phút"


def promo_desc(p):
    """Nội dung 1 ưu đãi (HTML), không kèm thời gian."""
    if p["kind"] == "dep_pct":
        cond = f"từ {money(p['min_amount'])}" if p["min_amount"] else "mọi mức nạp"
        return f"Nạp {cond}: tặng thêm <b>{p['value']}%</b> giá trị nạp"
    what = f"{p['value']}%" if p["kind"] == "key_pct" else money(p["value"])
    return f"Giảm <b>{what}</b> giá key — {esc(promo_scope(p))}"


def promo_line(p):
    """Nội dung 1 ưu đãi kèm thời gian còn lại (HTML)."""
    left = promo_left(p)
    return promo_desc(p) + (f" <i>({left})</i>" if left else "")


def fmt_span(s):
    """Số giây -> '2 ngày' / '36 giờ' / '30 phút'."""
    if s % 86400 == 0:
        return f"{s // 86400} ngày"
    if s % 3600 == 0:
        return f"{s // 3600} giờ"
    return f"{max(1, s // 60)} phút"


def promo_box_text(p):
    """Tin thông báo công khai khi admin vừa tạo ưu đãi: nội dung + chạy trong bao lâu + hết hạn lúc nào."""
    if p["ends"]:
        when = f"trong <b>{fmt_span(p['ends'] - p['created'])}</b> (đến {fmt_time(p['ends'])})"
    else:
        when = "<b>không giới hạn thời gian</b>"
    return (
        f"🔥 <b>ƯU ĐÃI MỚI</b>\n{LINE}\n"
        f"{'💰' if p['kind'] == 'dep_pct' else '🛒'} {promo_desc(p)}\n"
        f"⏳ Áp dụng {when}\n{LINE}\n"
        f"👉 Vào bot, ưu đãi <b>tự động áp dụng</b> khi nạp tiền / mua key!"
    )


def parse_duration(s):
    """'2d' / '12h' / '30m' -> số giây; '0' -> 0 (không hết hạn); sai định dạng -> None."""
    m = re.fullmatch(r"0|(\d+)([mhd])", (s or "").strip().lower())
    if not m:
        return None
    return int(m.group(1)) * {"m": 60, "h": 3600, "d": 86400}[m.group(2)] if m.group(1) else 0


# ============================== GIFCODE ==============================
# kind: money    = tặng tiền vào số dư
#       key      = tặng 1 key
#       dep_pct  = nạp tiền được tặng thêm X% giá trị đơn nạp
#       key_pct  = giảm X% giá key          |  key_flat = giảm X đồng giá key
# giftcodes.amount = giá trị (số tiền hoặc %), max_uses = SỐ LƯỢNG được nhập, mỗi khách chỉ nhập 1 lần / mã.
# Gifcode tạo HÀNG LOẠT (cùng 1 lô / batch): mỗi khách chỉ nhập được 1 mã TRONG LÔ đó (nhập mã thứ 2 -> báo 'quá giới hạn'); lô khác nhập bình thường.
# 3 loại cuối (GIFT_DEFERRED) không cộng ngay: khách nhập mã -> mã tự áp dụng vào đơn nạp / đơn mua key kế tiếp.
#   - dep_pct : lượt dùng bị giữ khi tạo đơn nạp; đơn bị hủy / từ chối / quá GIFT_HOLD giây chưa chuyển khoản -> trả lại lượt.
#   - key_*   : lượt dùng chỉ bị trừ khi mua key thành công.
# Gifcode CỘNG DỒN với ưu đãi sự kiện (ưu đãi trước, gifcode tính trên giá đã giảm).
GIFT_KINDS = {"money": "money", "key": "key", "dep": "dep_pct", "keypct": "key_pct", "keyflat": "key_flat"}
GIFT_DEFERRED = ("dep_pct", "key_pct", "key_flat")
GIFT_HOLD = 1800
GIFT_HINT = {
    "dep_pct": "Gifcode sẽ <b>tự áp dụng cho đơn nạp tiếp theo</b> — vào <b>Nạp Tiền</b> rồi chọn số tiền.",
    "key_pct": "Gifcode sẽ <b>tự áp dụng khi mua key</b> — giá giảm hiện ở bước xác nhận mua.",
    "key_flat": "Gifcode sẽ <b>tự áp dụng khi mua key</b> — giá giảm hiện ở bước xác nhận mua.",
}
GIFT_USAGE = (
    "Cú pháp:\n"
    "<code>/gifcode dep 10 [lượt] [MÃ]</code>  nạp tặng thêm 10% giá trị đơn\n"
    "<code>/gifcode keypct 20 [lượt] [MÃ]</code>  giảm 20% giá key\n"
    "<code>/gifcode keyflat 5000 [lượt] [MÃ]</code>  giảm 5.000đ giá key\n"
    "<code>/gifcode money 50000 [lượt] [MÃ]</code>  tặng tiền vào số dư\n"
    "<code>/gifcode key lc79 30d [lượt] [MÃ]</code>  tặng 1 key theo NGÀY (sunviw sinh key)\n"
    f"<code>/gifcode key lc79 6h [lượt] [MÃ]</code>  tặng 1 key theo GIỜ (1h – {GIFT_HOURS_MAX}h)\n"
    f"<code>/gifcode key lc79 6h 1 x50</code>  tạo HÀNG LOẠT 50 mã (xN, tối đa {GIFT_BULK_MAX}) — mã ngẫu nhiên, thêm <code>box</code> cuối lệnh để đăng cả lô lên box\n"
    "<i>lượt = số lượng được nhập / mã (mặc định 1). Hoặc dùng nút trong /admin → Tạo Gifcode.\n"
    "Gifcode tạo hàng loạt (xN): mỗi khách chỉ nhập được <b>1 mã / lô</b> — nhập mã thứ 2 của cùng lô sẽ báo quá giới hạn, lô khác nhập bình thường.\n"
    "Thêm <code>box</code> ở CUỐI lệnh để đăng gifcode lên box, vd: <code>/gifcode money 50000 10 box</code>\n"
    "Tin trên box TỰ CẬP NHẬT: mã nào hết lượt thì biến mất khỏi tin; dùng hết cả đợt thì hiện lại toàn bộ mã kèm ghi chú đã dùng hết.</i>"
)


def parse_value(kind, s):
    """Giá trị nhập tay: loại % -> số nguyên trong khoảng cho phép; loại tiền -> '5000' / '5k'. Sai -> None."""
    s = (s or "").strip()
    if kind in ("key_pct", "dep_pct"):
        s = s.rstrip("%").strip()
        if not re.fullmatch(r"[0-9]+", s):
            return None
        n = int(s)
        return n if 1 <= n <= (99 if kind == "key_pct" else 200) else None
    n = parse_amount(s)
    return n if n and n >= 1 else None


def gift_lookup(code, uid, c=None):
    """Gifcode có dùng được cho khách không -> (row, None) hoặc (None, 'invalid' | 'used_up' | 'already' | 'batch_limit').
    batch_limit: mã thuộc 1 lô (tạo hàng loạt xN) mà khách đã nhập 1 mã khác CÙNG LÔ rồi -> mỗi khách chỉ được 1 mã / lô."""
    c = c or db
    code = (code or "").strip().upper()
    g = c.execute("SELECT * FROM giftcodes WHERE code=?", (code,)).fetchone()
    if not g:
        return None, "invalid"
    if c.execute("SELECT 1 FROM orders WHERE user_id=? AND gift=? AND status='waiting_pay'", (uid, code)).fetchone():
        return g, None  # lượt đang được giữ bởi chính đơn nạp (chờ chuyển khoản) của khách này
    if g["batch"] and c.execute(
        "SELECT 1 FROM giftcode_uses u JOIN giftcodes x ON x.code=u.code WHERE x.batch=? AND u.user_id=? AND u.code<>?",
        (g["batch"], uid, code),
    ).fetchone():
        return None, "batch_limit"  # đã nhập 1 mã của lô này (lượt đang giữ cho đơn nạp cũng tính) -> không nhập thêm mã cùng lô
    if g["used_count"] >= g["max_uses"]:
        return None, "used_up"
    if c.execute("SELECT 1 FROM giftcode_uses WHERE code=? AND user_id=?", (code, uid)).fetchone():
        return None, "already"
    return g, None


_gift_dirty = set()  # mã gifcode vừa đổi số lượt (nhập / trả lượt / xóa) -> job nền sửa lại tin đã đăng lên box (gift_box_loop)


def gift_take(c, g, uid):
    c.execute("UPDATE giftcodes SET used_count=used_count+1 WHERE code=?", (g["code"],))
    c.execute("INSERT INTO giftcode_uses(code,user_id,at) VALUES(?,?,?)", (g["code"], uid, int(time.time())))
    _gift_dirty.add(g["code"])


def gift_release(c, code, uid):
    """Trả lại 1 lượt gifcode (đơn nạp bị hủy / từ chối)."""
    if c.execute("DELETE FROM giftcode_uses WHERE code=? AND user_id=?", (code, uid)).rowcount:
        c.execute("UPDATE giftcodes SET used_count=MAX(used_count-1,0) WHERE code=?", (code,))
        _gift_dirty.add(code)


def release_waiting(c, uid, oid=None):
    """Hủy đơn nạp đang chờ chuyển khoản của khách (1 đơn hoặc tất cả) và trả lại lượt gifcode nếu có."""
    sql, args = "SELECT * FROM orders WHERE user_id=? AND status='waiting_pay'", [uid]
    if oid:
        sql, args = sql + " AND id=?", args + [oid]
    for o in c.execute(sql, args).fetchall():
        c.execute("UPDATE orders SET status='canceled' WHERE id=?", (o["id"],))
        if o["gift"]:
            gift_release(c, o["gift"], uid)


def expire_gift_orders(c):
    """Đơn nạp có gifcode mà quá GIFT_HOLD giây vẫn chưa bấm 'Tôi đã chuyển khoản' -> hủy, nhả lượt cho người khác."""
    old = c.execute(
        "SELECT * FROM orders WHERE status='waiting_pay' AND gift IS NOT NULL AND created<?",
        (int(time.time()) - GIFT_HOLD,),
    ).fetchall()
    for o in old:
        c.execute("UPDATE orders SET status='canceled' WHERE id=?", (o["id"],))
        gift_release(c, o["gift"], o["user_id"])


def gift_discount(g, base):
    """Số tiền giảm của gifcode giảm giá key trên giá `base`."""
    d = base * g["amount"] // 100 if g["kind"] == "key_pct" else g["amount"]
    return max(0, min(d, base))


def gift_tag(g):
    return f"-{g['amount']}%" if g["kind"] == "key_pct" else f"-{money(g['amount'])}"


def gift_reward_text(g):
    """Mô tả phần thưởng của gifcode (HTML). g có thể là Row hoặc dict: kind, amount, game, pkg_code."""
    k = g["kind"]
    if k == "money":
        return f"💲 Tặng <b>{money(g['amount'])}</b> vào số dư"
    if k == "key":
        gm = db.execute("SELECT name FROM games WHERE code=?", (g["game"],)).fetchone()
        return f"🔑 Tặng 1 key <b>{esc(gm['name'] if gm else g['game'])} · {pkg_label(g['pkg_code'])}</b>"
    if k == "dep_pct":
        return f"💰 Nạp tiền được tặng thêm <b>{g['amount']}%</b> giá trị đơn nạp"
    if k == "key_pct":
        return f"🛒 Giảm <b>{g['amount']}%</b> giá key"
    return f"🛒 Giảm <b>{money(g['amount'])}</b> giá key"


def active_gift(ctx, uid, slot, kinds):
    """Gifcode khách đang giữ trong phiên (slot = 'dep_gift' | 'key_gift'). Hết hiệu lực -> bỏ."""
    code = ctx.user_data.get(slot) if ctx else None
    if not code:
        return None
    g, bad = gift_lookup(code, uid)
    if bad or g["kind"] not in kinds:
        ctx.user_data.pop(slot, None)
        return None
    return g


def create_promo(kind, value, game, pkg, min_amount, secs):
    now = int(time.time())
    pid = db.execute(
        "INSERT INTO promos(kind,value,game,pkg_code,min_amount,ends,created) VALUES(?,?,?,?,?,?,?)",
        (kind, value, game, pkg, min_amount, now + secs if secs else None, now),
    ).lastrowid
    return db.execute("SELECT * FROM promos WHERE id=?", (pid,)).fetchone()


def create_gift(uid, kind, value, game, pkg, uses, code, batch=None):
    """Tạo gifcode -> row, hoặc None nếu mã đã tồn tại."""
    try:
        db.execute(
            "INSERT INTO giftcodes(code,kind,amount,game,pkg_code,max_uses,created_by,created,batch) VALUES(?,?,?,?,?,?,?,?,?)",
            (code, kind, value, game, pkg, uses, uid, int(time.time()), batch),
        )
    except sqlite3.IntegrityError:
        return None
    return db.execute("SELECT * FROM giftcodes WHERE code=?", (code,)).fetchone()


_GC_ALPHA = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # bỏ ký tự dễ nhầm (0/O, 1/I)


def create_gift_batch(uid, kind, value, game, pkg, uses, count):
    """Tạo HÀNG LOẠT `count` gifcode ngẫu nhiên (secrets, 10 ký tự) cùng 1 lô -> (mã lô, [danh sách mã])."""
    batch = secrets.token_hex(3).upper()
    codes, now = [], int(time.time())
    with tx() as c:
        for _ in range(count * 20):
            if len(codes) >= count:
                break
            code = "GC" + "".join(secrets.choice(_GC_ALPHA) for _ in range(10))
            added = c.execute(
                "INSERT OR IGNORE INTO giftcodes(code,kind,amount,game,pkg_code,max_uses,created_by,created,batch) VALUES(?,?,?,?,?,?,?,?,?)",
                (code, kind, value, game, pkg, uses, uid, now, batch),
            ).rowcount
            if added:
                codes.append(code)
    return batch, codes


def gift_batch_msgs(batch, codes, gft, uses, public=False, bot_user=None):
    """Chia lô gifcode thành các tin (mỗi tin tối đa GIFT_CHUNK mã) -> [text].
    public=False: bản gửi cho admin · public=True: bản đăng công khai lên box (có hướng dẫn nhập mã ở tin cuối)."""
    parts = [codes[i : i + GIFT_CHUNK] for i in range(0, len(codes), GIFT_CHUNK)]
    total = len(parts)
    where = f"<b>@{esc(bot_user)}</b>" if bot_user else "bot"
    out = []
    for n, part in enumerate(parts, 1):
        title = ("🎁 <b>GIFCODE MỚI</b>" if public else f"📦 <b>LÔ GIFCODE #{batch}</b>") + f" · {len(codes)} mã"
        if total > 1:
            title += f" · phần {n}/{total}"
        lines = [title, LINE]
        if n == 1:
            lines += [
                f"Phần thưởng mỗi mã: {gift_reward_text(gft)}",
                f"🔢 Mỗi mã nhập tối đa: <b>{uses}</b> lượt (mỗi khách chỉ nhập được 1 mã trong lô)",
                LINE,
            ]
        lines += [f"<code>{c}</code>" for c in part]
        if public and n == total:
            lines += [
                LINE,
                f"👉 Vào {where} → <b>Nạp Tiền</b> hoặc <b>Mua Key</b> → 🎁 <b>Nhập Gifcode</b>",
                "⚡ Số lượng có hạn, nhập sớm nhé!",
            ]
        out.append("\n".join(lines))
    return out


async def send_gift_batch(bot, chat, batch, codes, gft, uses, kb=None):
    """Gửi TOÀN BỘ mã của lô cho admin dưới dạng tin nhắn (chạm vào mã để sao chép), không cần file .txt.
    kb (nếu có) gắn vào tin CUỐI để nút nằm sát dưới danh sách."""
    msgs = gift_batch_msgs(batch, codes, gft, uses)
    try:
        for i, t in enumerate(msgs):
            if i:
                await asyncio.sleep(0.4)
            await bot.send_message(chat, t, reply_markup=kb if i == len(msgs) - 1 else None)
    except TelegramError as e:
        log.warning("Gửi danh sách gifcode lô %s lỗi: %s", batch, e)


# ============================== THÔNG BÁO LÊN BOX ==============================


def mask_user(name):
    """Che bớt tên khách khi đăng công khai: 'Nguyễn Văn An' -> 'Ng***An'."""
    n = unicodedata.normalize("NFC", (name or "").strip()) or "Khách"
    if len(n) <= 2:
        return n[0] + "***"
    if len(n) <= 5:
        return n[0] + "***" + n[-1]
    return n[:2] + "***" + n[-2:]


async def box_send(bot, fn):
    """Chạy `await fn(target, extra)` với box thông báo -> kết quả của fn, hoặc None nếu chưa cấu hình / lỗi.
    Tự thử thêm ID dạng -100… và ID nhóm vừa nâng cấp. Lỗi chỉ ghi log, không ảnh hưởng thao tác của khách."""
    if NOTIFY_CHAT is None:
        return None
    extra = {"message_thread_id": NOTIFY_THREAD_ID} if NOTIFY_THREAD_ID else {}
    targets = [NOTIFY_CHAT]
    if isinstance(NOTIFY_CHAT, int) and NOTIFY_CHAT < 0 and not str(NOTIFY_CHAT).startswith("-100"):
        # Telegram Web chỉ hiện ID rút gọn; supergroup/kênh thật là -100 + số đó
        targets.append(int(f"-100{-NOTIFY_CHAT}"))
    err = None
    for target in targets:  # targets có thể được thêm ID mới trong vòng lặp (nhóm vừa nâng cấp)
        try:
            return await fn(target, extra)
        except ChatMigrated as e:
            err = e
            if e.new_chat_id not in targets:
                targets.append(e.new_chat_id)
        except TelegramError as e:
            err = e
    log.warning("Đăng thông báo lên box lỗi: %s (kiểm tra NOTIFY_CHAT_ID / FEEDBACK_CHAT_ID và quyền gửi tin của bot)", err)
    return None


async def post_box_msg(bot, text):
    """Đăng 1 tin chữ lên box -> Message đã gửi (để nhớ mã tin mà sửa sau này), hoặc None nếu không đăng được."""
    return await box_send(bot, lambda t, ex: bot.send_message(t, text, **ex))


async def post_box(bot, text):
    """Đăng thông báo công khai lên box -> True nếu đăng được. Lỗi chỉ ghi log, không ảnh hưởng thao tác của khách."""
    return await post_box_msg(bot, text) is not None


def box_task(ctx, text):
    """Đăng lên box chạy nền, không làm chậm thao tác của khách."""
    ctx.application.create_task(post_box(ctx.bot, text))


async def post_box_many(bot, texts):
    """Đăng lần lượt nhiều tin lên box (cách nhau ~1,2s để không dính giới hạn tốc độ) -> (số tin đã đăng, tổng số tin).
    Dừng ngay khi 1 tin lỗi để không đăng thiếu giữa chừng mà không biết."""
    ok = 0
    for i, t in enumerate(texts):
        if i:
            await asyncio.sleep(1.2)
        if not await post_box(bot, t):
            break
        ok += 1
    return ok, len(texts)


def gift_box_note(ok, total):
    """Câu báo kết quả sau khi đăng lô gifcode lên box."""
    if total and ok == total:
        return "📢 Đã đăng cả lô gifcode lên box (tự cập nhật khi có người nhập)."
    if ok:
        return f"⚠️ Mới đăng được {ok}/{total} tin lên box — kiểm tra quyền gửi tin của bot rồi thử lại ở 🎟 DS Gifcode."
    return "⚠️ Chưa đăng được lên box (chưa cấu hình FEEDBACK_CHAT_ID / NOTIFY_CHAT_ID, hoặc bot chưa có quyền gửi tin)."


def gift_batch_kb(batch, posted=False):
    """Nút dưới danh sách lô vừa tạo: đăng cả lô lên box (ẩn sau khi đã đăng) · tạo thêm · DS · bảng admin."""
    rows = [] if posted else [[B("📢 Đăng cả lô lên box", callback_data=f"adm:gbq:{batch}")]]
    rows += [
        [B("🎁 Tạo thêm", callback_data="aw:gift"), B("🎟 DS Gifcode", callback_data="adm:gifts")],
        [B("🛠 Bảng admin", callback_data="adm")],
    ]
    return K(rows)


# ---------- Gifcode đã đăng lên box: TỰ CẬP NHẬT khi có người nhập ----------
# Mỗi tin gifcode đăng lên box được nhớ lại (bảng gift_posts). Khi có người nhập mã, bot SỬA lại chính tin đó:
#   · còn mã  -> chỉ liệt kê các mã CHƯA dùng hết + 1 dòng ghi chú bên dưới
#   · hết mã  -> hiện lại TOÀN BỘ mã đã tạo (gạch ngang) + dòng "đã được sử dụng hết"
# Nội dung luôn dựng lại từ số lượt hiện tại trong DB -> đơn nạp bị hủy / hết hạn giữ mã (trả lượt) thì mã tự hiện lại.
# Mã nhiều lượt (vd 10 lượt) chỉ biến mất khỏi tin khi đã dùng HẾT lượt của mã đó.
GIFT_BOX_TICK = 3  # giây: gom nhiều lần nhập liên tiếp thành 1 lần sửa tin (tránh dính giới hạn tốc độ của Telegram)


def gift_left(codes):
    """{mã: số lượt còn lại} cho các mã còn trong DB (mã đã bị admin xóa thì không có trong kết quả)."""
    out = {}
    for i in range(0, len(codes), 400):
        part = codes[i : i + 400]
        q = ",".join("?" * len(part))
        for r in db.execute(f"SELECT code, max_uses, used_count FROM giftcodes WHERE code IN ({q})", part):
            out[r["code"]] = max(0, r["max_uses"] - r["used_count"])
    return out


def gift_post_text(grp, n, left, bot_user=None):
    """Nội dung tin thứ n (từ 1) của 1 lần đăng gifcode lên box, dựng từ số lượt hiện tại.
    grp = {"all": [mọi mã], "parts": [[mã tin 1], [mã tin 2], ...], "uses": lượt / mã, "reward": HTML phần thưởng}; left = gift_left(grp["all"])."""
    parts, allc, uses = grp["parts"], grp["all"], grp["uses"]
    total, multi = len(allc), len(allc) > 1
    alive = sum(1 for c in allc if left.get(c, 0) > 0)
    mine = parts[n - 1]
    where = f"<b>@{esc(bot_user)}</b>" if bot_user else "bot"
    head = "🎁 <b>GIFCODE MỚI</b>" if alive else "🎁 <b>GIFCODE</b>"
    if multi:
        head += f" · còn {alive}/{total} mã" if alive else f" · {total} mã"
    if len(parts) > 1:
        head += f" · phần {n}/{len(parts)}"
    if not alive:
        head += " · ĐÃ HẾT"
    lines = [head, LINE]
    if not alive:  # hết sạch: hiện lại TOÀN BỘ mã đã tạo (gạch ngang) + ghi chú đã dùng hết
        if n == 1:
            lines += [f"Phần thưởng{' mỗi mã' if multi else ''}: {grp['reward']}", LINE]
        lines += [f"<s>{c}</s>" if multi else f"🎟 Mã: <s>{c}</s>" for c in mine]
        if all(c in left for c in allc):
            lines += [LINE, "❌ <b>Tất cả code đã được sử dụng hết.</b>" if multi else "❌ <b>Code đã được sử dụng hết.</b>"]
        else:  # có mã bị admin xóa -> không nói là "đã dùng hết"
            lines += [LINE, "❌ <b>Gifcode đã kết thúc.</b>"]
        return "\n".join(lines)
    live = [c for c in mine if left.get(c, 0) > 0]
    if multi:
        if n == 1:
            lines += [f"Phần thưởng mỗi mã: {grp['reward']}", f"🔢 Mỗi mã nhập tối đa: <b>{uses}</b> lượt (mỗi khách chỉ nhập được 1 mã trong lô)", LINE]
        if live:
            lines += [f"<code>{c}</code>" for c in live]
            lines += [LINE, "ℹ️ Những code còn lại trong tin nhắn này là code <b>chưa được dùng</b>."]
        else:
            lines.append("✅ Các code ở phần này đã được dùng hết — xem các phần còn lại.")
    else:
        c = mine[0]
        lines += [f"🎟 Mã: <code>{c}</code>", grp["reward"], f"🔢 Còn lại: <b>{left[c]}/{uses}</b> lượt (mỗi khách nhập 1 lần)"]
    if n == len(parts):
        lines += ([] if multi and live else [LINE]) + [
            f"👉 Vào {where} → <b>Nạp Tiền</b> hoặc <b>Mua Key</b> → 🎁 <b>Nhập Gifcode</b>",
            "⚡ Số lượng có hạn, nhập sớm nhé!",
        ]
    return "\n".join(lines)


def gift_post_save(gid, msg, n, codes, uses, reward, text):
    """Ghi nhớ 1 tin gifcode vừa đăng lên box (để sau này sửa lại khi có người nhập)."""
    h = hashlib.md5(text.encode("utf-8")).hexdigest()
    with tx() as c:
        pid = c.execute(
            "INSERT INTO gift_posts(grp,part,chat_id,msg_id,codes,uses,reward,h,created) VALUES(?,?,?,?,?,?,?,?,?)",
            (gid, n, msg.chat_id, msg.message_id, json.dumps(codes), uses, reward, h, int(time.time())),
        ).lastrowid
        c.executemany("INSERT OR IGNORE INTO gift_post_codes(code,post_id) VALUES(?,?)", [(x, pid) for x in codes])


def gift_post_drop(pid):
    db.execute("DELETE FROM gift_post_codes WHERE post_id=?", (pid,))
    db.execute("DELETE FROM gift_posts WHERE id=?", (pid,))


async def post_gift_box(bot, codes, gft, uses, bot_user=None):
    """Đăng gifcode (1 mã hoặc cả lô) lên box và NHỚ mã tin để tự sửa khi có người nhập -> (số tin đã đăng, tổng số tin)."""
    codes = list(codes)
    parts = [codes[i : i + GIFT_CHUNK] for i in range(0, len(codes), GIFT_CHUNK)]
    grp = {"all": codes, "parts": parts, "uses": uses, "reward": gift_reward_text(gft)}
    gid, left, ok = secrets.token_hex(6), gift_left(codes), 0
    try:
        for n, part in enumerate(parts, 1):
            if n > 1:
                await asyncio.sleep(1.2)  # cách nhau để không dính giới hạn tốc độ
            text = gift_post_text(grp, n, left, bot_user)
            m = await post_box_msg(bot, text)
            if m is None:
                break  # dừng ngay để không đăng thiếu giữa chừng mà không biết
            gift_post_save(gid, m, n, part, uses, grp["reward"], text)
            ok += 1
    finally:
        _gift_dirty.update(codes)  # có người nhập ngay trong lúc đang đăng -> job nền sửa lại cho khớp
    return ok, len(parts)


async def gift_box_refresh(bot, codes):
    """Sửa lại các tin trên box có chứa những mã này cho khớp số lượt hiện tại."""
    gids = {
        r["grp"]
        for code in codes
        for r in db.execute("SELECT p.grp FROM gift_post_codes x JOIN gift_posts p ON p.id=x.post_id WHERE x.code=?", (code,))
    }
    if not gids:
        return
    bot_user = await bot_username(bot)
    for gid in gids:
        rows = db.execute("SELECT * FROM gift_posts WHERE grp=? ORDER BY part", (gid,)).fetchall()
        if not rows:
            continue
        parts = [json.loads(r["codes"]) for r in rows]
        grp = {"all": [c for p in parts for c in p], "parts": parts, "uses": rows[0]["uses"], "reward": rows[0]["reward"]}
        left = gift_left(grp["all"])
        for n, r in enumerate(rows, 1):
            text = gift_post_text(grp, n, left, bot_user)
            h = hashlib.md5(text.encode("utf-8")).hexdigest()
            if h == r["h"]:
                continue  # nội dung không đổi (vd đăng xong chưa ai nhập) -> khỏi sửa
            try:
                await bot.edit_message_text(text, chat_id=r["chat_id"], message_id=r["msg_id"])
            except RetryAfter as e:
                await asyncio.sleep(_retry_secs(e) + 1)
                _gift_dirty.update(grp["all"])  # thử lại ở nhịp sau
                break
            except BadRequest as e:
                err = str(e).lower()
                if "not modified" in err:
                    pass
                elif "not found" in err or "can't be edited" in err or "chat not found" in err:  # tin đã bị xóa -> thôi theo dõi
                    gift_post_drop(r["id"])
                    continue
                else:
                    log.warning("Sửa tin gifcode trên box lỗi: %s", e)
                    continue
            except Forbidden:  # bot bị đuổi / bị cấm gửi tin ở box
                gift_post_drop(r["id"])
                continue
            except TelegramError as e:
                log.warning("Sửa tin gifcode trên box lỗi: %s", e)
                if isinstance(e, NetworkError):
                    _gift_dirty.update(grp["all"])
                continue
            db.execute("UPDATE gift_posts SET h=? WHERE id=?", (h, r["id"]))
            await asyncio.sleep(0.4)


async def gift_box_loop(app):
    """Job nền: gom các mã vừa đổi số lượt (có người nhập / trả lượt / admin xóa) rồi sửa lại tin gifcode tương ứng trên box."""
    old = int(time.time()) - 90 * 86400  # dọn bản ghi đăng box quá 90 ngày
    db.execute("DELETE FROM gift_post_codes WHERE post_id IN (SELECT id FROM gift_posts WHERE created<?)", (old,))
    db.execute("DELETE FROM gift_posts WHERE created<?", (old,))
    while True:
        try:
            await asyncio.sleep(GIFT_BOX_TICK)
            if _gift_dirty:
                codes = list(_gift_dirty)
                _gift_dirty.clear()
                await gift_box_refresh(app.bot, codes)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Lỗi job cập nhật gifcode trên box")


def deposit_box_text(name, amount, bonus):
    lines = [
        "💰 <b>NẠP TIỀN THÀNH CÔNG</b>",
        LINE,
        f"👤 <b>{esc(mask_user(name))}</b> vừa nạp tiền",
        f"💵 Số tiền nạp: <b>{money(amount)}</b>",
    ]
    if bonus:
        lines.append(f"🎁 Ưu đãi tặng thêm: <b>+{money(bonus)}</b>")
    lines += [f"✅ Thực nhận: <b>{money(amount + bonus)}</b>", f"🕐 {fmt_time(time.time())}"]
    return "\n".join(lines)


def purchase_box_text(name, gname, label):
    """Tin công khai khi khách mua key. KHÔNG chứa key."""
    return (
        f"🛒 <b>MUA KEY THÀNH CÔNG</b>\n{LINE}\n"
        f"👤 <b>{esc(mask_user(name))}</b> vừa mua key\n"
        f"🎮 Game: <b>{esc(gname)}</b> · {label}\n"
        f"🕐 {fmt_time(time.time())}"
    )


def gift_box_text(g, bot_user=None):
    """Tin công khai khi admin chọn đăng gifcode lên box. CÓ chứa mã (để mọi người cùng nhập)."""
    where = f"<b>@{esc(bot_user)}</b>" if bot_user else "bot"
    return (
        f"🎁 <b>GIFCODE MỚI</b>\n{LINE}\n"
        f"🎟 Mã: <code>{esc(g['code'])}</code>\n"
        f"{gift_reward_text(g)}\n"
        f"🔢 Số lượng: <b>{g['max_uses']}</b> lượt (mỗi khách nhập 1 lần)\n{LINE}\n"
        f"👉 Vào {where} → <b>Nạp Tiền</b> hoặc <b>Mua Key</b> → 🎁 <b>Nhập Gifcode</b>\n"
        f"⚡ Số lượng có hạn, nhập sớm nhé!"
    )


# ============================== GIAO DIỆN ==============================


def home_screen(u):
    keys = db.execute("SELECT COUNT(*) FROM logs WHERE user_id=? AND kind='key'", (u["id"],)).fetchone()[0]
    if u["balance"] <= 0 and keys == 0:
        note = "⚠️ <i>Bạn chưa có số dư. Nạp tiền để bắt đầu mua key.</i>"
    else:
        note = "✅ <i>Chọn chức năng bên dưới để tiếp tục.</i>"
    n_promo = len(active_promos())
    if n_promo:
        note += f"\n🔥 <b>Đang có {n_promo} ưu đãi</b> — tự động áp dụng khi nạp tiền / mua key!"
    adm = is_admin(u["id"])
    role = f"🛡 Vai trò: <b>{role_text(u['id'])}</b>\n" if adm else ""
    text = (
        f"👑 <b>{esc(BOT_NAME)}</b>\n"
        f"✨ <i>Hệ thống bán key &amp; nạp tiền tự động</i>\n"
        f"{LINE}\n"
        f"🙂 Xin chào, <b>{esc(u['name'])}</b>\n"
        f"🆔 ID: <code>{u['id']}</code>\n"
        f"{role}"
        f"💲 Số dư: <b>{money(u['balance'])}</b>\n"
        f"📥 Tổng nạp: <b>{money(u['total_deposit'])}</b>\n"
        f"🔑 Key đã mua: <b>{keys}</b>\n"
        f"{LINE}\n"
        f"{note}"
    )
    # Khách: Mua Key / Nạp Tiền / Feedback / Lịch sử số dư / (Game đã mua key — chỉ hiện khi còn key còn hạn) / CSKH + Góp ý.
    rows = [
        [B("🛒 Mua Key", callback_data="buy"), B("💰 Nạp Tiền", callback_data="dep")],
        [B("💬 Feedback", callback_data="fb"), B("📜 Lịch Sử Số Dư", callback_data="hist")],
    ]
    rst_btn = B("🔄 Reset Thiết Bị", callback_data="rst")  # khách dán key -> bot check key trong server -> xác nhận reset thiết bị
    if mk_entries(u["id"]):  # 0/6 game còn key (chưa mua / hết hạn hết) -> nút tự ẩn
        rows.append([B("🔑 Game Đã Mua Key", callback_data="mk"), rst_btn])
    else:
        rows.append([rst_btn])
    if tools_count():  # admin chưa đăng tool nào -> nút tự ẩn
        rows.append([B("🧰 Share Tool", callback_data="tls")])
    url = cskh_url()
    rows.append([B("🎧 CSKH", url=url) if url else B("🎧 CSKH", callback_data="cskh_none"), B("📮 Góp Ý", callback_data="sg")])
    if adm:
        rows.append([B("🛠 Bảng Admin", callback_data="adm")])
    return text, K(rows)


def deposit_screen(u, ctx=None):
    promos = "\n".join("• " + promo_line(p) for p in active_promos(("dep_pct",)))
    promo_txt = f"🔥 <b>Ưu đãi nạp tiền</b>\n{promos}\n\n" if promos else ""
    g = active_gift(ctx, u["id"], "dep_gift", ("dep_pct",))
    gift_txt = (
        f"🎟 Gifcode <code>{esc(g['code'])}</code>: nạp tặng thêm <b>{g['amount']}%</b> — áp dụng cho đơn nạp tiếp theo\n\n"
        if g
        else ""
    )
    text = (
        f"💰 <b>NẠP TIỀN</b>\n{LINE}\n"
        f"💲 Số dư hiện tại: <b>{money(u['balance'])}</b>\n"
        f"📌 Nạp tối thiểu: <b>{money(MIN_DEPOSIT)}</b>\n\n"
        f"{promo_txt}"
        f"{gift_txt}"
        f"Chọn mức nạp nhanh hoặc nhập số tiền khác 👇"
    )
    rows = []
    quick = [a for a in QUICK_AMOUNTS if MIN_DEPOSIT <= a <= MAX_DEPOSIT] or [MIN_DEPOSIT]  # mức nạp tối thiểu đổi được ở panel
    for i in range(0, len(quick), 3):
        rows.append([B(money(a), callback_data=f"dp:{a}") for a in quick[i : i + 3]])
    rows.append([B("✏️ Nhập số khác", callback_data="dcustom")])
    rows.append([B("🗑 Bỏ gifcode", callback_data="gx:dep")] if g else [B("🎁 Nhập Gifcode", callback_data="gift:dep")])
    rows.append([B("🏠 Trang chủ", callback_data="home")])
    return text, K(rows)


def back_home_kb(extra_rows=None):
    return K((extra_rows or []) + [[B("🏠 Trang chủ", callback_data="home")]])


def buy_screen(u):
    games = games_online()
    if not games:
        text = (
            f"🛒 <b>MUA KEY</b>\n{LINE}\n"
            f"🔧 Hiện tất cả game đang bảo trì / offline.\nVui lòng quay lại sau nhé!"
        )
        return text, back_home_kb()
    kp = active_promos(("key_pct", "key_flat"))
    promo_txt = ("🔥 <b>Ưu đãi mua key</b>\n" + "\n".join("• " + promo_line(p) for p in kp) + "\n\n") if kp else ""
    text = (
        f"🛒 <b>MUA KEY</b>\n{LINE}\n"
        f"💲 Số dư: <b>{money(u['balance'])}</b>\n\n"
        f"{promo_txt}"
        f"Chọn loại key bạn muốn mua 👇"
    )
    ordered = sorted(games, key=is_auto_game)  # key dùng chung mọi game lên trước, Auto cược sau
    rows = [[B(("🤖 " if is_auto_game(g) else "🛒 ") + buy_label(g, games), callback_data=f"g:{g['code']}")] for g in ordered]
    rows.append([B("🏠 Trang chủ", callback_data="home")])
    return text, K(rows)


def game_screen(game):
    pk = db.execute("SELECT * FROM packages WHERE game=? ORDER BY price", (game["code"],)).fetchall()
    lines, rows = [], []
    for p in pk:
        price, promo = key_price(game["code"], p["code"], p["price"])
        shown = f"<s>{money(p['price'])}</s> <b>{money(price)}</b> 🔥{promo_tag(promo)}" if promo else money(price)
        lines.append(f"⏱ <b>{pkg_label(p['code'])}</b> — {shown}")
        tag = f" 🔥{promo_tag(promo)}" if promo else ""
        rows.append([B(f"⏱ {pkg_label(p['code'])} · {money(price)}{tag}", callback_data=f"p:{p['id']}")])
    body = "\n".join(lines) if lines else "<i>Game này chưa có gói nào.</i>"
    title = buy_label(game, games_online() or [game]).upper()
    text = f"{'🤖' if is_auto_game(game) else '🛒'} <b>{esc(title)}</b>\n🎮 <i>{esc(game['name'])}</i>\n{LINE}\n{body}\n\nChọn gói bạn muốn mua 👇"
    rows.append([B("⬅️ Quay lại", callback_data="buy"), B("🏠 Trang chủ", callback_data="home")])
    return text, K(rows)


def confirm_screen(u, p, game, ctx=None):
    price0, promo = key_price(game["code"], p["code"], p["price"])  # giá sau ưu đãi sự kiện
    g = active_gift(ctx, u["id"], "key_gift", ("key_pct", "key_flat"))
    gd = gift_discount(g, price0) if g else 0  # gifcode giảm thêm trên giá đã giảm
    if gd <= 0:
        g = None
    price = price0 - gd
    after = u["balance"] - price
    if promo or g:
        price_txt = f"💵 Giá gốc: <s>{money(p['price'])}</s>\n"
        if promo:
            pct = f" <b>{promo_tag(promo)}</b>" if promo["kind"] == "key_pct" else ""
            price_txt += f"🔥 Ưu đãi{pct}: giảm <b>{money(p['price'] - price0)}</b>\n"
        if g:
            price_txt += f"🎟 Gifcode <code>{esc(g['code'])}</code> <b>{gift_tag(g)}</b>: giảm <b>{money(gd)}</b>\n"
        price_txt += f"💵 Thành tiền: <b>{money(price)}</b>\n"
    else:
        price_txt = f"💵 Giá: <b>{money(price)}</b>\n"
    text = (
        f"🧾 <b>XÁC NHẬN MUA KEY</b>\n{LINE}\n"
        f"🎮 Game: <b>{esc(game['name'])}</b>\n"
        f"⏱ Gói: <b>{pkg_label(p['code'])}</b>\n"
        f"{price_txt}"
        f"💲 Số dư: <b>{money(u['balance'])}</b>\n"
    )
    gift_row = (
        [B("🗑 Bỏ gifcode", callback_data=f"gx:key:{p['id']}")]
        if g
        else [B("🎁 Nhập Gifcode", callback_data=f"gift:p:{p['id']}")]
    )
    if after >= 0:
        text += f"➡️ Sau khi mua: <b>{money(after)}</b>"
        kb = K(
            [
                [B("✅ Xác nhận mua", callback_data=f"pc:{p['id']}:{price}")],
                gift_row,
                [B("⬅️ Quay lại", callback_data=f"g:{game['code']}")],
            ]
        )
    else:
        text += f"\n⚠️ <b>Không đủ số dư</b> — còn thiếu <b>{money(-after)}</b>."
        kb = K(
            [
                [B("💰 Nạp tiền", callback_data="dep")],
                gift_row,
                [B("⬅️ Quay lại", callback_data=f"g:{game['code']}")],
            ]
        )
    return text, kb


HIST_DAYS = (1, 3, 7)
HIST_PER_PAGE = 6


def hist_items(uid, days):
    """Gom giao dịch trong `days` ngày gần nhất: log thành công (nạp / mua key / gifcode) + đơn nạp chờ duyệt / bị từ chối."""
    since = int(time.time()) - days * 86400
    items = []
    for r in db.execute("SELECT * FROM logs WHERE user_id=? AND at>=?", (uid, since)).fetchall():
        items.append((r["at"] or 0, r["id"], "log", r))
    for o in db.execute("SELECT * FROM orders WHERE user_id=? AND status IN ('pending','rejected')", (uid,)).fetchall():
        t = (o["handled_at"] if o["status"] == "rejected" else None) or o["submitted"] or o["created"] or 0
        if t >= since:
            items.append((t, o["id"], "order", o))
    items.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return items


def hist_line(kind, r):
    if kind == "order":
        if r["status"] == "pending":
            t = r["submitted"] or r["created"]
            return f"⏳ <b>{fmt_time(t)}</b> · Nạp tiền <b>đang chờ duyệt</b> · {money(r['amount'])} <i>(đơn #{r['id']})</i>"
        t = r["handled_at"] or r["submitted"] or r["created"]
        return f"❌ <b>{fmt_time(t)}</b> · Nạp tiền <b>thất bại</b> · {money(r['amount'])} <i>(đơn #{r['id']} bị từ chối)</i>"
    t = fmt_time(r["at"])
    if r["kind"] == "deposit":
        bonus = int(r["extra"]) if (r["extra"] or "").isdigit() else 0
        note = f" <i>(gồm {money(bonus)} ưu đãi)</i>" if bonus else ""
        return f"✅ <b>{t}</b> · Nạp tiền <b>thành công</b> <b>+{money(r['amount'])}</b>{note} <i>({esc(r['detail'])})</i>"
    if r["kind"] == "gift_money":
        return f"🎁 <b>{t}</b> · {esc(r['detail'])} <b>+{money(r['amount'])}</b>"
    if r["kind"] == "adj":  # admin chính cộng / trừ tiền
        sign = f"+{money(r['amount'])}" if r["amount"] >= 0 else f"-{money(-r['amount'])}"
        return f"🛠 <b>{t}</b> · {esc(r['detail'])} <b>{sign}</b>"
    # key
    if r["amount"] < 0:
        head = f"🔑 <b>{t}</b> · Mua key <b>{esc(r['detail'])}</b> <b>-{money(-r['amount'])}</b>"
    else:
        head = f"🔑 <b>{t}</b> · Nhận key <b>{esc(r['detail'])}</b> <b>0đ</b>"
    return f"{head}\n      <code>{esc(r['extra'])}</code>"


def history_screen(u, days=1, page=0):
    if days not in HIST_DAYS:
        days = 1
    items = hist_items(u["id"], days)
    total_in = sum(r["amount"] for _, _, k, r in items if k == "log" and r["amount"] > 0)
    total_out = sum(-r["amount"] for _, _, k, r in items if k == "log" and r["amount"] < 0)
    pages = max(1, -(-len(items) // HIST_PER_PAGE))
    page = min(max(page, 0), pages - 1)
    chunk = items[page * HIST_PER_PAGE : (page + 1) * HIST_PER_PAGE]
    body = "\n".join(hist_line(k, r) for _, _, k, r in chunk) if chunk else f"<i>Không có giao dịch nào trong {days} ngày gần nhất.</i>"
    text = (
        f"📜 <b>LỊCH SỬ BIẾN ĐỘNG SỐ DƯ</b>\n{LINE}\n"
        f"📅 Đang xem: <b>{days} ngày gần nhất</b>\n"
        f"💲 Số dư hiện tại: <b>{money(u['balance'])}</b>\n"
        f"➕ Tổng vào: <b>+{money(total_in)}</b>  ·  ➖ Tổng ra: <b>-{money(total_out)}</b>\n"
        f"{LINE}\n{body}\n{LINE}\n"
        f"<i>Trang {page + 1}/{pages} · {len(items)} giao dịch.</i>"
    )
    rows = [[B(("✅ " if d == days else "") + f"{d} ngày", callback_data=f"hist:{d}:0") for d in HIST_DAYS]]
    nav = []
    if page > 0:
        nav.append(B("◀️ Mới hơn", callback_data=f"hist:{days}:{page - 1}"))
    if page < pages - 1:
        nav.append(B("Cũ hơn ▶️", callback_data=f"hist:{days}:{page + 1}"))
    if nav:
        rows.append(nav)
    return text, back_home_kb(rows)


def promo_screen():
    keys = active_promos(("key_pct", "key_flat"))
    deps = active_promos(("dep_pct",))
    if not keys and not deps:
        body = "<i>Hiện chưa có chương trình ưu đãi nào. Quay lại sau nhé!</i>"
    else:
        parts = []
        if keys:
            parts.append("🛒 <b>GIẢM GIÁ KEY</b>\n" + "\n".join("• " + promo_line(p) for p in keys))
        if deps:
            parts.append("💰 <b>ƯU ĐÃI NẠP TIỀN</b>\n" + "\n".join("• " + promo_line(p) for p in deps))
        body = "\n\n".join(parts)
    text = (
        f"🔥 <b>ƯU ĐÃI</b>\n{LINE}\n{body}\n{LINE}\n"
        f"<i>Ưu đãi tự động áp dụng khi mua key / nạp tiền.\n"
        f"Nhiều ưu đãi trùng nhau sẽ lấy mức có lợi nhất cho bạn.</i>"
    )
    kb = K(
        [
            [B("🛒 Mua Key", callback_data="buy"), B("💰 Nạp Tiền", callback_data="dep")],
            [B("🏠 Trang chủ", callback_data="home")],
        ]
    )
    return text, kb


PROMPTS = {}


def build_prompts():
    """Dựng lại các lời nhắc nhập liệu (có số nạp tối thiểu — đổi được từ panel nên dựng lại mỗi lần cấu hình đổi)."""
    PROMPTS.clear()
    PROMPTS.update(
        {
            "amount": (
                f"✏️ <b>NHẬP SỐ TIỀN</b>\n{LINE}\n"
                f"Gõ số tiền muốn nạp rồi gửi vào đây (tối thiểu <b>{money(MIN_DEPOSIT)}</b>).\n"
                f"Ví dụ: <code>50000</code> hoặc <code>50k</code>"
            ),
            "gift": (
                f"🎁 <b>NHẬP GIFCODE</b>\n{LINE}\n"
                f"Gõ mã gifcode của bạn rồi gửi vào đây.\n"
                f"Gifcode có thể là: <b>tiền</b> / <b>key</b> / <b>tặng thêm % khi nạp</b> / <b>giảm giá key</b>."
            ),
            "rst_key": (
                f"🔄 <b>RESET THIẾT BỊ KEY</b>\n{LINE}\n"
                f"Đổi máy / mất thiết bị? Dán <b>key game</b> của bạn vào đây.\n"
                f"Bot sẽ <b>tự kiểm tra key có trong hệ thống không</b> — nếu có sẽ báo <b>“Tìm thấy key”</b> "
                f"và hỏi bạn xác nhận trước khi gỡ thiết bị cũ.\n\n"
                f"<i>Tin nhắn chứa key sẽ được xóa ngay sau khi bạn gửi.</i>"
            ),
            "fb_photo": (
                f"💬 <b>GỬI FEEDBACK</b>\n{LINE}\n"
                f"📸 Gửi tối đa <b>{FB_PHOTOS_MAX} ảnh</b> (chọn nhiều ảnh cùng lúc hoặc gửi từng ảnh; ảnh thường hay <b>file</b> .jpg/.png đều được).\n"
                f"✍️ Viết nội dung ở phần <b>chú thích</b> của ảnh (tối đa {FB_MAX} ký tự), hoặc gửi ảnh xong rồi gõ nội dung.\n\n"
                f"<i>Ví dụ: ảnh key dùng được + “Key ngon, hỗ trợ nhiệt tình!”</i>"
            ),
            "fb_text": (
                f"💬 <b>GỬI FEEDBACK</b>\n{LINE}\n"
                f"✅ Đã nhận <b>{{n}}</b> ảnh (tối đa {FB_PHOTOS_MAX}).\n"
                f"📸 Muốn thêm ảnh thì cứ gửi tiếp.\n"
                f"✍️ Xong thì gõ <b>nội dung feedback</b> rồi gửi vào đây (tối đa {FB_MAX} ký tự)."
            ),
            "tool_file": (
                f"📤 <b>THÊM SHARE TOOL</b>\n{LINE}\n"
                f"📎 Gửi file <b>.html</b> của tool vào đây (gửi dạng <b>File / Document</b>).\n"
                f"Bot sẽ <b>tự đọc logic</b> trong file (ô nhập, nút bấm, thuật toán tính / dự đoán) rồi cho khách "
                f"<b>dùng trực tiếp trong bot</b> — khách không cần tải file về.\n"
                f"<i>File khác (.zip .rar .py .exe .apk ...) vẫn được: khách sẽ nhận file để tải về như cũ.</i>\n\n"
                f"<i>Bước tiếp theo bạn sẽ đặt <b>tên</b> cho tool.</i>"
            ),
            "tool_name": (
                f"📤 <b>THÊM SHARE TOOL</b>\n{LINE}\n"
                f"✅ Đã nhận file.\n"
                f"✍️ Gõ <b>tên tool</b> rồi gửi vào đây (tối đa {TOOL_NAME_MAX} ký tự). "
                f"Tên này hiện cho khách khi họ bấm vào Share Tool.\n"
                f"<i>Muốn đổi file thì cứ gửi file khác.</i>"
            ),
            "tool_upd": (
                f"🔄 <b>CẬP NHẬT FILE TOOL</b>\n{LINE}\n"
                f"📎 Gửi file <b>.html</b> mới vào đây (gửi dạng <b>File / Document</b>).\n"
                f"Giữ nguyên tên tool và thống kê lượt dùng; bot đọc lại logic từ file mới."
            ),
            "tool_ren": (
                f"✏️ <b>ĐỔI TÊN TOOL</b>\n{LINE}\n"
                f"✍️ Gõ <b>tên mới</b> rồi gửi vào đây (tối đa {TOOL_NAME_MAX} ký tự)."
            ),
            "cm_find": (
                f"🔎 <b>TÌM KHÁCH</b>\n{LINE}\n"
                f"Gõ <b>ID</b>, <b>@username</b> hoặc một phần <b>tên</b> của khách rồi gửi vào đây."
            ),
            "cm_add": (
                f"➕ <b>CỘNG TIỀN CHO KHÁCH</b>\n{LINE}\n"
                f"Gõ số tiền muốn cộng rồi gửi vào đây. Ví dụ: <code>50000</code> hoặc <code>50k</code>"
            ),
            "cm_sub": (
                f"➖ <b>TRỪ TIỀN CỦA KHÁCH</b>\n{LINE}\n"
                f"Gõ số tiền muốn trừ rồi gửi vào đây. Ví dụ: <code>50000</code> hoặc <code>50k</code>"
            ),
            "sg_text": (
                f"📮 <b>GỬI GÓP Ý</b>\n{LINE}\n"
                f"✍️ Gõ nội dung góp ý rồi gửi vào đây (tối đa {SG_MAX} ký tự).\n"
                f"Góp ý được gửi <b>riêng cho admin</b>, không đăng công khai.\n\n"
                f"<i>Ví dụ: muốn thêm game, báo lỗi, góp ý về giá / giao diện / hỗ trợ...</i>"
            ),
            "sg_reply": (
                f"✉️ <b>TRẢ LỜI GÓP Ý</b>\n{LINE}\n"
                f"✍️ Gõ nội dung trả lời rồi gửi vào đây (chữ thuần, tối đa {SG_REPLY_MAX} ký tự).\n"
                f"Tin này chỉ gửi <b>riêng cho khách đã góp ý</b>, không ai khác nhận được. "
                f"Bạn sẽ xem trước và xác nhận trước khi gửi."
            ),
            "bc": (
                f"📢 <b>THÔNG BÁO TOÀN BOT</b>\n{LINE}\n"
                f"✍️ Gõ nội dung thông báo rồi gửi vào đây (chữ thuần, tối đa {BC_MAX} ký tự).\n"
                f"📸 Muốn <b>kèm ảnh</b>: gửi tối đa <b>{FB_PHOTOS_MAX} ảnh</b> (chọn nhiều ảnh cùng lúc hoặc gửi từng ảnh; "
                f"ảnh thường hay <b>file</b> .jpg/.png đều được). Viết nội dung ở phần <b>chú thích</b> của ảnh, "
                f"hoặc gửi ảnh xong rồi gõ nội dung.\n\n"
                f"Bot sẽ cho bạn xem trước và xin xác nhận trước khi gửi tới <b>tất cả khách</b> "
                f"(có thể chọn gửi toàn bot <b>và đăng lên box</b> cùng lúc)."
            ),
            "bc_text": (
                f"📢 <b>THÔNG BÁO TOÀN BOT</b>\n{LINE}\n"
                f"✅ Đã nhận <b>{{n}}</b> ảnh (tối đa {FB_PHOTOS_MAX}).\n"
                f"📸 Muốn thêm ảnh thì cứ gửi tiếp.\n"
                f"✍️ Xong thì gõ <b>nội dung thông báo</b> rồi gửi vào đây (tối đa {BC_MAX} ký tự), "
                f"hoặc bấm <b>Gửi chỉ ảnh</b> nếu không cần chữ."
            ),
        }
    )


BC_MAX = 3500  # độ dài tối đa 1 thông báo (khớp giới hạn của sunviw)
build_prompts()
PROMPT_BACK = {"rst_key": "home", "amount": "dep", "gift": "dep", "fb_photo": "fb", "fb_text": "home", "sg_text": "home", "sg_reply": "adm:mail", "bc": "adm", "bc_text": "adm", "cm_find": "adm:cm", "cm_add": "adm:cm", "cm_sub": "adm:cm", "tool_file": "adm:sh:0", "tool_name": "adm:sh:0", "tool_ren": "adm:sh:0", "tool_upd": "adm:sh:0", "tool_in": "tls"}

# ============================== GỬI / SỬA TIN NHẮN ==============================


async def safe_delete(msg):
    try:
        await msg.delete()
    except TelegramError:
        pass


async def delete_by_id(bot, chat_id, msg_id):
    try:
        await bot.delete_message(chat_id, msg_id)
    except TelegramError:
        pass


async def show(q, ctx, text, kb=None):
    """Thay thế nội dung tin nhắn hiện tại (sửa tại chỗ, không gửi tin mới).
    Riêng tin nhắn ảnh (QR) không sửa thành chữ được -> xóa rồi gửi tin mới."""
    msg = q.message
    if getattr(msg, "photo", None) or getattr(msg, "document", None):  # tin ảnh (QR) / tin file (Share Tool)
        await safe_delete(msg)
        return await ctx.bot.send_message(msg.chat_id, text, reply_markup=kb)
    try:
        return await q.edit_message_text(text, reply_markup=kb)
    except BadRequest as e:
        if "not modified" in str(e).lower():
            return msg
        raise


async def edit_or_send(bot, chat_id, msg_id, text, kb=None):
    """Sửa tin nhắn theo id; nếu không sửa được (đã bị xóa...) thì gửi tin mới."""
    if msg_id:
        try:
            return await bot.edit_message_text(text, chat_id=chat_id, message_id=msg_id, reply_markup=kb)
        except BadRequest as e:
            if "not modified" in str(e).lower():
                return None
        except TelegramError:
            pass
    return await bot.send_message(chat_id, text, reply_markup=kb)


async def notify_admins(bot, text, kb=None, perm="deposit"):
    """Gửi cho mọi admin CÓ QUYỀN `perm` (admin chính + admin phụ được cấp quyền đó)."""
    sent = 0
    for aid in admins_with(perm):
        try:
            await bot.send_message(aid, text, reply_markup=kb)
            sent += 1
        except TelegramError as e:
            log.warning("Không gửi được cho admin %s: %s", aid, e)
    return sent


async def notify_admins_order(bot, oid, text, kb=None, perm="deposit"):
    """Gửi thẻ duyệt đơn nạp cho mọi admin có quyền + GHI NHỚ id tin của từng admin
    để khi 1 admin duyệt / từ chối thì xóa tin ở TẤT CẢ admin (khỏi duyệt nhầm / duyệt trùng)."""
    sent = 0
    for aid in admins_with(perm):
        try:
            m = await bot.send_message(aid, text, reply_markup=kb)
        except TelegramError as e:
            log.warning("Không gửi được cho admin %s: %s", aid, e)
            continue
        sent += 1
        db.execute("INSERT OR IGNORE INTO order_msgs(order_id,chat_id,msg_id) VALUES(?,?,?)", (oid, aid, m.message_id))
    return sent


async def clear_order_msgs(bot, oid, also=None):
    """Xóa tin duyệt đơn #oid ở mọi admin (kể cả người vừa bấm). also=(chat_id, msg_id): tin cần xóa thêm
    (đơn gửi từ trước khi có sổ ghi nhớ). Tin quá cũ không xóa được -> gỡ nút để không bấm nhầm."""
    targets = {(r["chat_id"], r["msg_id"]) for r in db.execute("SELECT chat_id,msg_id FROM order_msgs WHERE order_id=?", (oid,))}
    if also:
        targets.add(tuple(also))
    db.execute("DELETE FROM order_msgs WHERE order_id=?", (oid,))
    await drop_admin_msgs(bot, targets)


async def clear_fb_msgs(bot, fid, also=None):
    """Xóa tin yêu cầu duyệt feedback #fid (cả album ảnh + thẻ có nút) ở mọi admin. also như clear_order_msgs."""
    targets = {(r["chat_id"], r["msg_id"]) for r in db.execute("SELECT chat_id,msg_id FROM fb_msgs WHERE fb_id=?", (fid,))}
    if also:
        targets.add(tuple(also))
    db.execute("DELETE FROM fb_msgs WHERE fb_id=?", (fid,))
    await drop_admin_msgs(bot, targets)


async def drop_admin_msgs(bot, targets):
    """Xóa các tin duyệt (chat_id, msg_id). Không xóa được (tin quá cũ) -> gỡ nút."""

    async def one(chat_id, msg_id):
        try:
            await bot.delete_message(chat_id, msg_id)
        except TelegramError:
            try:
                await bot.edit_message_reply_markup(chat_id, msg_id, reply_markup=None)
            except TelegramError:
                pass

    await asyncio.gather(*(one(c, m) for c, m in targets))


# ============================== NẠP TIỀN ==============================


_qr_best = [0]  # nguồn QR chạy tốt gần nhất -> lần sau thử trước


def qr_urls(amount, code):
    """Các nguồn tạo QR ĐỘNG (số tiền + nội dung CK nằm sẵn trong mã) — thử lần lượt tới khi có nguồn chạy."""
    qt = lambda v: urllib.parse.quote(str(v), safe="")  # noqa: E731
    f = {"acc": qt(BANK_ACCOUNT), "bank": qt(BANK_CODE), "amount": int(amount), "des": qt(code), "holder": qt(BANK_OWNER)}
    urls = []
    if QR_URL_TEMPLATE:
        try:
            urls.append(QR_URL_TEMPLATE.format(**f))
        except (KeyError, IndexError, ValueError):
            log.warning("QR_URL_TEMPLATE sai định dạng (chỉ dùng {acc} {bank} {amount} {des} {holder})")
    urls += [
        "https://img.vietqr.io/image/{bank}-{acc}-compact2.png?amount={amount}&addInfo={des}&accountName={holder}".format(**f),
        "https://vietqr.app/img?acc={acc}&bank={bank}&amount={amount}&des={des}&holder={holder}".format(**f),
        "https://qr.sepay.vn/img?acc={acc}&bank={bank}&amount={amount}&des={des}".format(**f),
    ]
    return urls


def _fetch_img(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (KeyShopBot)"})
    with urllib.request.urlopen(req, timeout=6) as r:
        ctype = (r.headers.get("Content-Type") or "").lower()
        data = r.read(3_000_000)
    if not ctype.startswith("image/") or len(data) < 500:
        raise ValueError("không phải ảnh QR")
    return data


async def send_qr(bot, chat_id, amount, code, cap, kb):
    """Gửi ảnh QR động. Tải ảnh về rồi gửi file (chắc ăn hơn để Telegram tự tải link); lỗi thì thử link trực tiếp / nguồn kế.
    Không nguồn nào chạy -> None (nơi gọi dùng QR tĩnh)."""
    urls = qr_urls(amount, code)
    first = _qr_best[0] if _qr_best[0] < len(urls) else 0
    loop = asyncio.get_running_loop()
    for url in urls[first:] + urls[:first]:
        data = None
        try:
            data = await loop.run_in_executor(None, _fetch_img, url)
        except Exception as e:  # noqa: BLE001
            log.warning("Tải QR lỗi (%s): %s", url.split("?")[0], e)
        try:
            msg = await bot.send_photo(chat_id, data if data else url, caption=cap, reply_markup=kb)
        except TelegramError as e:
            log.warning("Gửi QR động lỗi (%s): %s", url.split("?")[0], e)
            continue
        _qr_best[0] = urls.index(url)
        return msg
    return None


async def open_qr(bot, chat_id, uid, amount, gift=None):
    """Tạo đơn + gửi QR chuyển khoản kèm nút 'Tôi đã chuyển khoản' / 'Hủy'.
    gift = gifcode 'nạp tặng thêm %' khách đang dùng (nếu có). Bonus = ưu đãi sự kiện + gifcode, chốt ngay lúc tạo đơn."""
    promo_b, _ = dep_bonus(amount)
    gift_b, g = 0, None
    with tx() as c:
        expire_gift_orders(c)
        release_waiting(c, uid)  # hủy đơn cũ chưa thanh toán (và trả lượt gifcode của đơn đó)
        if gift:
            g, _bad = gift_lookup(gift, uid, c)
            if g and g["kind"] == "dep_pct":
                gift_b = amount * g["amount"] // 100
                gift_take(c, g, uid)  # giữ lượt; hủy / từ chối đơn sẽ trả lại
            else:
                g = None
        bonus = promo_b + gift_b
        oid = c.execute(
            "INSERT INTO orders(user_id,amount,status,created,bonus,gift) VALUES(?,?,?,?,?,?)",
            (uid, amount, "waiting_pay", int(time.time()), bonus, g["code"] if g else None),
        ).lastrowid
        code = f"NAP{oid}"
        c.execute("UPDATE orders SET code=? WHERE id=?", (code, oid))

    bonus_txt = ""
    if promo_b:
        bonus_txt += f"🎁 Ưu đãi sự kiện: <b>+{money(promo_b)}</b>\n"
    if g:
        bonus_txt += f"🎟 Gifcode <code>{esc(g['code'])}</code> (+{g['amount']}%): <b>+{money(gift_b)}</b>\n"
    elif gift:
        bonus_txt += "⚠️ Gifcode không còn hiệu lực nên không được áp dụng.\n"
    if bonus:
        bonus_txt += f"➡️ Tổng bạn nhận: <b>{money(amount + bonus)}</b>\n"
    if g:
        bonus_txt += f"<i>⏱ Gifcode được giữ {GIFT_HOLD // 60} phút — hãy chuyển khoản trong thời gian này.</i>\n" if bank_ready() else f"<i>⏱ Gifcode được giữ {GIFT_HOLD // 60} phút — hãy chuyển khoản &amp; bấm xác nhận trong thời gian này.</i>\n"
    head = (
        f"💳 <b>NẠP TIỀN — ĐƠN #{oid}</b>\n{LINE}\n"
        f"🏦 Ngân hàng: <b>{esc(BANK_NAME)}</b>\n"
        f"👤 Chủ TK: <b>{esc(BANK_OWNER)}</b>\n"
        f"🔢 STK: <code>{esc(BANK_ACCOUNT)}</code>\n"
        f"💵 Số tiền: <b>{money(amount)}</b>\n"
        f"{bonus_txt}"
        f"📝 Nội dung CK: <code>{code}</code>\n{LINE}\n"
    )
    PAY_TAIL = (
        "⚡ Tiền được <b>cộng TỰ ĐỘNG</b> ngay khi ngân hàng báo có (thường dưới 1 phút). Chuyển xong có thể bấm <b>Kiểm tra giao dịch</b>."
        if bank_ready()
        else "Chuyển xong bấm <b>Tôi đã chuyển khoản</b>."
    )
    cap_dyn = (
        head
        + "📲 Quét mã QR bằng app ngân hàng — <b>số tiền &amp; nội dung CK đã tự điền sẵn</b>, bạn chỉ cần xác nhận chuyển. "
        + PAY_TAIL + "\n<i>⚠️ Không sửa số tiền / nội dung CK.</i>"
    )
    cap_static = (
        head
        + "📲 Quét mã QR, nhập <b>đúng số tiền</b> &amp; <b>nội dung CK</b> như trên. "
        + PAY_TAIL
    )
    kb = K(
        [
            [B("🔄 Kiểm tra giao dịch" if bank_ready() else "✅ Tôi đã chuyển khoản", callback_data=f"paid:{oid}")],
            [B("❌ Hủy đơn", callback_data=f"cancel:{oid}")],
        ]
    )

    msg = None
    if USE_DYNAMIC_QR:
        msg = await send_qr(bot, chat_id, amount, code, cap_dyn, kb)
        if msg is None:
            log.warning("Mọi nguồn QR động đều lỗi (đơn #%s) -> dùng QR tĩnh", oid)
    if msg is None and os.path.exists(QR_FILE):
        try:
            with open(QR_FILE, "rb") as f:
                msg = await bot.send_photo(chat_id, f, caption=cap_static, reply_markup=kb)
        except TelegramError as e:
            log.warning("Gửi ảnh QR lỗi: %s", e)
    if msg is None:
        msg = await bot.send_message(chat_id, cap_static, reply_markup=kb)
    db.execute("UPDATE orders SET msg_id=? WHERE id=?", (msg.message_id, oid))
    return oid


def submit_order(uid, oid):
    with tx() as c:
        n = c.execute(
            "UPDATE orders SET status='pending', submitted=? WHERE id=? AND user_id=? AND status='waiting_pay'",
            (int(time.time()), oid, uid),
        ).rowcount
        if not n:
            return None
        return c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()


def decide_order(oid, approve, admin_id):
    with tx() as c:
        o = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not o or o["status"] != "pending":
            return None
        now = int(time.time())
        if approve:
            bonus = o["bonus"] or 0  # tiền tặng thêm (ưu đãi nạp): cộng vào số dư nhưng không tính vào "Tổng nạp"
            c.execute("UPDATE orders SET status='approved',handled_by=?,handled_at=? WHERE id=?", (admin_id, now, oid))
            c.execute(
                "UPDATE users SET balance=balance+?, total_deposit=total_deposit+? WHERE id=?",
                (o["amount"] + bonus, o["amount"], o["user_id"]),
            )
            add_log(c, o["user_id"], "deposit", f"Đơn #{oid}", str(bonus) if bonus else "", o["amount"] + bonus)
        else:
            c.execute("UPDATE orders SET status='rejected',handled_by=?,handled_at=? WHERE id=?", (admin_id, now, oid))
            if o["gift"]:
                gift_release(c, o["gift"], o["user_id"])  # đơn bị từ chối -> trả lại lượt gifcode cho khách
        return c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()


# ============================== TỰ ĐỘNG DUYỆT NẠP (API NGÂN HÀNG) ==============================
# Cách chạy: job nền dò lịch sử giao dịch -> giao dịch TIỀN VÀO có nội dung chứa NAP<mã đơn> + ĐÚNG số tiền của đơn
# -> cộng tiền ngay, báo khách, đăng box. Mỗi giao dịch chỉ được xử lý 1 LẦN (bảng bank_tx, khóa theo mã giao dịch).
# Lệch số tiền / đơn đã bị từ chối  -> KHÔNG cộng, báo admin xử lý tay.

NAP_RE = re.compile(r"NAP\s*[-_.]?\s*(\d{1,9})", re.I)
_bank_lock = None
_bank_last_check = {}
_bank_state = {"ok": None, "err": "", "fails": 0, "alerted": False}


def bank_ready():
    return bool(BANK_API_TOKEN and BANK_API_URL)


def _num(v):
    s = str(v if v is not None else "").strip().replace(" ", "")
    if not s:
        return 0
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", s):  # 30.000 kiểu VN
        s = s.replace(".", "")
    s = s.replace(",", "")
    try:
        return int(float(s))
    except ValueError:
        return 0


def _find_list(o, depth=0):
    """Tìm danh sách giao dịch trong JSON (TranList / transactions / data ...)."""
    if isinstance(o, list):
        return o
    if isinstance(o, dict) and depth < 3:
        for k in ("TranList", "tranList", "transactions", "data", "result", "items", "list", "history"):
            if k in o:
                r = _find_list(o[k], depth + 1)
                if r is not None:
                    return r
        for v in o.values():
            if isinstance(v, (list, dict)):
                r = _find_list(v, depth + 1)
                if r is not None:
                    return r
    return None


def _tx_time(t):
    for k in ("transactionDate", "postingDate", "transaction_date", "transactionTime", "time", "date"):
        s = str(t.get(k) or "").strip()
        for fmt in ("%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y"):
            try:
                return datetime.strptime(s[:19], fmt).replace(tzinfo=VN).timestamp()
            except ValueError:
                pass
    return None


def _parse_tx(t):
    """1 dòng lịch sử -> {id, amount, desc, ts} nếu là giao dịch TIỀN VÀO, ngược lại None."""
    if not isinstance(t, dict):
        return None
    credit = _num(t.get("creditAmount")) or _num(t.get("amountIn")) or _num(t.get("amount_in"))
    if not credit:
        typ = str(t.get("type") or t.get("transfer_type") or t.get("transferType") or "").strip().upper()
        if typ in ("IN", "CREDIT", "C"):
            credit = _num(t.get("amount") or t.get("transferAmount"))
    if credit <= 0:
        return None
    desc = " ".join(
        str(t.get(k) or "")
        for k in ("description", "content", "transaction_content", "transactionContent", "addDescription", "remark", "memo")
    ).strip()
    ref = ""
    for k in ("refNo", "tranId", "transactionID", "transactionId", "transaction_id", "reference_number", "referenceCode", "id"):
        if t.get(k):
            ref = str(t[k])
            break
    ts = _tx_time(t)
    if not ref:
        ref = hashlib.sha1(f"{ts}|{credit}|{desc}".encode()).hexdigest()[:20]
    return {"id": f"{ref}|{credit}", "amount": credit, "desc": desc, "ts": ts}


def _bank_fetch_sync():
    """Gọi API ngân hàng -> list dict giao dịch. Không bao giờ log URL (có token)."""
    tok = BANK_API_TOKEN
    fill = lambda s: s.replace("{token}", urllib.parse.quote(tok, safe="")).replace(  # noqa: E731
        "{acc}", urllib.parse.quote(BANK_ACCOUNT, safe="")
    )
    headers = {"User-Agent": "Mozilla/5.0 (KeyShopBot)", "Accept": "application/json"}
    if BANK_API_HEADER and ":" in BANK_API_HEADER:
        hk, hv = BANK_API_HEADER.split(":", 1)
        headers[hk.strip()] = hv.strip().replace("{token}", tok).replace("{acc}", BANK_ACCOUNT)
    body = None
    if BANK_API_METHOD == "POST":
        body = (BANK_API_BODY.replace("{token}", tok).replace("{acc}", BANK_ACCOUNT)).encode()
        headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(fill(BANK_API_URL), data=body, headers=headers, method=BANK_API_METHOD)
    with urllib.request.urlopen(req, timeout=8) as r:
        raw = r.read(5_000_000).decode("utf-8", "replace")
    try:
        data = json.loads(raw)
    except ValueError:
        raise ValueError("phản hồi không phải JSON: " + raw[:120].replace(tok, "***"))
    rows = _find_list(data)
    if rows is None:
        raise ValueError("không thấy danh sách giao dịch trong phản hồi: " + raw[:160].replace(tok, "***"))
    return rows


def bank_apply(t):
    """Áp 1 giao dịch tiền vào lên đơn nạp. -> (kind, order, lý do)
    kind: credited (đã cộng) | mismatch (cần admin) | dup (đã xử lý rồi) | nomatch (không phải đơn nạp của bot)."""
    now = int(time.time())
    with tx() as c:
        if c.execute("SELECT 1 FROM bank_tx WHERE tx_id=?", (t["id"],)).fetchone():
            return "dup", None, ""

        def rec(status, oid=None):
            c.execute(
                "INSERT INTO bank_tx(tx_id,order_id,amount,descr,status,at) VALUES(?,?,?,?,?,?)",
                (t["id"], oid, t["amount"], t["desc"][:200], status, now),
            )

        m = NAP_RE.search(t["desc"])
        o = None
        if m:
            oid = int(m.group(1))
            o = c.execute("SELECT * FROM orders WHERE id=? AND code=?", (oid, f"NAP{oid}")).fetchone()
        if not o:
            rec("ignored")
            return "nomatch", None, ""
        if o["status"] == "approved":  # đơn đã được cộng (duyệt tay cũ / giao dịch cũ) -> chỉ ghi sổ
            rec("dup_order", o["id"])
            log.info("Giao dịch %s trùng đơn #%s đã cộng trước đó -> bỏ qua", t["id"], o["id"])
            return "dup", o, ""
        if o["status"] == "rejected":
            rec("mismatch", o["id"])
            return "mismatch", o, "đơn này admin đã TỪ CHỐI trước đó"
        if t["amount"] != o["amount"]:
            rec("mismatch", o["id"])
            return "mismatch", o, f"khách chuyển {money(t['amount'])} nhưng đơn là {money(o['amount'])}"
        bonus = o["bonus"] or 0
        if o["status"] == "canceled":  # khách chuyển sau khi đơn bị hủy / hết hạn giữ gifcode -> cộng tiền gốc, bỏ tiền tặng
            bonus = 0
        elif o["status"] not in ("waiting_pay", "pending"):
            rec("ignored", o["id"])
            return "nomatch", None, ""
        c.execute("UPDATE orders SET status='approved', bonus=?, handled_by=0, handled_at=? WHERE id=?", (bonus, now, o["id"]))
        c.execute(
            "UPDATE users SET balance=balance+?, total_deposit=total_deposit+? WHERE id=?",
            (o["amount"] + bonus, o["amount"], o["user_id"]),
        )
        add_log(c, o["user_id"], "deposit", f"Đơn #{o['id']}", str(bonus) if bonus else "", o["amount"] + bonus)
        rec("credited", o["id"])
        return "credited", c.execute("SELECT * FROM orders WHERE id=?", (o["id"],)).fetchone(), ""


async def _after_credit(app, o):
    bot = app.bot
    await clear_order_msgs(bot, o["id"])  # gỡ thẻ duyệt tay ở admin (nếu đơn đã lỡ gửi)
    if o["msg_id"]:
        await delete_by_id(bot, o["user_id"], o["msg_id"])  # xóa tin QR / tin chờ của khách
    try:
        await notify_user_order(bot, o)
    except TelegramError as e:  # khách chặn bot...: đã cộng tiền, chỉ không báo được
        log.warning("Không báo được kết quả đơn #%s cho khách: %s", o["id"], e)
    buyer = reload_user(o["user_id"])
    app.create_task(post_box(bot, deposit_box_text(buyer["name"] if buyer else "", o["amount"], o["bonus"] or 0)))
    log.info("✅ AUTO nạp đơn #%s · khách %s · +%s", o["id"], o["user_id"], o["amount"] + (o["bonus"] or 0))


async def _alert_mismatch(app, o, t, why):
    u = reload_user(o["user_id"])
    text = (
        f"⚠️ <b>GIAO DỊCH NẠP CẦN XỬ LÝ TAY</b>\n{LINE}\n"
        f"📝 Nội dung: <code>{esc(t['desc'][:120])}</code>\n"
        f"💵 Tiền vào: <b>{money(t['amount'])}</b>\n"
        f"🧾 Đơn <b>#{o['id']}</b> · khách <code>{o['user_id']}</code> ({esc(u['name'] if u else '?')})\n"
        f"❗ Lý do không tự cộng: {esc(why)}\n"
        f"<i>Bot đã KHÔNG cộng tiền cho giao dịch này.</i>"
    )
    await notify_admins(app.bot, text)


async def bank_poll(app):
    """Dò API ngân hàng 1 lần -> số đơn vừa được cộng tự động."""
    global _bank_lock
    if not bank_ready():
        return 0
    if _bank_lock is None:
        _bank_lock = asyncio.Lock()
    async with _bank_lock:
        try:
            rows = await asyncio.get_running_loop().run_in_executor(None, _bank_fetch_sync)
        except Exception as e:  # noqa: BLE001
            _bank_state.update(ok=False, err=str(e)[:200], fails=_bank_state["fails"] + 1)
            log.warning("Gọi API ngân hàng lỗi: %s", str(e)[:200])
            if _bank_state["fails"] >= 8 and not _bank_state["alerted"]:  # lỗi liên tục -> báo admin chính 1 lần
                _bank_state["alerted"] = True
                for aid in ADMIN_IDS[:1]:
                    try:
                        await app.bot.send_message(
                            aid,
                            "⚠️ <b>Bot không gọi được API ngân hàng</b> — nạp tiền tự động đang TẠM DỪNG.\n"
                            f"Lỗi: <code>{esc(_bank_state['err'])}</code>\nKiểm tra BANK_API_URL / BANK_API_TOKEN (gõ /bank để thử).",
                        )
                    except TelegramError:
                        pass
            return 0
        _bank_state.update(ok=True, err="", fails=0, alerted=False)
        done = 0
        for raw in reversed(rows):  # cũ -> mới
            t = _parse_tx(raw)
            if not t or (t["ts"] and time.time() - t["ts"] > BANK_MAX_AGE):
                continue
            try:
                kind, o, why = bank_apply(t)
                if kind == "credited":
                    done += 1
                    await _after_credit(app, o)
                elif kind == "mismatch":
                    await _alert_mismatch(app, o, t, why)
            except Exception:  # noqa: BLE001 — 1 giao dịch lỗi không được làm hỏng cả lượt dò
                log.exception("Lỗi xử lý giao dịch ngân hàng %s", t["id"])
        return done


def _bank_need_poll():
    """Chỉ dò khi có đơn đang chờ tiền (tiết kiệm lượt gọi API)."""
    now = int(time.time())
    r = db.execute(
        "SELECT 1 FROM orders WHERE (status IN ('waiting_pay','pending') AND created>?) OR created>? LIMIT 1",
        (now - 86400, now - 1800),
    ).fetchone()
    return bool(r)


async def bank_loop(app):
    first = True
    while True:
        try:
            if first or _bank_need_poll():
                await bank_poll(app)
                first = False
            await asyncio.sleep(BANK_POLL_SEC)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Lỗi job dò ngân hàng")
            await asyncio.sleep(BANK_POLL_SEC)


async def cmd_bank(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """/bank — (admin chính) thử gọi API ngân hàng, xem bot đọc được những giao dịch nào."""
    if not update.effective_user or not is_main(update.effective_user.id):
        return
    if not bank_ready():
        await update.message.reply_text("⚠️ Chưa cấu hình <code>BANK_API_URL</code> / <code>BANK_API_TOKEN</code> trong config.env → đang duyệt tay.")
        return
    try:
        rows = await asyncio.get_running_loop().run_in_executor(None, _bank_fetch_sync)
    except Exception as e:  # noqa: BLE001
        await update.message.reply_text(f"❌ Lỗi gọi API ngân hàng:\n<code>{esc(str(e)[:300])}</code>")
        return
    ins = [t for t in (_parse_tx(r) for r in rows) if t]
    lines = [f"• <b>+{money(t['amount'])}</b> · {esc(t['desc'][:60])}" for t in ins[:5]] or ["(chưa có giao dịch tiền vào)"]
    await update.message.reply_text(
        f"✅ <b>API ngân hàng OK</b>\n{LINE}\nĐọc được {len(rows)} giao dịch, {len(ins)} giao dịch tiền vào. Gần nhất:\n"
        + "\n".join(lines)
        + f"\n{LINE}\nDò mỗi {BANK_POLL_SEC}s khi có đơn chờ."
    )


def order_card(o):
    u = reload_user(o["user_id"])
    uname = f" (@{esc(u['username'])})" if u and u["username"] else ""
    bonus_txt = (
        f"🎁 Ưu đãi tặng thêm: <b>+{money(o['bonus'])}</b> (khách nhận <b>{money(o['amount'] + o['bonus'])}</b>)\n"
        if o["bonus"]
        else ""
    )
    gift_txt = f"🎟 Gifcode: <code>{esc(o['gift'])}</code>\n" if o["gift"] else ""
    return (
        f"🔔 <b>ĐƠN NẠP TIỀN #{o['id']}</b>\n{LINE}\n"
        f"👤 Khách: <b>{esc(u['name'] if u else '?')}</b>{uname}\n"
        f"🆔 ID: <code>{o['user_id']}</code>\n"
        f"💵 Số tiền: <b>{money(o['amount'])}</b>\n"
        f"{bonus_txt}"
        f"📝 Nội dung CK: <code>{esc(o['code'])}</code>\n"
        f"{gift_txt}"
        f"🕐 Gửi lúc: {fmt_time(o['submitted'] or o['created'])}"
    )


def order_kb(oid):
    return K([[B("✅ Duyệt", callback_data=f"ad:ok:{oid}"), B("❌ Từ chối", callback_data=f"ad:no:{oid}")]])


async def notify_user_order(bot, o):
    u = reload_user(o["user_id"])
    if o["status"] == "approved":
        bonus = o["bonus"] or 0
        bonus_txt = f"🎁 Ưu đãi tặng thêm: <b>+{money(bonus)}</b>\n" if bonus else ""
        text = (
            f"✅ <b>NẠP TIỀN THÀNH CÔNG</b>\n{LINE}\n"
            f"➕ Số tiền nạp: <b>{money(o['amount'])}</b>\n"
            f"{bonus_txt}"
            f"✅ Thực nhận: <b>+{money(o['amount'] + bonus)}</b>\n"
            f"💲 Số dư mới: <b>{money(u['balance'])}</b>\n\n🎉 Cảm ơn bạn đã nạp tiền!"
        )
        kb = K([[B("🛒 Mua Key", callback_data="buy"), B("🏠 Trang chủ", callback_data="home")]])
    else:
        text = (
            f"❌ <b>ĐƠN NẠP #{o['id']} BỊ TỪ CHỐI</b>\n{LINE}\n"
            f"Admin chưa nhận được tiền hoặc thông tin không khớp.\n"
            f"Nếu bạn đã chuyển khoản, vui lòng liên hệ CSKH."
        )
        url = cskh_url()
        rows = [[B("🎧 CSKH", url=url)]] if url else []
        kb = back_home_kb(rows)
    await edit_or_send(bot, o["user_id"], o["msg_id"], text, kb)


# ============================== MUA KEY / GIFCODE ==============================


# ---------- MUA KEY QUA SUNVIW ----------
# Luồng an toàn tiền:
#   (1) GIỮ TIỀN trong DB: trừ số dư + giữ lượt gifcode + ghi đơn 'pending' kèm mã ref duy nhất (1 giao dịch SQLite)
#   (2) gọi sunviw /buy kèm ref -> sunviw sinh key bằng CHÍNH hệ key của nó (giống key tạo ở panel) + ghi doanh thu Tele
#   (3) OK                      -> lưu key vào đơn + lịch sử, gửi cho khách
#       thất bại CHẮC CHẮN      -> (game OFF, giá đổi, hết gói...) HOÀN TIỀN + trả lượt gifcode
#       mất liên lạc / lỗi tạm  -> đơn giữ 'pending'; job nền thử lại CÙNG ref (sunviw đảm bảo không tạo trùng key) rồi gửi key cho khách
_buying = set()  # đơn đang được xử lý (khách bấm + job nền không chạy trùng)
_busy_users = set()  # mỗi khách chỉ 1 thao tác mua tại 1 thời điểm (chống bấm đúp)
_bg_tasks = set()


def bg(coro):
    """Chạy nền, giữ tham chiếu để không bị thu dọn giữa chừng."""
    t = asyncio.ensure_future(coro)
    _bg_tasks.add(t)
    t.add_done_callback(_bg_tasks.discard)
    return t


def reserve_purchase(uid, pkg_id, expect=None, gift=None, chat_id=None, msg_id=None):
    """expect = giá khách đã thấy ở màn hình xác nhận; nếu giá thực tế khác (ưu đãi / gifcode vừa bắt đầu / hết) -> 'pricechg'.
    gift = gifcode giảm giá key khách đang dùng (nếu có) — chỉ bị trừ lượt khi mua thành công (thất bại -> trả lại)."""
    with tx() as c:
        p = c.execute(
            "SELECT p.*, g.online, g.sell, g.api, g.name AS gname FROM packages p JOIN games g ON g.code=p.game WHERE p.id=?",
            (pkg_id,),
        ).fetchone()
        if not p or not p["api"] or not pkg_days(p["code"]):
            return {"status": "err"}
        if not (api_fresh() and p["online"] and p["sell"]):
            return {"status": "offline"}
        price, _ = key_price(p["game"], p["code"], p["price"])
        gd, g = 0, None
        if gift:
            g, _bad = gift_lookup(gift, uid, c)
            if g and g["kind"] in ("key_pct", "key_flat"):
                gd = gift_discount(g, price)
            if gd <= 0:
                g = None
        price -= gd
        if expect is not None and price != expect:
            return {"status": "pricechg"}
        u = c.execute("SELECT balance FROM users WHERE id=?", (uid,)).fetchone()
        if u["balance"] < price:
            return {"status": "nomoney"}
        c.execute("UPDATE users SET balance=balance-? WHERE id=?", (price, uid))
        if g:
            gift_take(c, g, uid)
        pid = c.execute(
            "INSERT INTO purchases(ref,user_id,game,pkg_code,days,base,paid,gift,src,status,chat_id,msg_id,created) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("bp-" + secrets.token_hex(14), uid, p["game"], p["code"], pkg_days(p["code"]), p["price"], price,
             g["code"] if g else None, "buy", "pending", chat_id, msg_id, int(time.time())),
        ).lastrowid
        return {"status": "reserved", "pid": pid}


def settle_purchase(pid, res):
    """Chốt đơn theo trả lời của sunviw (res = dict, hoặc None nếu mất liên lạc)."""
    with tx() as c:
        pu = c.execute("SELECT * FROM purchases WHERE id=?", (pid,)).fetchone()
        if not pu or pu["status"] != "pending":
            return {"status": "skip"}
        now, uid = int(time.time()), pu["user_id"]
        if res and res.get("ok") and res.get("key"):
            key = str(res["key"])
            c.execute(
                "UPDATE purchases SET status='done', key_text=?, link=?, from_use=?, done=?, last_try=? WHERE id=?",
                (key, str(res.get("link") or ""), 1 if res.get("from_use") else 0, now, now, pid),
            )
            gm = c.execute("SELECT name FROM games WHERE code=?", (pu["game"],)).fetchone()
            gname = (gm["name"] if gm else None) or res.get("game_name") or pu["game"]
            pre = "Gifcode · " if pu["src"] == "gift" else ""
            add_log(c, uid, "key", f"{pre}{gname} · {pkg_label(pu['pkg_code'])}", key, -pu["paid"])
            return {"status": "ok"}
        code = (res or {}).get("code")
        if res and code in DEFINITIVE:
            if pu["paid"]:
                c.execute("UPDATE users SET balance=balance+? WHERE id=?", (pu["paid"], uid))  # HOÀN TIỀN
            if pu["gift"]:
                gift_release(c, pu["gift"], uid)  # trả lại lượt gifcode
            c.execute("UPDATE purchases SET status='failed', fail=?, done=? WHERE id=?", (code, now, pid))
            return {"status": "failed", "code": code}
        c.execute("UPDATE purchases SET tries=tries+1, last_try=? WHERE id=?", (now, pid))
        return {"status": "pending"}


async def run_purchase(pid):
    """Gọi sunviw cho đơn `pid` rồi chốt. -> {"status": ok|failed|pending|skip|busy, "pu": row, ...}"""
    if pid in _buying:
        return {"status": "busy"}
    _buying.add(pid)
    try:
        pu = db.execute("SELECT * FROM purchases WHERE id=?", (pid,)).fetchone()
        if not pu or pu["status"] != "pending":
            return {"status": "skip", "pu": pu}
        body = {"ref": pu["ref"], "game": pu["game"], "days": pu["days"], "base": pu["base"], "paid": pu["paid"],
                "tg": pu["user_id"], "src": pu["src"]}
        if pkg_hours(pu["pkg_code"]) and pu["src"] == "gift":  # key tặng theo GIỜ: days = 0, server đọc "hours"
            body["hours"] = pkg_hours(pu["pkg_code"])
        try:
            res = await api.call("buy", body)
        except ApiDown as e:
            res = None
            log.warning("Mua key (đơn #%s): chưa liên lạc được sunviw (%s) — sẽ tự thử lại", pid, e)
        out = settle_purchase(pid, res)
        out["pu"] = db.execute("SELECT * FROM purchases WHERE id=?", (pid,)).fetchone()
        out["res"] = res
        return out
    finally:
        _buying.discard(pid)


def dur_lbl(days, pkg=None):
    """'6 giờ' (gói tặng theo giờ) hoặc 'N ngày'."""
    h = pkg_hours(pkg)
    return f"{h} giờ" if h else f"{days} ngày"


def dur_text(days, from_use, pkg=None):
    note = "bắt đầu tính từ <b>lần dùng đầu tiên</b>" if from_use else "tính từ lúc mua"
    return f"⏳ Thời hạn: <b>{dur_lbl(days, pkg)}</b> ({note})"


def purchase_ok_text(pu):
    gm = db.execute("SELECT name FROM games WHERE code=?", (pu["game"],)).fetchone()
    gname = gm["name"] if gm else pu["game"]
    link = (pu["link"] or "").strip() or game_link(pu["game"])
    is_gift = pu["src"] == "gift"
    u = reload_user(pu["user_id"])
    pay = ""
    if not is_gift:
        base = pu["base"]
        saved = f" <i>(đã giảm {money(base - pu['paid'])})</i>" if pu["paid"] < base else ""
        if pu["gift"]:
            saved += f"\n🎟 Gifcode <code>{esc(pu['gift'])}</code> đã áp dụng"
        pay = f"💵 Thanh toán: <b>{money(pu['paid'])}</b>{saved}\n"
    text = (
        ("🎉 <b>NHẬP GIFCODE THÀNH CÔNG</b>" if is_gift else "✅ <b>MUA KEY THÀNH CÔNG</b>")
        + f"\n{LINE}\n"
        f"🎮 Game: <b>{esc(gname)}</b>\n"
        f"⏱ Gói: <b>{pkg_label(pu['pkg_code'])}</b>\n"
        f"{pay}"
        f"🔑 Key của bạn:\n<code>{esc(pu['key_text'])}</code>\n"
        f"<i>👆 Chạm vào key để sao chép.</i>\n"
        f"{dur_text(pu['days'], pu['from_use'], pu['pkg_code'])}\n{LINE}\n"
    )
    if link:
        text += f"🔗 Link game:\n{esc(link)}\n{LINE}\n"
    if not is_gift:
        text += f"💲 Số dư còn lại: <b>{money(u['balance'] if u else 0)}</b>"
    return text.rstrip(), link


def purchase_ok_kb(pu, link, back=None):
    rows = []
    if link and re.fullmatch(r"https?://\S+", link):
        rows.append([B("🎮 Mở game", url=link)])
    if pu["src"] == "gift":
        rows.append([B("🎁 Nhập mã khác", callback_data=f"gift:{back or 'dep'}"), B("🏠 Trang chủ", callback_data="home")])
    else:
        rows.append([B("🛒 Mua tiếp", callback_data="buy"), B("🏠 Trang chủ", callback_data="home")])
    return K(rows)


FAIL_MSG = {
    "game_off": "🔧 Game này vừa <b>offline / bảo trì</b> nên chưa tạo được key.",
    "price_changed": "🔄 Giá vừa thay đổi nên chưa tạo được key. Vui lòng xem lại giá rồi mua lại.",
    "no_package": "❌ Gói này hiện không còn bán.",
    "full": "⚠️ Kho key đang quá tải, vui lòng thử lại sau hoặc liên hệ CSKH.",
}


def purchase_fail_text(pu, code):
    why = FAIL_MSG.get(code, "⚠️ Hệ thống chưa tạo được key.")
    back = f"💲 Đã <b>hoàn lại {money(pu['paid'])}</b> vào số dư của bạn.\n" if pu["paid"] else ""
    if pu["gift"]:
        back += "🎟 Gifcode của bạn đã được trả lại lượt dùng.\n"
    return f"❌ <b>CHƯA MUA ĐƯỢC KEY</b>\n{LINE}\n{why}\n{back}"


def purchase_pending_text(pu):
    return (
        f"⏳ <b>ĐANG XỬ LÝ ĐƠN KEY #{pu['id']}</b>\n{LINE}\n"
        f"Hệ thống đang bận nên chưa trả key ngay.\n"
        f"{'💲 Tiền đã được giữ. ' if pu['paid'] else ''}Key sẽ <b>tự gửi vào đây</b> ngay khi sẵn sàng; "
        f"nếu không tạo được, bot sẽ <b>tự hoàn tiền</b>.\n\n<i>Bạn không cần làm gì thêm.</i>"
    )


async def deliver_purchase(bot, out, back=None):
    """Gửi kết quả đơn mua cho khách (sửa tin đang có nếu được). out = kết quả run_purchase."""
    pu, st = out.get("pu"), out.get("status")
    if not pu or st in ("skip", "busy"):
        return
    chat, mid = pu["chat_id"] or pu["user_id"], pu["msg_id"]
    if st == "ok":
        _mykeys.pop(pu["user_id"], None)  # có key mới -> nút "Game đã mua key" cập nhật ngay
        text, link = purchase_ok_text(pu)
        try:
            await edit_or_send(bot, chat, mid, text, purchase_ok_kb(pu, link, back))
        except BadRequest:  # link bị Telegram từ chối làm nút -> gửi lại không nút link
            await edit_or_send(bot, chat, mid, text, purchase_ok_kb(pu, "", back))
        if pu["src"] == "buy":  # đăng lên box: tên che bớt + tên game (KHÔNG có key)
            u = reload_user(pu["user_id"])
            gm = db.execute("SELECT name FROM games WHERE code=?", (pu["game"],)).fetchone()
            bg(post_box(bot, purchase_box_text(u["name"] if u else "", gm["name"] if gm else pu["game"], pkg_label(pu["pkg_code"]))))
    elif st == "failed":
        rows = [[B("🛒 Mua Key", callback_data="buy"), B("🏠 Trang chủ", callback_data="home")]]
        if pu["src"] == "gift":
            rows = [[B("🎁 Nhập mã khác", callback_data=f"gift:{back or 'dep'}"), B("🏠 Trang chủ", callback_data="home")]]
        await edit_or_send(bot, chat, mid, purchase_fail_text(pu, out.get("code")), K(rows))
    else:
        await edit_or_send(bot, chat, mid, purchase_pending_text(pu), back_home_kb())


async def recover_pending(app):
    """Thử lại các đơn 'pending' đã tới hạn (giãn dần 15s → 10 phút). Kẹt > 10 phút thì báo admin chính 1 lần."""
    now = int(time.time())
    for r in db.execute("SELECT id FROM purchases WHERE status='pending' ORDER BY id").fetchall():
        pu = db.execute("SELECT * FROM purchases WHERE id=?", (r["id"],)).fetchone()
        if not pu or pu["id"] in _buying:
            continue
        wait = min(15 * 2 ** min(pu["tries"], 6), 600)
        if now - (pu["last_try"] or pu["created"] or now) < wait:
            continue
        out = await run_purchase(pu["id"])
        if out["status"] in ("ok", "failed"):
            try:
                await deliver_purchase(app.bot, out)
            except TelegramError as e:  # khách chặn bot...: đơn đã chốt (key/hoàn tiền xong), chỉ không báo được
                log.warning("Không báo được kết quả đơn #%s cho khách: %s", pu["id"], e)
        elif out["status"] == "pending" and not pu["alerted"] and now - (pu["created"] or now) > 600:
            db.execute("UPDATE purchases SET alerted=1 WHERE id=?", (pu["id"],))
            for aid in ADMIN_IDS[:1]:
                try:
                    await app.bot.send_message(
                        aid,
                        f"⚠️ Đơn mua key <b>#{pu['id']}</b> của khách <code>{pu['user_id']}</code> ({esc(pu['game'])} · {pkg_label(pu['pkg_code'])}) "
                        f"đã chờ sunviw hơn 10 phút (đã thử {pu['tries']} lần). Tiền đang được giữ — bot tự thử lại / tự hoàn khi xong. "
                        f"Kiểm tra SUNVIW_URL / SUNVIW_BOT_SECRET / server sunviw.",
                    )
                except TelegramError:
                    pass


async def purchase_recovery_loop(app):
    """Job nền: đơn 'pending' (mất liên lạc sunviw) được thử lại CÙNG ref cho tới khi xong."""
    while True:
        try:
            await asyncio.sleep(15)
            await recover_pending(app)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Lỗi job thử lại đơn mua key")


def redeem_gift(uid, code):
    code = (code or "").strip().upper()
    with tx() as c:
        expire_gift_orders(c)
        g, bad = gift_lookup(code, uid, c)
        if bad:
            return {"status": bad}
        if g["kind"] in GIFT_DEFERRED:  # nạp tặng thêm % / giảm giá key: chưa trừ lượt, áp dụng ở đơn kế tiếp
            return {"status": "deferred", "g": dict(g)}
        if g["kind"] == "money":
            c.execute("UPDATE users SET balance=balance+? WHERE id=?", (g["amount"], uid))
            add_log(c, uid, "gift_money", f"Gifcode {code}", "", g["amount"])
            res = {"status": "ok", "text": f"💲 <b>+{money(g['amount'])}</b> đã được cộng vào số dư."}
        else:  # gifcode tặng key: key do SUNVIW sinh (tính là key tặng, không vào doanh thu)
            gm = c.execute("SELECT * FROM games WHERE code=? AND api=1", (g["game"],)).fetchone()
            hrs = pkg_hours(g["pkg_code"])  # gifcode tặng key theo GIỜ: days = 0, thời lượng nằm ở pkg_code ('6h')
            days = 0 if hrs else pkg_days(g["pkg_code"])
            if not gm or not (hrs or days):
                return {"status": "nostock"}
            if not (api_fresh() and gm["online"] and gm["sell"]):
                return {"status": "offline"}  # game đang OFF / bảo trì: chưa trừ lượt gifcode, khách nhập lại sau
            pid = c.execute(
                "INSERT INTO purchases(ref,user_id,game,pkg_code,days,base,paid,gift,src,status,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                ("gf-" + secrets.token_hex(14), uid, g["game"], g["pkg_code"], days, 0, 0, code, "gift", "pending", int(time.time())),
            ).lastrowid
            res = {"status": "gift_key", "pid": pid}
        gift_take(c, g, uid)
        return res


_gift_fails = {}  # chống dò mã: sai 5 lần / 10 phút -> khóa tạm


def gift_blocked(uid):
    now = time.time()
    fails = [t for t in _gift_fails.get(uid, []) if now - t < 600]
    _gift_fails[uid] = fails
    return len(fails) >= 5


# ============================== XỬ LÝ NÚT BẤM ==============================


def prompt_of(st):
    """Lời nhắc nhập liệu; feedback thì kèm tên game / tool free khách đã chọn."""
    t = PROMPTS[st["type"]].replace("{n}", str(len(st.get("photos") or [])))
    if st["type"] in ("fb_photo", "fb_text") and st.get("tool"):
        t = t.replace(LINE + "\n", LINE + f"\n🧰 Tool Free: <b>{esc(st['tool'])}</b>\n", 1)
        t = t.replace("ảnh key dùng được + “Key ngon, hỗ trợ nhiệt tình!”", "ảnh kết quả tool + “Tool dùng ổn, cảm ơn shop!”")
    if st["type"] in ("fb_photo", "fb_text") and st.get("game"):
        gname, _ = fb_game_info(st["game"])
        if gname:
            t = t.replace(LINE + "\n", LINE + f"\n🎮 Game: <b>{esc(gname)}</b>\n", 1)
    if st["type"] in ("cm_add", "cm_sub") and st.get("target"):  # admin chính đang nhập số tiền cộng / trừ cho 1 khách
        tu = reload_user(st["target"])
        if tu:
            t = t.replace(LINE + "\n", LINE + f"\n👤 Khách: <b>{esc(tu['name'])}</b> · <code>{tu['id']}</code>\n💲 Số dư: <b>{money(tu['balance'])}</b>\n", 1)
    if st["type"] == "sg_reply" and st.get("sid"):  # admin chính đang soạn trả lời 1 góp ý: nhắc lại góp ý đó
        sr = db.execute(
            "SELECT s.text, u.name FROM suggestions s LEFT JOIN users u ON u.id=s.user_id WHERE s.id=?", (st["sid"],)
        ).fetchone()
        if sr:
            t = t.replace(
                LINE + "\n",
                LINE + f"\n👤 Gửi riêng cho: <b>{esc(sr['name'] or 'Khách')}</b>\n💭 Góp ý: <i>{mail_snip(sr['text'], 300)}</i>\n\n",
                1,
            )
    if st["type"] == "tool_name" and st.get("fname"):  # đã nhận file: nhắc lại tên file + dung lượng (+ phần bot đọc được nếu là HTML)
        t = t.replace(LINE + "\n", LINE + f"\n📎 File: <b>{esc(_short(st['fname'], 60))}</b> · {fmt_size(st.get('fsize'))}\n" + (st.get("summary") or "") + "\n", 1)
    if st["type"] == "tool_upd" and st.get("tid"):
        tr = db.execute("SELECT name FROM share_tools WHERE id=?", (st["tid"],)).fetchone()
        if tr:
            t = t.replace(LINE + "\n", LINE + f"\n🧰 Tool: <b>{esc(tr['name'])}</b>\n", 1)
    if st["type"] == "tool_ren" and st.get("tid"):
        tr = db.execute("SELECT name FROM share_tools WHERE id=?", (st["tid"],)).fetchone()
        if tr:
            t = t.replace(LINE + "\n", LINE + f"\n🧰 Tên hiện tại: <b>{esc(tr['name'])}</b>\n", 1)
    return t


async def start_prompt(q, ctx, kind, back=None, **extra):
    st = {"type": kind, "chat": q.message.chat_id, "msg": q.message.message_id, "back": back, **extra}
    ctx.user_data["await"] = st
    kb = K([[B("⬅️ Quay lại", callback_data=back or PROMPT_BACK[kind])]])
    await show(q, ctx, prompt_of(st), kb)


def fb_game_screen():
    """Bước chọn game khi gửi feedback: danh sách game thật (FEEDBACK_GAMES: BetVip, LC79...) + mục Tool Free.
    Chưa cấu hình danh sách game thì dùng danh mục key (như bản cũ)."""
    tools = tool_games_all()
    if tools:  # theo danh sách game trong file API; game đang OFF server (bất kỳ bàn nào) thì bỏ khỏi feedback
        games = [(t["code"], t["name"]) for t in tools if not t["is_off"]]
    else:
        games = [(code, g["name"]) for code, g in FB_GAMES.items()]
    if not games and not tools:
        games = [(g["code"], g["name"]) for g in db.execute("SELECT * FROM games WHERE api=1 AND sell=1 ORDER BY sort, code").fetchall()]
    tail = [[B("🧰 Feedback Tool Free", callback_data="fbt")]] if tools_count() else []
    tail.append([B("🏠 Trang chủ", callback_data="home")])
    if not games:
        note = "👇 Bạn vẫn gửi được feedback <b>Tool Free</b>." if tools_count() else "🔧 Hệ thống đang bảo trì, bạn quay lại gửi feedback sau nhé!"
        return f"💬 <b>GỬI FEEDBACK</b>\n{LINE}\n{note}", K(tail)
    btns = [B(name, callback_data=f"fbg:{code}") for code, name in games]
    rows = [btns[i : i + 2] for i in range(0, len(btns), 2)] + tail
    return f"💬 <b>GỬI FEEDBACK</b>\n{LINE}\n🎮 Bạn muốn feedback cho <b>game nào</b>? 👇", K(rows)


def fb_used_tool(uid, tid):
    """Tool (còn tồn tại) mà khách này đã từng dùng / nhận file; None nếu chưa."""
    return db.execute(
        "SELECT t.id, t.name FROM share_tools t JOIN share_tool_dl d ON d.tool_id=t.id WHERE d.user_id=? AND t.id=?",
        (uid, tid),
    ).fetchone()


def fb_tool_screen(uid, page=0):
    """Feedback Tool Free: khách chọn tên tool mình đã dùng (mới dùng nhất lên đầu)."""
    rows = db.execute(
        "SELECT t.id, t.name FROM share_tools t JOIN share_tool_dl d ON d.tool_id=t.id "
        "WHERE d.user_id=? ORDER BY d.last_at DESC, t.id DESC",
        (uid,),
    ).fetchall()
    head = f"🧰 <b>FEEDBACK TOOL FREE</b>\n{LINE}\n"
    foot = [B("⬅️ Quay lại", callback_data="fb"), B("🏠 Trang chủ", callback_data="home")]
    if not rows:
        return (
            head + "Bạn chưa dùng tool free nào. Hãy dùng thử 1 tool rồi quay lại gửi feedback nhé!",
            K([[B("🧰 Share Tool", callback_data="tls")], foot]),
        )
    pages = max(1, -(-len(rows) // TOOLS_PER_PAGE))
    page = min(max(page, 0), pages - 1)
    kb = [
        [B(f"🧰 {_short(r['name'], TOOL_NAME_MAX)}", callback_data=f"fbu:{r['id']}")]
        for r in rows[page * TOOLS_PER_PAGE : (page + 1) * TOOLS_PER_PAGE]
    ]
    if pages > 1:
        kb.append(_page_nav("fbt", page, pages))
    kb.append(foot)
    return head + "Bạn muốn feedback cho <b>tool nào</b> đã dùng? 👇", K(kb)


# ============================== GAME ĐÃ MUA KEY ==============================
# Nút "🔑 Game Đã Mua Key" ở trang chủ: liệt kê game khách còn key CÒN HẠN; bấm game -> key + link + hạn sử dụng.
# Hạn key do sunviw giữ (key tính hạn từ lần dùng đầu tiên) -> bot hỏi sunviw (thao tác "mykeys"); mất liên lạc thì ước tính cục bộ.
KEYS_TTL = 45
_mykeys = {}  # khách -> {"t": lúc hỏi, "items": [key còn hạn]}


def fmt_dt(ts):
    return datetime.fromtimestamp(ts, VN).strftime("%H:%M %d/%m/%Y")


def fmt_left(sec):
    d, r = divmod(max(0, int(sec)), 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    if d:
        return f"{d} ngày {h} giờ" if h else f"{d} ngày"
    if h:
        return f"{h} giờ {m} phút"
    return f"{max(m, 1)} phút"


def _key_rows(uid):
    return db.execute(
        "SELECT p.* FROM purchases p "
        "WHERE (p.game IN (SELECT code FROM games WHERE api=1) OR p.game IN (SELECT code FROM tool_games)) "
        "AND p.user_id=? AND p.status='done' AND p.key_text IS NOT NULL AND p.key_text<>'' "
        "ORDER BY p.id DESC LIMIT 300",
        (uid,),
    ).fetchall()


def _key_items(rows, st=None):
    """st = {key: thông tin} sunviw trả về (None = không hỏi được -> ước tính cục bộ). -> danh sách key CÒN HẠN."""
    now = int(time.time())
    out = []
    for r in rows:
        days = int(r["days"] or 0)
        secs = pkg_secs(r["pkg_code"]) if pkg_hours(r["pkg_code"]) else days * 86400  # gói theo giờ: days = 0
        if st is not None:
            s = st.get(r["key_text"])
            if not isinstance(s, dict) or s.get("x"):
                continue  # key đã bị xóa khỏi kho / đã hết hạn
            act, exp, left = bool(s.get("a")), int(s.get("e") or 0), int(s.get("l") or 0)
        elif r["from_use"]:  # hạn tính từ lần dùng đầu: bot không biết key đã kích hoạt chưa
            act, exp, left = None, 0, secs
        else:
            exp = int(r["done"] or r["created"] or now) + secs
            if exp <= now:
                continue
            act, left = True, exp - now
        out.append({"key": r["key_text"], "game": r["game"], "pkg": r["pkg_code"], "days": days, "secs": secs,
                    "act": act, "exp": exp, "left": left, "link": (r["link"] or "").strip()})
    return out


def key_view(uid):
    """Key còn hạn của khách (đọc cache, chưa có thì ước tính cục bộ) — dùng cho trang chủ."""
    c = _mykeys.get(uid)
    items = c["items"] if c else _key_items(_key_rows(uid))
    now = int(time.time())  # cache có thể cũ: key đã biết hạn mà quá hạn rồi thì bỏ luôn -> nút "Game Đã Mua Key" tự ẩn
    return [it for it in items if not (it["act"] is True and it["exp"] and it["exp"] <= now)]


async def refresh_keys(uid, force=False, timeout=6):
    now = time.time()
    c = _mykeys.get(uid)
    if c and not force and now - c["t"] < KEYS_TTL:
        return c["items"]
    rows = _key_rows(uid)
    st = None
    if rows:
        try:
            res = await asyncio.wait_for(api.call("mykeys", {"tg": uid, "keys": [r["key_text"] for r in rows][:200]}), timeout)
            if isinstance(res, dict) and res.get("ok") and isinstance(res.get("keys"), dict):
                st = res["keys"]
        except Exception as e:  # noqa: BLE001 — mất liên lạc / sunviw bản cũ chưa có thao tác này
            log.warning("Hỏi hạn key (khách %s) lỗi: %s — ước tính cục bộ", uid, e)
    items = _key_items(rows, st)
    if len(_mykeys) > 5000:
        _mykeys.clear()
    _mykeys[uid] = {"t": now if st is not None else now - KEYS_TTL + 10, "items": items}  # hỏi lỗi -> 10s sau thử lại
    return items


def mk_entries(uid):
    """Các mục ở 'Game Đã Mua Key'. Key dùng chung (mọi game trừ Auto cược) còn hạn -> mở ra TỪNG GAME THẬT trong file API
    (Sun · Hit · LC79 · BetVip · Max789...); key Auto cược là 1 mục riêng. Hết key còn hạn -> không có mục nào (nút tự ẩn).
    Mỗi mục: code, name, off (đang bảo trì -> hiện nhưng KHÔNG cho xem link), link, items (key còn hạn dùng được game đó)."""
    items = key_view(uid)
    if not items:
        return []
    tools = tool_games_all()
    tcodes = {t["code"] for t in tools}
    ents = {}

    def add(code, name, off, link, its, rank):
        e = ents.setdefault(code, {"code": code, "name": name, "off": off, "link": link, "items": [], "rank": rank})
        e["items"] += [x for x in its if x not in e["items"]]

    for gcode in dict.fromkeys(it["game"] for it in items):
        its = [it for it in items if it["game"] == gcode]
        g = db.execute("SELECT * FROM games WHERE code=?", (gcode,)).fetchone()
        if gcode in tcodes:  # key riêng của 1 game (bán theo từng game)
            t = tool_game(gcode)
            add(gcode, t["name"], bool(t["is_off"]), tool_link(t), its, [i for i, x in enumerate(tools) if x["code"] == gcode][0])
        elif tools and not (g and is_auto_game(g)):  # key dùng chung -> hiện từng game thật
            for i, t in enumerate(tools):
                if t["shared"]:  # game đã bỏ tích "dùng key chung" thì key ALL-… không mở game đó (phải mua key riêng của game)
                    add(t["code"], t["name"], bool(t["is_off"]), tool_link(t), its, i)
        else:  # key Auto cược (hoặc file API bản cũ chưa có danh sách game): 1 mục theo danh mục key
            name = g["name"] if g else gcode
            off = bool(g and (g["offt"] or "").strip())
            link = game_link(gcode) or next((it["link"] for it in its if it["link"]), "")
            add(gcode, name, off, link, its, 100 + (g["sort"] if g else 0))
    return sorted(ents.values(), key=lambda e: e["rank"])


def mk_games_screen(uid):
    ents = mk_entries(uid)
    if not ents:
        return None
    lines = "\n".join(
        f"🔧 <b>{esc(e['name'])}</b> — <i>đang bảo trì</i>" if e["off"] else f"🎮 <b>{esc(e['name'])}</b> — {len(e['items'])} key còn hạn"
        for e in ents
    )
    text = f"🔑 <b>GAME ĐÃ MUA KEY</b>\n{LINE}\n{lines}\n{LINE}\nChọn game để xem key, link và hạn sử dụng 👇"
    if any(e["off"] for e in ents):
        text += "\n<i>🔧 Game đang bảo trì tạm thời chưa xem được link, mở lại sẽ hiện như bình thường.</i>"
    btns = [
        B(f"🔧 {e['name']} · Bảo trì", callback_data=f"mkoff:{e['code']}") if e["off"] else B(f"🎮 {e['name']}", callback_data=f"mk:{e['code']}")
        for e in ents
    ]
    rows = [btns[i : i + 2] for i in range(0, len(btns), 2)]
    rows.append([B("🏠 Trang chủ", callback_data="home")])
    return text, K(rows)


def _expiry_line(it):
    if it["act"] is True:
        return f"📅 Hạn sử dụng: <b>{fmt_dt(it['exp'])}</b>\n⏳ Còn lại: <b>{fmt_left(it['left'])}</b>"
    if it["act"] is False:
        return f"📅 Hạn sử dụng: <b>{dur_lbl(it['days'], it['pkg'])}</b> — <i>chưa kích hoạt, bắt đầu tính từ lần dùng đầu tiên</i>"
    return f"📅 Hạn sử dụng: <b>{dur_lbl(it['days'], it['pkg'])}</b> — <i>tính từ lần dùng đầu tiên</i>"


def mk_game_screen(uid, code, with_link=True):
    e = next((x for x in mk_entries(uid) if x["code"] == code), None)
    if not e or e["off"]:  # không có key còn hạn cho game này / game đang bảo trì (không cho xem link)
        return None
    its = sorted(e["items"], key=lambda x: -x["left"])
    link = e["link"]  # link game đang đặt ở panel (Game trong bot)
    blocks = [
        f"🔑 Key:\n<code>{esc(it['key'])}</code>\n⏱ Gói: <b>{pkg_label(it['pkg'])}</b>\n{_expiry_line(it)}" for it in its[:5]
    ]
    more = f"\n<i>… và {len(its) - 5} key khác</i>" if len(its) > 5 else ""
    text = f"🎮 <b>{esc(e['name'])}</b>\n{LINE}\n" + f"\n{LINE}\n".join(blocks) + more + f"\n{LINE}\n"
    if link:
        text += f"🔗 Link game:\n{esc(link)}\n"
    text += "<i>👆 Chạm vào key để sao chép.</i>"
    rows = []
    if with_link and re.fullmatch(r"https?://\S+", link or ""):
        rows.append([B("🎮 Mở game", url=link)])
    rows.append([B("⬅️ Trở về", callback_data="mk"), B("🏠 Trang chủ", callback_data="home")])
    return text, K(rows)


# ============================== RESET THIẾT BỊ KEY ==============================
# Khách bấm "🔄 Reset Thiết Bị" -> dán key game -> bot hỏi sunviw (op keycheck): key có trong database không + đã gắn mấy thiết bị.
# Có key -> báo "Tìm thấy key" + nút xác nhận -> keyreset gỡ TOÀN BỘ thiết bị (máy mở tool trước sẽ được gắn lại).
# Giới hạn do SERVER giữ: tối đa N lần reset / key + giãn cách giữa 2 lần (SUNVIW_BOT_RESET_MAX / SUNVIW_BOT_RESET_COOLDOWN).
# Chống dò key: sai 5 lần / 10 phút -> khóa tạm. Key admin phụ không bao giờ reset được qua bot.

_rst_fails = {}


def rst_blocked(uid):
    now = time.time()
    fails = [t for t in _rst_fails.get(uid, []) if now - t < 600]
    _rst_fails[uid] = fails
    return len(fails) >= 5


def mask_key(k):
    """'LC79-QY8K-A3SJ-R657-GTGN' -> 'LC79-QY8K-••••-••••-GTGN' (không hiện lại nguyên key)."""
    p = str(k or "").split("-")
    if len(p) >= 4:
        return "-".join([p[0], p[1]] + ["••••"] * (len(p) - 3) + [p[-1]])
    return (k[:4] + "••••" + k[-3:]) if len(k) > 8 else "••••"


RST_WHY = {
    "expired": "⛔ <b>Key đã hết hạn</b> nên không reset được. Mua key mới ở mục <b>Mua Key</b>.",
    "no_device": "ℹ️ Key này <b>chưa gắn thiết bị nào</b> — bạn cứ mở tool / game trên máy mới là dùng được, không cần reset.",
    "limit": "⛔ Key này <b>đã reset hết số lần cho phép</b>. Vui lòng liên hệ CSKH để được hỗ trợ.",
}


def rst_found(info, key):
    """Màn hình sau khi tìm thấy key -> (text, kb)."""
    h = int(info.get("hours") or 0)
    pack = f"{h} giờ" if h else f"{int(info.get('days') or 0)} ngày"
    if info.get("x"):
        exp = "đã hết hạn"
    elif info.get("a"):
        exp = f"còn <b>{fmt_left(info.get('l') or 0)}</b>"
    else:
        exp = "chưa kích hoạt (bắt đầu tính từ lần dùng đầu tiên)"
    rmax = int(info.get("rmax") or 0)
    used = int(info.get("rc") or 0)
    text = (
        f"✅ <b>TÌM THẤY KEY</b>\n{LINE}\n"
        f"🔑 Key: <code>{esc(mask_key(key))}</code>\n"
        f"🎮 Game: <b>{esc(info.get('game_name') or info.get('game') or '?')}</b>\n"
        f"⏱ Gói: <b>{pack}</b> · ⏳ {exp}\n"
        f"📱 Thiết bị đã gắn: <b>{int(info.get('n') or 0)}/{int(info.get('m') or 1)}</b>\n"
        + (f"🔄 Đã reset: <b>{used}/{rmax}</b> lần\n" if rmax else "")
        + f"{LINE}\n"
    )
    if info.get("can"):
        text += (
            "Bạn có muốn <b>reset thiết bị</b> cho key này?\n"
            "<i>Toàn bộ thiết bị đang gắn sẽ được gỡ — máy nào mở tool / game trước sẽ được gắn lại.</i>"
        )
        kb = K([[B("✅ Xác nhận reset", callback_data="rst:ok"), B("❌ Hủy", callback_data="rst:no")]])
    else:
        why = info.get("why")
        if why == "cooldown":
            text += f"⏳ Key vừa được reset gần đây. Bạn reset lại được sau <b>{fmt_left(info.get('wait') or 0)}</b>."
        else:
            text += RST_WHY.get(why, "⚠️ Key này hiện chưa reset được.")
        kb = K([[B("🔄 Dán key khác", callback_data="rst"), B("🏠 Trang chủ", callback_data="home")]])
    return text, kb


async def rst_confirm(q, ctx, uid):
    """Khách bấm ✅ Xác nhận reset."""
    st = ctx.user_data.get("rst_key")
    if not st or time.time() - st["t"] > 600:
        ctx.user_data.pop("rst_key", None)
        await start_prompt(q, ctx, "rst_key", "home")
        return "Phiên xác nhận đã hết hạn — hãy dán lại key."
    try:
        res = await asyncio.wait_for(api.call("keyreset", {"tg": uid, "key": st["key"]}), 12)
    except Exception as e:  # noqa: BLE001 — mất liên lạc / sunviw bản cũ chưa có thao tác này
        log.warning("Reset thiết bị (khách %s) lỗi: %s", uid, e)
        return "⚠️ Chưa kết nối được server lúc này. Thử bấm xác nhận lại sau ít phút."
    if not isinstance(res, dict):
        return "⚠️ Server trả lời không hợp lệ, thử lại sau."
    ctx.user_data.pop("rst_key", None)
    code = res.get("code")
    kb = K([[B("🔄 Reset key khác", callback_data="rst"), B("🏠 Trang chủ", callback_data="home")]])
    if res.get("ok"):
        left = res.get("left", -1)
        tail = f"\n🔄 Còn <b>{left}</b> lần reset cho key này." if isinstance(left, int) and left >= 0 else ""
        log.info("Khách %s reset thiết bị key %s (gỡ %s thiết bị)", uid, mask_key(st["key"]), res.get("removed"))
        await show(
            q, ctx,
            f"✅ <b>ĐÃ RESET THIẾT BỊ</b>\n{LINE}\n"
            f"🔑 Key: <code>{esc(mask_key(st['key']))}</code>\n"
            f"📱 Đã gỡ <b>{int(res.get('removed') or 0)}</b> thiết bị.\n"
            f"Giờ bạn mở tool / game trên máy mới — máy dùng đầu tiên sẽ được gắn vào key.{tail}",
            kb,
        )
        return
    if code == "cooldown":
        msg = f"⏳ Key vừa được reset gần đây. Thử lại sau <b>{fmt_left(res.get('wait') or 0)}</b>."
    elif code == "not_found":
        msg = "❌ Key này không còn trong hệ thống."
    else:
        msg = RST_WHY.get(code, "⚠️ Chưa reset được key này, vui lòng thử lại hoặc liên hệ CSKH.")
    await show(q, ctx, f"🔄 <b>RESET THIẾT BỊ</b>\n{LINE}\n{msg}", kb)


async def route(q, ctx, data):
    """Trả về chuỗi thông báo (alert) hoặc None."""
    user = get_user(q.from_user)
    uid = user["id"]
    prev_wait = ctx.user_data.pop("await", None)  # giữ lại để nút "Gửi chỉ ảnh" (bc:np) còn đọc được ảnh đã nhận
    if user["banned"] and not is_admin(uid):  # tài khoản bị admin chính khóa
        return "⛔ Tài khoản của bạn đã bị khóa. Vui lòng liên hệ CSKH."

    if not data.startswith(TOOL_SESSION_CALLBACKS):  # THOÁT tool (Share Tool / Trang chủ / mục khác) -> xóa dữ liệu; "tl:" = vào tool nên giữ bản đã lưu
        tool_drop(ctx, uid, keep_saved=data.startswith("tl:"))

    if data == "home":
        await refresh_keys(uid, timeout=3)
        await show(q, ctx, *home_screen(user))
        return
    if data == "cskh_none":
        return "Chưa cấu hình CSKH. Admin chính điền ở panel sunviw (tab Bot Tele) hoặc CSKH_USERNAME trong config.env"
    if data == "soldout":
        return "Gói này hiện không mua được, vui lòng chọn gói khác."
    if data == "promo":
        await show(q, ctx, *promo_screen())
        return

    # ---------- Nạp tiền ----------
    if data == "adm" or data.startswith(("adm:", "aw:")):  # bảng admin + wizard tạo ưu đãi / gifcode
        if not is_admin(uid):
            return "⛔ Bạn không có quyền."
        return await admin_route(q, ctx, data, uid)
    if data.startswith("gx:"):  # khách bỏ gifcode đang áp dụng
        if data == "gx:dep":
            ctx.user_data.pop("dep_gift", None)
            await show(q, ctx, *deposit_screen(user, ctx))
            return
        ctx.user_data.pop("key_gift", None)
        p = db.execute("SELECT * FROM packages WHERE id=?", (int(data.split(":")[2]),)).fetchone()
        game = p and db.execute("SELECT * FROM games WHERE code=?", (p["game"],)).fetchone()
        await show(q, ctx, *(confirm_screen(user, p, game, ctx) if game else buy_screen(user)))
        return

    if data == "dep":
        await show(q, ctx, *deposit_screen(user, ctx))
        return
    if data.startswith("dp:"):
        amount = int(data[3:])
        if amount < MIN_DEPOSIT or amount > MAX_DEPOSIT:
            return f"Số tiền nạp từ {money(MIN_DEPOSIT)} đến {money(MAX_DEPOSIT)}."
        await safe_delete(q.message)
        await open_qr(ctx.bot, q.message.chat_id, uid, amount, ctx.user_data.pop("dep_gift", None))
        return
    if data == "dcustom":
        await start_prompt(q, ctx, "amount")
        return
    if data.startswith("cancel:"):
        oid = int(data[7:])
        with tx() as c:
            o = c.execute("SELECT * FROM orders WHERE id=? AND user_id=? AND status='waiting_pay'", (oid, uid)).fetchone()
            if o:
                release_waiting(c, uid, oid)  # hủy đơn + trả lại lượt gifcode (nếu có)
        if o and o["gift"]:
            ctx.user_data["dep_gift"] = o["gift"]  # giữ gifcode cho đơn nạp kế tiếp
        await show(q, ctx, *deposit_screen(user, ctx))  # xóa QR, quay lại trang nạp để tạo đơn khác
        return
    if data.startswith("paid:"):
        oid = int(data[5:])
        if bank_ready():  # AUTO: nút này chỉ để khách bấm kiểm tra ngay (không còn gửi admin duyệt tay)
            o = db.execute("SELECT * FROM orders WHERE id=? AND user_id=?", (oid, uid)).fetchone()
            if not o or o["status"] not in ("waiting_pay", "pending", "approved"):
                return "Đơn này đã hết hiệu lực."
            if o["status"] == "approved":
                return "~✅ Đơn này đã được cộng tiền rồi."
            now = time.time()
            if now - _bank_last_check.get(uid, 0) < 5:
                return "~⏳ Đang kiểm tra, vui lòng đợi vài giây rồi bấm lại."
            _bank_last_check[uid] = now
            await bank_poll(ctx.application)
            o = db.execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()
            if o and o["status"] == "approved":
                return  # bank_poll đã gửi thông báo nạp thành công cho khách
            if _bank_state["ok"] is False:
                return "⚠️ Hệ thống chưa kết nối được ngân hàng lúc này. Nếu bạn đã chuyển khoản, tiền sẽ được cộng tự động khi kết nối lại — không cần bấm lại."
            return "⏳ Chưa thấy tiền về tài khoản. Nếu bạn vừa chuyển, vui lòng đợi 1–2 phút — hệ thống sẽ TỰ ĐỘNG cộng tiền, không cần bấm lại."
        o = submit_order(uid, oid)
        if not o:
            return "Đơn này đã hết hiệu lực hoặc đã được gửi trước đó."
        chat_id = q.message.chat_id
        await safe_delete(q.message)  # xóa tin nhắn QR
        wait = await ctx.bot.send_message(
            chat_id,
            f"⏳ <b>Vui lòng đợi trong giây lát...</b>\n{LINE}\n"
            f"Đơn nạp <b>#{oid}</b> · <b>{money(o['amount'])}</b> đã được gửi cho admin.\n"
            f"Tiền sẽ được cộng ngay sau khi admin duyệt.",
        )
        db.execute("UPDATE orders SET msg_id=? WHERE id=?", (wait.message_id, oid))
        o = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        sent = await notify_admins_order(ctx.bot, oid, order_card(o), order_kb(oid))
        if not sent:
            log.warning("Đơn #%s đang chờ nhưng chưa có admin nhận (chưa cấu hình ADMIN_CHAT_IDS).", oid)
        return

    # ---------- Admin duyệt đơn ----------
    if data.startswith(("ad:ok:", "ad:no:")):
        if not has_perm(uid, "deposit"):
            return "⛔ Bạn không có quyền duyệt đơn nạp tiền."
        approve = data.startswith("ad:ok:")
        oid = int(data.split(":")[2])
        here = (q.message.chat_id, q.message.message_id)
        o = decide_order(oid, approve, uid)
        if not o:
            await clear_order_msgs(ctx.bot, oid, also=here)  # đơn đã có người xử lý -> dọn nốt tin còn sót
            return "Đơn này đã được xử lý hoặc không còn hiệu lực."
        await clear_order_msgs(ctx.bot, oid, also=here)  # xóa tin duyệt đơn ở TẤT CẢ admin (cả người vừa bấm)
        try:
            await notify_user_order(ctx.bot, o)
        except TelegramError as e:  # khách chặn bot...: đơn đã chốt, chỉ không báo được
            log.warning("Không báo được kết quả đơn #%s cho khách: %s", oid, e)
        if approve:  # đăng lên box: tên che bớt + số tiền thực nhận
            buyer = reload_user(o["user_id"])
            box_task(ctx, deposit_box_text(buyer["name"] if buyer else "", o["amount"], o["bonus"] or 0))
        return ("~✅ Đã duyệt" if approve else "~❌ Đã từ chối") + f" đơn #{oid} · {money(o['amount'])}"

    # ---------- Game đã mua key ----------
    if data == "mk" or data.startswith("mk:") or data.startswith("mkoff:"):
        await refresh_keys(uid, force=True)  # hỏi sunviw hạn key mới nhất
        if data.startswith("mkoff:"):  # game đang bảo trì: không cho xem link
            e = next((x for x in mk_entries(uid) if x["code"] == data[6:]), None)
            s = mk_games_screen(uid)
            await show(q, ctx, *(s or home_screen(user)))
            if not e:
                return "Key game này đã hết hạn hoặc không còn."
            return f"🔧 {e['name']} đang bảo trì nên chưa xem được link game. Bạn quay lại sau nhé!"
        if data != "mk":
            code = data[3:]
            e = next((x for x in mk_entries(uid) if x["code"] == code), None)
            s = mk_game_screen(uid, code)
            if s:
                try:
                    await show(q, ctx, *s)
                except BadRequest:  # link game bị Telegram từ chối làm nút -> hiện lại không nút link
                    await show(q, ctx, *mk_game_screen(uid, code, with_link=False))
                return
            msg = f"🔧 {e['name']} vừa chuyển sang bảo trì nên chưa xem được link game." if e else "Key game này đã hết hạn hoặc không còn."
        else:
            msg = "Bạn chưa có key nào còn hạn."
        s = mk_games_screen(uid)
        if s:
            await show(q, ctx, *s)
            return msg if data != "mk" else None
        await show(q, ctx, *home_screen(user))  # không còn game nào -> về trang chủ (nút đã tự ẩn)
        return msg

    # ---------- Mua key ----------
    if data == "buy":
        await show(q, ctx, *buy_screen(user))
        return
    if data.startswith("g:"):
        game = db.execute("SELECT * FROM games WHERE code=? AND api=1", (data[2:],)).fetchone()
        if not game or not game["sell"] or not game["online"] or not api_fresh():
            await show(q, ctx, *buy_screen(user))
            return "🔧 Game này vừa offline / bảo trì."
        await show(q, ctx, *game_screen(game))
        return
    if data.startswith("p:"):
        p = db.execute("SELECT * FROM packages WHERE id=?", (int(data[2:]),)).fetchone()
        game = p and db.execute("SELECT * FROM games WHERE code=? AND api=1", (p["game"],)).fetchone()
        if not p or not game or not game["sell"] or not game["online"] or not api_fresh():
            await show(q, ctx, *buy_screen(user))
            return "🔧 Game này vừa offline / bảo trì."
        await show(q, ctx, *confirm_screen(user, p, game, ctx))
        return
    if data.startswith("pc:"):
        parts = data.split(":")  # pc:<id>[:<giá đã xác nhận>]
        pkg_id = int(parts[1])
        if uid in _busy_users:
            return "⏳ Đang xử lý đơn trước của bạn, vui lòng đợi vài giây."
        _busy_users.add(uid)
        try:
            r = reserve_purchase(uid, pkg_id, int(parts[2]) if len(parts) > 2 else None, ctx.user_data.get("key_gift"),
                                 q.message.chat_id, q.message.message_id)
            if r["status"] == "reserved":
                ctx.user_data.pop("key_gift", None)  # gifcode giảm giá (nếu có) đã được giữ cho đơn này; thất bại sẽ tự trả lượt
                await show(q, ctx, f"⏳ <b>Đang tạo key cho bạn...</b>\n{LINE}\nVui lòng đợi vài giây, đừng thoát bot nhé.")
                out = await run_purchase(r["pid"])
                await deliver_purchase(ctx.bot, out)
                if out.get("status") == "failed" and out.get("code") in ("game_off", "price_changed", "no_package"):
                    bg(sync_once(ctx.application))  # danh mục có thể đã đổi -> cập nhật ngay
                return
        finally:
            _busy_users.discard(uid)
        msgs = {
            "pricechg": "🔄 Giá vừa thay đổi (ưu đãi bắt đầu / kết thúc). Vui lòng xem lại rồi xác nhận.",
            "nomoney": "⚠️ Số dư không đủ, vui lòng nạp thêm.",
            "offline": "🔧 Game này vừa offline / bảo trì.",
            "err": "⚠️ Gói không tồn tại.",
        }
        if r["status"] == "offline":
            await show(q, ctx, *buy_screen(reload_user(uid)))
        elif r["status"] == "pricechg":
            p = db.execute("SELECT * FROM packages WHERE id=?", (pkg_id,)).fetchone()
            game = db.execute("SELECT * FROM games WHERE code=?", (p["game"],)).fetchone()
            await show(q, ctx, *confirm_screen(reload_user(uid), p, game, ctx))
        return msgs[r["status"]]

    # ---------- Feedback: khách xác nhận / hủy ----------
    if data.startswith("fbok:"):
        fid = int(data[5:])
        if time.time() - _last_fb.get(uid, 0) < 30:
            return "⏳ Bạn gửi quá nhanh, vui lòng đợi vài giây rồi gửi lại."
        fb = submit_feedback(uid, fid)
        if not fb:
            return "Feedback này đã được gửi hoặc đã hết hiệu lực."
        _last_fb[uid] = time.time()
        chat_id = q.message.chat_id
        await safe_delete(q.message)  # xóa tin xác nhận
        await delete_fb_album(ctx.bot, chat_id, fb)  # xóa album xem trước (nếu nhiều ảnh)
        wait = await ctx.bot.send_message(
            chat_id,
            f"⏳ <b>Vui lòng đợi trong giây lát...</b>\n{LINE}\n"
            f"Feedback của bạn đã được gửi cho admin.\nNếu được duyệt, feedback sẽ được đăng lên box.",
        )
        db.execute("UPDATE feedback SET msg_id=? WHERE id=?", (wait.message_id, fid))
        fb = db.execute("SELECT * FROM feedback WHERE id=?", (fid,)).fetchone()
        sent = await notify_admins_photo(ctx.bot, fb, fb_card(fb), fb_kb(fid))
        if not sent:
            log.warning("Feedback #%s đang chờ nhưng chưa có admin nhận (chưa cấu hình ADMIN_CHAT_IDS).", fid)
        return
    if data.startswith("fbno:"):
        old = db.execute("SELECT * FROM feedback WHERE id=? AND user_id=?", (int(data[5:]), uid)).fetchone()
        if old:
            await delete_fb_album(ctx.bot, q.message.chat_id, old)
        db.execute(
            "UPDATE feedback SET status='canceled' WHERE id=? AND user_id=? AND status='draft'", (int(data[5:]), uid)
        )
        await refresh_keys(uid, timeout=3)
        await show(q, ctx, *home_screen(user))  # xóa tin xác nhận, về trang chủ
        return

    # ---------- Broadcast (admin có quyền broadcast) ----------
    if data.startswith("bc:"):
        if not has_perm(uid, "broadcast"):
            return "⛔ Bạn không có quyền gửi thông báo toàn bot."
        if data == "bc:go":
            await bc_drop(ctx)  # bỏ bản nháp cũ + xóa ảnh xem trước (nếu có)
            await start_prompt(q, ctx, "bc")
            return
        if data == "bc:np":  # gửi thông báo chỉ có ảnh, không kèm chữ
            if not prev_wait or prev_wait.get("type") != "bc_text" or not prev_wait.get("photos"):
                await show(q, ctx, *admin_panel(uid))
                return "Phiên soạn đã hết hạn, hãy soạn lại."
            await bc_preview(ctx, q.message.chat_id, q.message.message_id, prev_wait["photos"], "")
            return
        if data in ("bc:ok", "bc:okb"):  # bc:okb = vừa gửi toàn bot vừa đăng lên box
            d = ctx.user_data.pop("bc_draft", None)
            if not d:
                await show(q, ctx, *admin_panel(uid))
                return "Nội dung đã hết hạn, hãy soạn lại."
            to_box = data == "bc:okb" and NOTIFY_CHAT is not None
            await bc_del_msgs(ctx.bot, d)  # xóa ảnh xem trước ở chat admin cho gọn
            await show(q, ctx, f"📤 <b>Đang gửi thông báo{' + đăng lên box' if to_box else ''}...</b>\n{LINE}\nBạn có thể làm việc khác, bot sẽ báo khi xong.")
            bg(run_bot_broadcast(ctx.bot, q.message.chat_id, q.message.message_id, d["text"], q.from_user.full_name, d["photos"], to_box))
            return

    # ---------- Feedback: admin duyệt / từ chối ----------
    if data.startswith(("fa:ok:", "fa:no:")):
        if not has_perm(uid, "feedback"):
            return "⛔ Bạn không có quyền duyệt feedback."
        approve = data.startswith("fa:ok:")
        fid = int(data.split(":")[2])
        here = (q.message.chat_id, q.message.message_id)
        fb = claim_feedback(fid)
        if not fb:
            if fb_decided(fid):  # đã có người xử lý -> dọn nốt tin còn sót
                await clear_fb_msgs(ctx.bot, fid, also=here)
            return "Feedback này đã được xử lý hoặc không còn hiệu lực."
        if approve:
            try:
                err = await post_feedback_to_box(ctx.bot, fb)
            except Exception:
                db.execute("UPDATE feedback SET status='pending' WHERE id=?", (fid,))
                raise
            if err:  # đăng thất bại -> trả về trạng thái chờ để admin thử lại sau khi sửa cấu hình
                db.execute("UPDATE feedback SET status='pending' WHERE id=?", (fid,))
                return err[:190]
        db.execute(
            "UPDATE feedback SET status=?, handled_by=?, handled_at=? WHERE id=?",
            ("approved" if approve else "rejected", uid, int(time.time()), fid),
        )
        await clear_fb_msgs(ctx.bot, fid, also=here)  # xóa tin yêu cầu feedback ở TẤT CẢ admin (cả người vừa bấm)
        try:
            await notify_user_feedback(ctx.bot, db.execute("SELECT * FROM feedback WHERE id=?", (fid,)).fetchone())
        except TelegramError as e:  # khách chặn bot...: feedback đã chốt, chỉ không báo được
            log.warning("Không báo được kết quả feedback #%s cho khách: %s", fid, e)
        return ("~✅ Đã duyệt & đăng box" if approve else "~❌ Đã từ chối") + f" feedback #{fid}"

    # ---------- Share Tool: khách xem danh sách tool, bấm vào để nhận file ----------
    if data == "tls" or data.startswith("tls:"):
        p = data.split(":")
        await show(q, ctx, *tools_screen(int(p[1]) if len(p) > 1 and p[1].isdigit() else 0))
        return
    if data.startswith("tl:"):
        p = data.split(":")
        if len(p) < 2 or not p[1].isdigit():
            return
        return await tool_send(q, ctx, int(p[1]), int(p[2]) if len(p) > 2 and p[2].isdigit() else 0)
    if data.startswith(TOOL_SESSION_CALLBACKS):
        return await tool_cb(q, ctx, data, user)

    # ---------- Reset thiết bị key ----------
    if data == "rst":
        ctx.user_data.pop("rst_key", None)
        await start_prompt(q, ctx, "rst_key", "home")
        return
    if data == "rst:no":
        ctx.user_data.pop("rst_key", None)
        await show(q, ctx, *home_screen(user))
        return
    if data == "rst:ok":
        return await rst_confirm(q, ctx, uid)

    # ---------- Gifcode / Feedback / Lịch sử ----------
    if data == "gift" or data.startswith("gift:"):  # gift:dep | gift:p:<id> = màn hình sẽ quay lại sau khi nhập mã
        back = data[5:]
        await start_prompt(q, ctx, "gift", back if (back == "dep" or re.fullmatch(r"p:[0-9]+", back)) else "dep")
        return
    if data == "fb":
        await show(q, ctx, *fb_game_screen())
        return
    if data == "fbt" or data.startswith("fbt:"):  # Feedback Tool Free: danh sách tool khách đã dùng
        p = data.split(":")
        await show(q, ctx, *fb_tool_screen(uid, int(p[1]) if len(p) > 1 and p[1].isdigit() else 0))
        return
    if data.startswith("fbu:"):  # khách chọn 1 tool để feedback
        tool = fb_used_tool(uid, int(data[4:])) if data[4:].isdigit() else None
        if not tool:
            await show(q, ctx, *fb_tool_screen(uid))
            return "Tool này không còn trong danh sách."
        await start_prompt(q, ctx, "fb_photo", "fbt", tool=tool["name"])
        return
    if data == "sg":  # khách gửi góp ý (chữ) -> vào hòm thư admin
        await start_prompt(q, ctx, "sg_text")
        return
    if data.startswith("fbg:"):
        code = data[4:]
        if tool_games_all():
            t = tool_game(code)
            ok = bool(t and not t["is_off"])
            why = f"🔧 {t['name']} đang bảo trì, tạm thời chưa nhận feedback." if t else "Game này không còn trong danh sách."
        else:
            ok = code in FB_GAMES if FB_GAMES else bool(db.execute("SELECT 1 FROM games WHERE code=? AND api=1 AND sell=1", (code,)).fetchone())
            why = "Game này không còn trong danh sách."
        if not ok:
            await show(q, ctx, *fb_game_screen())
            return why
        await start_prompt(q, ctx, "fb_photo", game=code)
        return
    if data == "hist" or data.startswith("hist:"):  # hist:<số ngày>:<trang>
        p = data.split(":")
        days = int(p[1]) if len(p) > 1 and p[1].isdigit() else 1
        page = int(p[2]) if len(p) > 2 and p[2].isdigit() else 0
        await show(q, ctx, *history_screen(user, days, page))
        return


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not q or not q.message:
        return
    alert = None
    try:
        alert = await route(q, ctx, q.data or "")
    except Exception:
        log.exception("Lỗi xử lý nút %s", q.data)
        alert = "⚠️ Có lỗi xảy ra, vui lòng thử lại."
    toast = bool(alert) and alert.startswith("~")
    if toast:
        alert = alert[1:]
    try:
        await q.answer(alert, show_alert=bool(alert) and not toast)
    except TelegramError:
        pass


# ============================== NHẬP TEXT (số tiền / gifcode / feedback) ==============================

_last_fb = {}
_last_sg = {}


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.message
    st = ctx.user_data.get("await")
    await safe_delete(m)  # giữ khung chat gọn, chỉ có 1 tin nhắn giao diện
    if not st:
        return
    user = get_user(m.from_user)
    uid, chat, mid = user["id"], st["chat"], st["msg"]
    if user["banned"] and not is_admin(uid):
        return
    text = (m.text or "").strip()
    if st["type"] == "wiz":  # admin (có quyền) đang nhập chữ trong wizard tạo ưu đãi / gifcode
        w = ctx.user_data.get("wiz")
        if w and w.get("uid") == uid and has_perm(uid, w["kind"]):
            await wiz_text(ctx, st, text)
        return
    if st["type"] == "tool_in":  # khách đang nhập dữ liệu cho tool HTML (Share Tool)
        return await tool_text_in(ctx, uid, st, text)
    back = st.get("back") or PROMPT_BACK[st["type"]]
    kb_back = bc_text_kb() if st["type"] == "bc_text" else K([[B("⬅️ Quay lại", callback_data=back)]])

    async def err(msg):
        await edit_or_send(ctx.bot, chat, mid, f"{prompt_of(st)}\n\n{msg}", kb_back)

    if st["type"] in ("tool_file", "tool_name", "tool_ren", "tool_upd"):  # Share Tool: admin chính đặt tên (thêm mới / đổi tên)
        if not is_main(uid):
            return
        if st["type"] == "tool_file":
            return await err("⚠️ Cần gửi <b>FILE</b> trước, sau đó mới đặt tên.")
        if st["type"] == "tool_upd":
            return await err("⚠️ Cần gửi file <b>.html</b> mới (dạng File / Document).")
        name = " ".join(text.split())
        if not name:
            return await err("⚠️ Hãy gõ tên tool bằng chữ.")
        if len(name) > TOOL_NAME_MAX:
            return await err(f"⚠️ Tên quá dài ({len(name)}/{TOOL_NAME_MAX} ký tự). Hãy rút gọn.")
        me = st.get("tid") or 0
        if any(r["name"].casefold() == name.casefold() for r in db.execute("SELECT name FROM share_tools WHERE id<>?", (me,))):
            return await err(f"⚠️ Đã có tool tên <b>{esc(name)}</b>. Hãy đặt tên khác.")
        ctx.user_data.pop("await", None)
        now = int(time.time())
        if st["type"] == "tool_name":
            cur = db.execute(
                "INSERT INTO share_tools(name,file_id,file_unique_id,file_name,file_size,mime,added_by,created,updated,kind,html,schema) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (name, st["fid"], st.get("fuid"), st.get("fname"), st.get("fsize") or 0, st.get("mime"), uid, now, now,
                 st.get("kind") or "file", st.get("html"), st.get("schema")),
            )
            tool = db.execute("SELECT * FROM share_tools WHERE id=?", (cur.lastrowid,)).fetchone()
            await edit_or_send(  # tool đã lưu, khách thấy ngay; hỏi tiếp có thông báo lên box không
                ctx.bot, chat, mid,
                *tool_box_screen(tool, 0, f"✅ Đã thêm tool <b>{esc(name)}</b> — khách thấy ngay ở trang chủ" + (" và dùng được luôn trong bot." if st.get("kind") == "html" else ".")),
            )
            return
        else:
            ok = db.execute("UPDATE share_tools SET name=?, updated=? WHERE id=?", (name, now, me)).rowcount
            note, page = (f"✅ Đã đổi tên thành <b>{esc(name)}</b>" if ok else "⚠️ Tool này không còn nữa."), st.get("page", 0)
        await edit_or_send(ctx.bot, chat, mid, *tools_admin_screen(page, note))
        return

    if st["type"] in ("bc", "bc_text"):  # admin (quyền broadcast) soạn thông báo toàn bot (chữ, có thể kèm ảnh) -> xem trước -> xác nhận
        if not has_perm(uid, "broadcast"):
            return
        if not text:
            return await err("⚠️ Hãy gõ nội dung thông báo bằng chữ.")
        if len(text) > BC_MAX:
            return await err(f"⚠️ Quá dài ({len(text)}/{BC_MAX} ký tự). Hãy rút gọn.")
        await bc_preview(ctx, chat, mid, st.get("photos") or [], text)
        return

    if st["type"] == "sg_reply":  # admin (quyền mail) soạn trả lời 1 góp ý -> xem trước -> xác nhận (chỉ gửi cho đúng khách đó)
        if not has_perm(uid, "mail"):
            return
        if not text:
            return await err("⚠️ Hãy gõ nội dung trả lời bằng chữ.")
        if len(text) > SG_REPLY_MAX:
            return await err(f"⚠️ Quá dài ({len(text)}/{SG_REPLY_MAX} ký tự). Hãy rút gọn.")
        scr = sg_reply_confirm(st.get("sid"), text, st.get("flt", "n"), st.get("page", 0))
        ctx.user_data.pop("await", None)
        if not scr:
            await edit_or_send(ctx.bot, chat, mid, "⚠️ Góp ý này không còn trong hòm thư.", K([[B("⬅️ Hòm thư", callback_data="adm:mail")]]))
            return
        ctx.user_data["sg_draft"] = {"sid": st["sid"], "text": text}
        await edit_or_send(ctx.bot, chat, mid, *scr)
        return

    if st["type"] == "cm_find":  # admin (quyền customers) tìm khách
        if not has_perm(uid, "customers"):
            return
        found = cm_search(text)
        if not found:
            return await err("⚠️ Không tìm thấy khách nào. Thử ID, @username hoặc tên khác.")
        ctx.user_data.pop("await", None)
        if len(found) == 1:
            await refresh_keys(found[0]["id"], timeout=4)
            t, kb = cm_card(found[0]["id"], is_main(uid))
        else:
            t, kb = cm_found_screen(found)
        await edit_or_send(ctx.bot, chat, mid, t, kb)
        return
    if st["type"] in ("cm_add", "cm_sub"):  # admin chính nhập số tiền cộng / trừ -> màn xác nhận
        if not is_main(uid):
            return
        tid, sub = st.get("target"), st["type"] == "cm_sub"
        tu = reload_user(tid) if tid else None
        if not tu:
            ctx.user_data.pop("await", None)
            await edit_or_send(ctx.bot, chat, mid, "⚠️ Không tìm thấy khách này.", K([[B("⬅️ Quản lý khách", callback_data="adm:cm")]]))
            return
        amount = parse_amount(text)
        if amount is None or amount < 1:
            return await err("⚠️ <b>Số tiền không hợp lệ.</b> Hãy nhập lại, ví dụ <code>50000</code>.")
        if amount > CM_ADJ_MAX:
            return await err(f"⚠️ Tối đa <b>{money(CM_ADJ_MAX)}</b> mỗi lần. Hãy nhập lại.")
        if sub and amount > tu["balance"]:
            return await err(f"⚠️ Khách chỉ còn <b>{money(tu['balance'])}</b>, không trừ được {money(amount)}.")
        ctx.user_data.pop("await", None)
        delta = -amount if sub else amount
        tok = cm_new_token(uid, tid, delta)
        after = tu["balance"] + delta
        await edit_or_send(
            ctx.bot, chat, mid,
            f"{'➖ TRỪ TIỀN' if sub else '➕ CỘNG TIỀN'} — <b>XÁC NHẬN</b>\n{LINE}\n"
            f"👤 Khách: <b>{esc(tu['name'])}</b> · <code>{tid}</code>\n"
            f"💲 Số dư hiện tại: <b>{money(tu['balance'])}</b>\n"
            f"{'➖' if sub else '➕'} Số tiền: <b>{money(amount)}</b>\n"
            f"💲 Số dư sau khi {'trừ' if sub else 'cộng'}: <b>{money(after)}</b>\n{LINE}\n"
            f"<i>Khách sẽ nhận được thông báo và giao dịch ghi vào lịch sử số dư của họ.</i>",
            K([[B("✅ Xác nhận", callback_data=f"adm:cmy:{tok}"), B("❌ Hủy", callback_data=f"adm:cmv:{tid}")]]),
        )
        return

    if st["type"] == "amount":
        amount = parse_amount(text)
        if amount is None:
            return await err("⚠️ <b>Số tiền không hợp lệ.</b> Hãy nhập lại, ví dụ <code>50000</code>.")
        if amount < MIN_DEPOSIT:
            return await err(f"⚠️ <b>Nạp tối thiểu {money(MIN_DEPOSIT)}.</b> Hãy nhập lại.")
        if amount > MAX_DEPOSIT:
            return await err(f"⚠️ <b>Nạp tối đa {money(MAX_DEPOSIT)}.</b> Hãy nhập lại.")
        ctx.user_data.pop("await", None)
        await delete_by_id(ctx.bot, chat, mid)
        await open_qr(ctx.bot, chat, uid, amount, ctx.user_data.pop("dep_gift", None))

    elif st["type"] == "rst_key":  # khách dán key -> bot hỏi sunviw: key có trong database không
        if rst_blocked(uid):
            return await err("⛔ Bạn nhập sai quá nhiều lần. Vui lòng thử lại sau 10 phút.")
        key = re.sub(r"[^A-Za-z0-9-]", "", text).upper()
        if not re.fullmatch(r"[A-Z0-9]{2,10}(-[A-Z0-9]{2,8}){2,6}", key):
            return await err("⚠️ <b>Key không đúng định dạng.</b> Hãy dán lại nguyên key (dạng <code>LC79-XXXX-XXXX-XXXX-XXXX</code>).")
        try:
            info = await asyncio.wait_for(api.call("keycheck", {"tg": uid, "key": key}), 12)
        except Exception as e:  # noqa: BLE001 — mất liên lạc / sunviw bản cũ chưa có thao tác này
            log.warning("Kiểm tra key reset (khách %s) lỗi: %s", uid, e)
            return await err("⚠️ Chưa kết nối được server key lúc này. Thử lại sau ít phút nhé.")
        if not isinstance(info, dict):
            return await err("⚠️ Server trả lời không hợp lệ, thử lại sau.")
        if not info.get("ok"):
            if info.get("code") == "not_found":
                _rst_fails.setdefault(uid, []).append(time.time())
                return await err("❌ <b>Không tìm thấy key này</b> trong hệ thống. Kiểm tra lại key rồi dán lại.")
            return await err("⚠️ Server chưa xử lý được, thử lại sau ít phút nhé.")
        ctx.user_data.pop("await", None)
        if info.get("can"):
            ctx.user_data["rst_key"] = {"key": key, "t": time.time()}
        else:
            ctx.user_data.pop("rst_key", None)
        await edit_or_send(ctx.bot, chat, mid, *rst_found(info, key))

    elif st["type"] == "gift":
        if gift_blocked(uid):
            return await err("⛔ Bạn nhập sai quá nhiều lần. Vui lòng thử lại sau 10 phút.")
        r = redeem_gift(uid, text)
        if r["status"] == "gift_key":  # gifcode tặng key: sunviw sinh key rồi gửi (kèm thời hạn + link game)
            ctx.user_data.pop("await", None)
            db.execute("UPDATE purchases SET chat_id=?, msg_id=? WHERE id=?", (chat, mid, r["pid"]))
            await edit_or_send(ctx.bot, chat, mid, f"⏳ <b>Đang tạo key cho bạn...</b>\n{LINE}\nVui lòng đợi vài giây.", None)
            out = await run_purchase(r["pid"])
            await deliver_purchase(ctx.bot, out, back)
            return
        if r["status"] in ("ok", "deferred"):
            ctx.user_data.pop("await", None)
            if r["status"] == "deferred":  # nạp tặng thêm % / giảm giá key: ghi nhớ, tự áp dụng ở đơn kế tiếp
                g = r["g"]
                ctx.user_data["dep_gift" if g["kind"] == "dep_pct" else "key_gift"] = g["code"]
                body = f"{gift_reward_text(g)}\n{GIFT_HINT[g['kind']]}"
            else:
                body = r["text"]
            await edit_or_send(
                ctx.bot, chat, mid,
                f"🎉 <b>NHẬP GIFCODE THÀNH CÔNG</b>\n{LINE}\n{body}",
                K(
                    [
                        [B("🎁 Nhập mã khác", callback_data=f"gift:{back}"), B("⬅️ Quay lại", callback_data=back)],
                        [B("🏠 Trang chủ", callback_data="home")],
                    ]
                ),
            )
            return
        errs = {
            "invalid": "❌ <b>Gifcode không tồn tại.</b> Kiểm tra lại rồi nhập lại.",
            "used_up": "❌ <b>Gifcode này đã hết lượt sử dụng.</b>",
            "already": "❌ <b>Bạn đã dùng gifcode này rồi.</b>",
            "batch_limit": "⛔ <b>Quá giới hạn nhập gifcode!</b>\nMỗi người chỉ được nhập <b>1 mã</b> trong cùng 1 lô, bạn đã nhập 1 mã của lô này rồi. Gifcode ở lô khác vẫn nhập bình thường.",
            "nostock": "⚠️ <b>Gifcode hợp lệ nhưng gói key này không còn.</b> Vui lòng liên hệ CSKH.",
            "offline": "🔧 <b>Game của gifcode này đang offline / bảo trì.</b> Gifcode chưa bị trừ lượt — bạn nhập lại khi game online nhé.",
        }
        if r["status"] in ("invalid", "used_up"):
            _gift_fails.setdefault(uid, []).append(time.time())
        await err(errs[r["status"]])
    elif st["type"] == "fb_photo":
        await err("⚠️ <b>Cần gửi ẢNH</b> kèm nội dung (viết nội dung ở phần chú thích của ảnh).")

    elif st["type"] == "fb_text":
        if not text:
            return await err("⚠️ Hãy gõ nội dung feedback bằng chữ.")
        await fb_preview(ctx, user, chat, mid, st.get("photos") or [], text, st.get("game"), st.get("tool"))

    elif st["type"] == "sg_text":  # góp ý riêng cho admin -> lưu vào hòm thư (admin tự vào Bảng admin để đọc)
        if not text:
            return await err("⚠️ Hãy gõ nội dung góp ý bằng chữ.")
        if len(text) > SG_MAX:
            return await err(f"⚠️ Quá dài ({len(text)}/{SG_MAX} ký tự). Hãy rút gọn.")
        wait = SG_COOLDOWN - (time.time() - _last_sg.get(uid, 0))
        if wait > 0:
            return await err(f"⏳ Bạn gửi hơi nhanh, đợi {int(wait) + 1} giây rồi gửi lại nhé.")
        sent_today = db.execute(
            "SELECT COUNT(*) FROM suggestions WHERE user_id=? AND at>?", (uid, int(time.time()) - 86400)
        ).fetchone()[0]
        if sent_today >= SG_PER_DAY:
            return await err(f"⛔ Hôm nay bạn đã gửi tối đa {SG_PER_DAY} góp ý. Mai gửi tiếp nhé!")
        ctx.user_data.pop("await", None)
        _last_sg[uid] = time.time()
        db.execute("INSERT INTO suggestions(user_id,text,at) VALUES(?,?,?)", (uid, text, int(time.time())))
        await edit_or_send(
            ctx.bot, chat, mid,
            f"✅ <b>ĐÃ GỬI GÓP Ý</b>\n{LINE}\nCảm ơn bạn! Góp ý đã được chuyển tới admin.",
            K([[B("📮 Gửi thêm", callback_data="sg"), B("🏠 Trang chủ", callback_data="home")]]),
        )


# ============================== SHARE TOOL (admin chính gửi file + đặt tên -> khách bấm tên để nhận / tải xuống) ==============================


def _short(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def tools_count():
    return db.execute("SELECT COUNT(*) FROM share_tools").fetchone()[0]


def _page_nav(prefix, page, pages):
    nav = []
    if page > 0:
        nav.append(B("◀️ Trước", callback_data=f"{prefix}:{page - 1}"))
    nav.append(B(f"{page + 1}/{pages}", callback_data=f"{prefix}:{page}"))
    if page < pages - 1:
        nav.append(B("Sau ▶️", callback_data=f"{prefix}:{page + 1}"))
    return nav


def tools_screen(page=0):
    """Khách: danh sách tên tool (mới nhất lên đầu), bấm tên để nhận file."""
    total = tools_count()
    pages = max(1, -(-total // TOOLS_PER_PAGE))
    page = min(max(page, 0), pages - 1)
    rows = db.execute(
        "SELECT id, name FROM share_tools ORDER BY id DESC LIMIT ? OFFSET ?", (TOOLS_PER_PAGE, page * TOOLS_PER_PAGE)
    ).fetchall()
    if not rows:
        return f"🧰 <b>SHARE TOOL</b>\n{LINE}\n<i>Hiện chưa có tool nào được chia sẻ.</i>", back_home_kb()
    text = (
        f"🧰 <b>SHARE TOOL</b>\n{LINE}\n"
        f"📦 Đang chia sẻ: <b>{total}</b> tool\n{LINE}\n"
        f"Bấm vào tên tool để dùng 👇"
    )
    kb = [[B(f"🧰 {_short(r['name'], TOOL_NAME_MAX)}", callback_data=f"tl:{r['id']}:{page}")] for r in rows]
    if pages > 1:
        kb.append(_page_nav("tls", page, pages))
    kb.append([B("🏠 Trang chủ", callback_data="home")])
    return text, K(kb)


async def tool_send(q, ctx, tid, page=0):
    """Khách bấm 1 tool: gửi file (tên tool admin đặt nằm ở chú thích, bấm vào file để tải xuống)."""
    t = db.execute("SELECT * FROM share_tools WHERE id=?", (tid,)).fetchone()
    if not t:
        await show(q, ctx, *tools_screen(page))
        return "Tool này không còn nữa."
    if (t["kind"] or "file") == "html":  # tool chạy trực tiếp trong bot
        return await tool_begin(q, ctx, t, page)
    cap = (
        f"🧰 <b>{esc(t['name'])}</b>\n{LINE}\n"
        f"📎 {esc(_short(t['file_name'], 60))} · {fmt_size(t['file_size'])}\n"
        f"🕒 Đăng: {fmt_time(t['created'])}\n\n"
        f"<i>Chạm vào file ở trên để tải xuống.</i>"
    )
    kb = K([[B("⬅️ Share Tool", callback_data=f"tls:{page}"), B("🏠 Trang chủ", callback_data="home")]])
    try:
        await ctx.bot.send_document(q.message.chat_id, t["file_id"], caption=cap, reply_markup=kb)
    except TelegramError:
        log.exception("Không gửi được file Share Tool #%s", tid)
        return "⚠️ Không gửi được file này, vui lòng báo admin."
    now = int(time.time())  # ghi nhận khách này đã nhận file (mỗi lần bấm +1 lượt)
    db.execute(
        "INSERT INTO share_tool_dl(tool_id,user_id,cnt,first_at,last_at) VALUES(?,?,1,?,?) "
        "ON CONFLICT(tool_id,user_id) DO UPDATE SET cnt=cnt+1, last_at=excluded.last_at",
        (tid, q.from_user.id, now, now),
    )
    await safe_delete(q.message)  # thay tin danh sách bằng tin file (giữ khung chat gọn)


def tool_box_text(t, bot_user=None):
    """Tin công khai khi admin chọn thông báo tool mới lên box. KHÔNG kèm file: khách vào bot để lấy (nên vẫn thống kê được ai đã tải)."""
    where = f"<b>@{esc(bot_user)}</b>" if bot_user else "bot"
    return (
        f"🧰 <b>TOOL MỚI</b>\n{LINE}\n"
        f"📦 Tên tool: <b>{esc(t['name'])}</b>\n"
        + ("" if (t["kind"] or "file") == "html" else f"📎 {esc(_short(t['file_name'], 40))} · {fmt_size(t['file_size'])}\n")
        + f"🕐 {fmt_time(time.time())}\n{LINE}\n"
        + (f"👉 Vào {where} → 🧰 <b>Share Tool</b> → chọn <b>{esc(t['name'])}</b> để dùng ngay"
           if (t["kind"] or "file") == "html"
           else f"👉 Vào {where} → 🧰 <b>Share Tool</b> → chọn <b>{esc(t['name'])}</b> để tải về")
    )


def tool_box_screen(t, page=0, note=""):
    """Sau khi thêm tool: hỏi admin có thông báo lên box không."""
    warn = (
        ""
        if NOTIFY_CHAT is not None
        else "\n\n⚠️ <i>Chưa cấu hình box (FEEDBACK_CHAT_ID / NOTIFY_CHAT_ID) — nếu chọn thông báo thì bot cũng chưa đăng được.</i>"
    )
    text = (
        (f"{note}\n\n" if note else "")
        + f"📢 <b>THÔNG BÁO LÊN BOX?</b>\n{LINE}\n"
        + f"🧰 <b>{esc(t['name'])}</b> · {'⚡ chạy trong bot' if (t['kind'] or 'file') == 'html' else fmt_size(t['file_size'])}\n{LINE}\n"
        + "Có <b>thông báo tool này lên box</b> không?\n"
        + "<i>Thông báo: box nhận tin TOOL MỚI kèm tên tool và hướng dẫn vào bot để dùng. File không đăng ở box, "
        + "khách dùng qua bot nên vẫn xem được ai đã dùng.\n"
        + "Không thông báo: bot chỉ lưu tool, khách thấy ở mục Share Tool.</i>"
        + warn
    )
    kb = K(
        [
            [B("📢 Thông báo lên box", callback_data=f"adm:sh:box:{t['id']}:{page}")],
            [B("🔒 Không thông báo", callback_data=f"adm:sh:skip:{t['id']}:{page}")],
        ]
    )
    return text, kb


def tools_admin_screen(page=0, note=""):
    """Admin chính: danh sách tool + thêm / đổi tên / xóa."""
    total = tools_count()
    pages = max(1, -(-total // TOOLS_ADM_PER_PAGE))
    page = min(max(page, 0), pages - 1)
    rows = db.execute(
        "SELECT t.*, (SELECT COUNT(*) FROM share_tool_dl d WHERE d.tool_id=t.id) AS n_user, "
        "(SELECT COALESCE(SUM(cnt),0) FROM share_tool_dl d WHERE d.tool_id=t.id) AS n_dl "
        "FROM share_tools t ORDER BY t.id DESC LIMIT ? OFFSET ?",
        (TOOLS_ADM_PER_PAGE, page * TOOLS_ADM_PER_PAGE),
    ).fetchall()
    out, btns = [], []
    for t in rows:
        is_html = (t["kind"] or "file") == "html"
        if is_html:
            sc = tool_schema(t)
            acts = [a["text"] for a in sc.get("actions", []) if not a.get("secondary")]
            kind_line = (
                f"      ⚡ Chạy trong bot · <b>{len(sc.get('fields', []))}</b> ô nhập · nút: "
                f"{esc(_short(', '.join(acts), 50)) if acts else 'tự tính khi nhập'} · {fmt_time(t['created'])}\n"
            )
        else:
            kind_line = f"      📎 {esc(_short(t['file_name'], 40))} · {fmt_size(t['file_size'])} · {fmt_time(t['created'])}\n"
        out.append(
            f"🧰 <code>#{t['id']}</code> <b>{esc(t['name'])}</b>\n"
            + kind_line
            + f"      📥 <b>{t['n_user']}</b> khách đã {'dùng' if is_html else 'tải'} · {t['n_dl']} lượt" + (" · 📢 đã báo box" if t["boxed"] else "")
        )
        row = [
            B(f"👥 #{t['id']} ({t['n_user']})", callback_data=f"adm:sh:dl:{t['id']}:{page}:0"),
            B(f"✏️ #{t['id']}", callback_data=f"adm:sh:ren:{t['id']}:{page}"),
        ]
        if is_html:
            row.append(B(f"🔄 #{t['id']}", callback_data=f"adm:sh:upd:{t['id']}:{page}"))
        row.append(B(f"🗑 #{t['id']}", callback_data=f"adm:sh:del:{t['id']}:{page}"))
        btns.append(row)
    body = "\n".join(out) if out else "<i>Chưa có tool nào. Bấm ➕ Thêm Tool để gửi file .html đầu tiên.</i>"
    text = (
        (f"{note}\n\n" if note else "")
        + f"📤 <b>SHARE TOOL</b> · {total} tool\n{LINE}\n{body}\n{LINE}\n"
        + "<i>Khách bấm 🧰 Share Tool ở trang chủ → chọn tên tool → nhập dữ liệu → bot chạy tool và trả kết quả.</i>\n"
        + "<i>👥 xem ai đã dùng · ✏️ đổi tên · 🔄 thay file HTML mới · 🗑 xóa</i>"
    )
    btns.append([B("➕ Thêm Tool", callback_data="adm:sh:add")])
    if pages > 1:
        btns.append(_page_nav("adm:sh", page, pages))
    btns.append([B("⬅️ Bảng admin", callback_data="adm")])
    return text, K(btns)


def tool_dl_screen(tid, page=0, dpage=0):
    """Admin chính: những khách đã nhận file của 1 tool (lần tải gần nhất lên đầu). None nếu tool không còn."""
    t = db.execute("SELECT * FROM share_tools WHERE id=?", (tid,)).fetchone()
    if not t:
        return None
    tot = db.execute("SELECT COUNT(*), COALESCE(SUM(cnt),0) FROM share_tool_dl WHERE tool_id=?", (tid,)).fetchone()
    n_user, n_dl = tot[0], tot[1]
    pages = max(1, -(-n_user // TOOL_DL_PER_PAGE))
    dpage = min(max(dpage, 0), pages - 1)
    rows = db.execute(
        "SELECT d.user_id, d.cnt, d.first_at, d.last_at, u.name, u.username FROM share_tool_dl d "
        "LEFT JOIN users u ON u.id=d.user_id WHERE d.tool_id=? ORDER BY d.last_at DESC, d.user_id LIMIT ? OFFSET ?",
        (tid, TOOL_DL_PER_PAGE, dpage * TOOL_DL_PER_PAGE),
    ).fetchall()
    lines = []
    for i, r in enumerate(rows, dpage * TOOL_DL_PER_PAGE + 1):
        un = f" · @{esc(r['username'])}" if r["username"] else ""
        again = f" · <b>{r['cnt']}</b> lần" if r["cnt"] > 1 else ""
        lines.append(
            f"{i}. <b>{esc(r['name'] or 'Khách')}</b>{un}\n"
            f"      🆔 <code>{r['user_id']}</code>{again} · gần nhất {fmt_time(r['last_at'])}"
        )
    body = "\n".join(lines) if lines else "<i>Chưa có khách nào tải tool này.</i>"
    text = (
        f"👥 <b>AI ĐÃ TẢI TOOL</b>\n{LINE}\n"
        f"🧰 <b>{esc(t['name'])}</b> <code>#{tid}</code>\n"
        f"📥 <b>{n_user}</b> khách · <b>{n_dl}</b> lượt tải\n{LINE}\n"
        f"{body}\n{LINE}\n"
        f"<i>Tính khi bot đã gửi file cho khách (Telegram không báo khách có bấm tải về máy hay không).</i>"
    )
    kb = []
    if pages > 1:
        kb.append(_page_nav(f"adm:sh:dl:{tid}:{page}", dpage, pages))
    kb.append([B("⬅️ Danh sách tool", callback_data=f"adm:sh:{page}")])
    return text, K(kb)


async def tool_admin_route(q, ctx, data, uid):
    p = data.split(":")  # adm:sh:<trang> | adm:sh:add | adm:sh:ren|del|ydel|box|skip:<id>:<trang> | adm:sh:dl:<id>:<trang>:<trang khách>
    sub = p[2] if len(p) > 2 else "0"
    if sub.isdigit():
        await show(q, ctx, *tools_admin_screen(int(sub)))
        return
    if sub == "add":
        await start_prompt(q, ctx, "tool_file", "adm:sh:0")
        return
    tid = int(p[3]) if len(p) > 3 and p[3].isdigit() else 0
    page = int(p[4]) if len(p) > 4 and p[4].isdigit() else 0
    t = db.execute("SELECT * FROM share_tools WHERE id=?", (tid,)).fetchone()
    if not t:
        await show(q, ctx, *tools_admin_screen(page))
        return "Tool này không còn nữa."
    if sub == "skip":
        await show(q, ctx, *tools_admin_screen(page, "🔒 Không thông báo lên box."))
        return
    if sub == "box":
        # giữ chỗ trước (chống bấm đúp -> đăng trùng); đăng không được thì trả lại để admin thử lại sau khi sửa cấu hình
        if not db.execute("UPDATE share_tools SET boxed=? WHERE id=? AND COALESCE(boxed,0)=0", (int(time.time()), tid)).rowcount:
            await show(q, ctx, *tools_admin_screen(page, "📢 Tool này đã được thông báo lên box rồi."))
            return
        posted = False
        try:
            posted = await post_box(ctx.bot, tool_box_text(t, await bot_username(ctx.bot)))
        finally:
            if not posted:
                db.execute("UPDATE share_tools SET boxed=0 WHERE id=?", (tid,))
        if not posted:
            note = "⚠️ Chưa đăng được lên box (chưa cấu hình FEEDBACK_CHAT_ID / NOTIFY_CHAT_ID, hoặc bot chưa có quyền gửi tin)."
            await show(q, ctx, *tool_box_screen(t, page, note))
            return
        await show(q, ctx, *tools_admin_screen(page, "📢 Đã thông báo tool lên box."))
        return
    if sub == "dl":
        dpage = int(p[5]) if len(p) > 5 and p[5].isdigit() else 0
        await show(q, ctx, *tool_dl_screen(tid, page, dpage))
        return
    if sub == "ren":
        await start_prompt(q, ctx, "tool_ren", f"adm:sh:{page}", tid=tid, page=page)
        return
    if sub == "upd":
        if (t["kind"] or "file") != "html":
            return "Chỉ tool HTML mới cập nhật file được. Tool dạng file thì xóa rồi thêm lại."
        await start_prompt(q, ctx, "tool_upd", f"adm:sh:{page}", tid=tid, page=page)
        return
    if sub == "del":
        text = (
            f"🗑 <b>XÓA TOOL?</b>\n{LINE}\n"
            f"🧰 <b>{esc(t['name'])}</b>\n📎 {esc(_short(t['file_name'], 40))} · {fmt_size(t['file_size'])}\n{LINE}\n"
            f"⚠️ <i>Khách sẽ không thấy tool này nữa và danh sách người đã dùng / tải cũng bị xóa. Muốn đăng lại phải gửi file lại.</i>"
        )
        await show(
            q, ctx, text,
            K([[B("✅ Xóa", callback_data=f"adm:sh:ydel:{tid}:{page}"), B("⬅️ Hủy", callback_data=f"adm:sh:{page}")]]),
        )
        return
    if sub == "ydel":
        db.execute("DELETE FROM share_tools WHERE id=?", (tid,))
        db.execute("DELETE FROM share_tool_dl WHERE tool_id=?", (tid,))
        await show(q, ctx, *tools_admin_screen(page))
        return "~🗑 Đã xóa tool."


TOOL_PACKAGE_JSON = '{"name":"bot-tool-runner","version":"1.0.0","private":true,"dependencies":{"jsdom":"^24.1.3"}}\n'
_tool_ready = False
_tool_setup_lock = None


async def tool_setup():
    """Chuẩn bị môi trường chạy tool HTML: ghi tool_runner.js ra đĩa + tự cài jsdom bằng npm (lần đầu).
    Trả None nếu sẵn sàng, hoặc chuỗi mô tả lỗi."""
    global _tool_ready, _tool_setup_lock
    if _tool_ready:
        return None
    if _tool_setup_lock is None:
        _tool_setup_lock = asyncio.Lock()
    async with _tool_setup_lock:
        if _tool_ready:
            return None
        if TOOL_RUNNER_CUSTOM:  # admin tự quản lý runner riêng
            _tool_ready = os.path.exists(TOOL_RUNNER)
            return None if _tool_ready else f"Không thấy file runner: {TOOL_RUNNER}"
        if not shutil.which(TOOL_NODE):
            return f"Server chưa cài Node.js (không tìm thấy lệnh “{TOOL_NODE}”). Cài Node.js (khuyên bản 22 trở lên) rồi khởi động lại bot."
        os.makedirs(TOOL_DIR, exist_ok=True)
        for name, content in (("tool_runner.js", TOOL_RUNNER_JS), ("package.json", TOOL_PACKAGE_JSON)):
            fp = os.path.join(TOOL_DIR, name)
            try:
                old = open(fp, encoding="utf-8").read() if os.path.exists(fp) else None
                if old != content:
                    with open(fp, "w", encoding="utf-8") as f:
                        f.write(content)
            except OSError as e:
                return f"Không ghi được {fp}: {e}"
        if not os.path.exists(os.path.join(TOOL_DIR, "node_modules", "jsdom", "package.json")):
            npm = shutil.which(os.getenv("TOOL_NPM", "").strip() or "npm")
            if not npm:
                return "Server chưa có npm (đi kèm Node.js) nên bot không tự cài được thư viện jsdom."
            log.info("🧰 Share Tool: đang cài jsdom (chỉ lần đầu, cần mạng)...")
            try:
                proc = await asyncio.create_subprocess_exec(
                    npm, "install", "--omit=dev", "--no-audit", "--no-fund", "--loglevel=error",
                    cwd=TOOL_DIR, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
                _o, e = await asyncio.wait_for(proc.communicate(), 300)
            except (OSError, asyncio.TimeoutError) as ex:
                return f"Không cài được jsdom tự động: {ex or 'quá thời gian'}"
            if proc.returncode != 0 or not os.path.exists(os.path.join(TOOL_DIR, "node_modules", "jsdom", "package.json")):
                return "Không cài được jsdom tự động: " + _short(e.decode("utf-8", "replace"), 300)
            log.info("🧰 Share Tool: đã cài xong jsdom.")
        _tool_ready = True
        return None


async def tool_warmup():
    err = await tool_setup()
    if err:
        log.error("🧰 Share Tool HTML chưa dùng được: %s", err)


TOOL_RUNNER_JS = r'''#!/usr/bin/env node
/*
 * tool_runner.js — chạy file HTML (Share Tool) trong sandbox jsdom cho bot.
 *
 * KHÔNG viết lại logic: chính JavaScript trong file HTML được chạy y như trình duyệt
 * (kể cả thuật toán dự đoán, hàm tính toán, onclick="...", addEventListener...).
 * Bot chỉ làm 3 việc: (1) đọc cấu trúc trang để biết tool cần nhập gì,
 * (2) điền dữ liệu khách rồi bấm nút, (3) lấy phần giao diện vừa thay đổi làm kết quả.
 *
 * Giao tiếp: đọc 1 JSON từ stdin, in 1 JSON ra stdout.
 *   {"mode":"inspect","html":"..."}
 *   {"mode":"run","html":"...","values":{"<key>":"..."},"action":"<key nút>"}
 *
 * Giới hạn an toàn: không mở file, mặc định không gọi mạng (fetch / XHR / WebSocket bị chặn;
 * đặt TOOL_ALLOW_NET=1 nếu tool cần gọi API công khai). Thư viện <script src> chỉ nạp từ CDN phổ biến
 * (cdnjs, jsdelivr, unpkg, jquery, googleapis) và cache trong thư mục tạm.
 * Bên Python còn đặt timeout + giới hạn RAM cho tiến trình này.
 */
"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");
const crypto = require("crypto");
const { JSDOM, VirtualConsole, ResourceLoader } = require("jsdom");

// ------------------------------------------------------------------ cấu hình
const TIME_SCALE = 10; // setTimeout/setInterval >= 300ms được chạy nhanh gấp 10 lần (tool có "đang phân tích..." 3s chỉ mất ~0.3s)
const LOAD_TIMEOUT = 6000;
const RUN_TIMEOUT = 10000; // tối đa chờ tool xử lý sau khi bấm
const QUIET_MS = 220; // giao diện đứng yên ngần này ms mới coi là xong
const RESULT_MAX = 3500;
const CARD_MAX = 1500; // khi gom các dòng kết quả thành "thẻ", thẻ cha dài hơn mức này thì dừng
const ALLOW_NET = process.env.TOOL_ALLOW_NET === "1";
const CDN_ALLOW = (process.env.TOOL_CDN_ALLOW || "cdnjs.cloudflare.com,cdn.jsdelivr.net,unpkg.com,code.jquery.com,ajax.googleapis.com")
  .split(",").map((s) => s.trim()).filter(Boolean);
const CDN_CACHE = process.env.TOOL_CDN_CACHE || path.join(os.tmpdir(), "tool_runner_cdn");

const BLOCK_TAGS = new Set(["div", "p", "section", "article", "header", "footer", "ul", "ol", "li", "table", "tr", "thead", "tbody",
  "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote", "form", "fieldset", "main", "aside", "nav", "dl", "dt", "dd", "hr",
  "details", "summary", "figure", "figcaption", "legend", "caption"]);
const SKIP_TAGS = new Set(["script", "style", "noscript", "template", "svg", "canvas", "head", "title", "meta", "link", "button", "select", "option", "datalist"]);
const HIDDEN_CLASS = new Set(["hidden", "d-none", "invisible", "hide", "is-hidden", "sr-only"]);

const RESULT_RE = /(result|ket-?qua|kq|output|predict|du-?doan|prediction|answer|outcome|verdict|analysis|phan-?tich|forecast|res\b)/i;
const SECONDARY_RE = /\b(reset|clear|xoa|lam moi|nhap lai|copy|sao chep|luu|save|dong|close|theme|dark|light|che do|huong dan|help|menu|tai ve|download|export|print|share|chia se|back|quay lai|undo|hoan tac|lich su|history|cai dat|setting|ngon ngu|language|an|hien|toggle|them dong|add row)\b/;
const PRIMARY_RE = /(du doan|predict|phan tich|analy|tinh|calc|soi|chay|run|submit|gui|kiem tra|check|ket qua|result|bat dau|start|\bgo\b|\bok\b|xem|tra cuu|du bao|lay|get|generate|tao|thuc hien|execute|compute|find|tim)/;

// ------------------------------------------------------------------ tiện ích
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function norm(s) {
  return String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/g, "d").replace(/Đ/g, "D").toLowerCase();
}

function clean(s) {
  return String(s || "").replace(/\s+/g, " ").replace(/[:：*]+\s*$/, "").trim();
}

function humanize(s) {
  return clean(String(s || "").replace(/[_\-]+/g, " ").replace(/([a-z])([A-Z])/g, "$1 $2"));
}

function cssEsc(s) {
  return String(s).replace(/["\\]/g, "\\$&");
}

// ------------------------------------------------------------------ nạp thư viện CDN (chỉ <script>, chỉ host cho phép)
function cdnFetch(url) {
  const key = crypto.createHash("sha1").update(url).digest("hex");
  const file = path.join(CDN_CACHE, key + ".js");
  try {
    if (fs.existsSync(file)) return Promise.resolve(fs.readFileSync(file));
  } catch (_) { /* bỏ qua cache hỏng */ }
  return fetch(url, { signal: AbortSignal.timeout(8000) }).then(async (res) => {
    if (!res.ok) throw new Error("HTTP " + res.status);
    const buf = Buffer.from(await res.arrayBuffer());
    if (buf.length > 5 * 1024 * 1024) throw new Error("file quá lớn");
    try {
      fs.mkdirSync(CDN_CACHE, { recursive: true });
      fs.writeFileSync(file, buf);
    } catch (_) { /* không ghi được cache thì thôi */ }
    return buf;
  });
}

// ------------------------------------------------------------------ nạp trang
function seededRandom(seed) {
  // mulberry32: cùng seed -> cùng chuỗi số, để phát lại các lượt trước ra đúng như khách đã thấy
  let a = seed >>> 0;
  return function () {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

async function loadPage(html, seed) {
  const state = {
    ivSeq: 0, liveIv: new Map(),
    pending: 0, live: new Set(), intervals: 0, lastMut: Date.now(), lastTimer: Date.now(),
    alerts: [], logs: [], errors: [], skippedScripts: [], loadedScripts: [], clickTargets: new Set(), touched: new Set(), rec: false,
  };

  class Loader extends ResourceLoader {
    fetch(url, options) {
      const el = options && options.element;
      let host = "";
      try { host = new URL(url).hostname; } catch (_) { /* url hỏng */ }
      if (!el || el.localName !== "script" || !CDN_ALLOW.includes(host)) {
        state.skippedScripts.push(url);
        return null;
      }
      return cdnFetch(url).then(
        (b) => { state.loadedScripts.push(url); return b; },
        (e) => { state.skippedScripts.push(url + " (" + e.message + ")"); return Buffer.from(""); },
      );
    }
  }

  const vc = new VirtualConsole();
  vc.on("log", (...a) => state.logs.push(a.map(String).join(" ")));
  vc.on("info", (...a) => state.logs.push(a.map(String).join(" ")));
  vc.on("warn", (...a) => state.logs.push(a.map(String).join(" ")));
  vc.on("error", (...a) => state.logs.push(a.map(String).join(" ")));
  vc.on("jsdomError", (e) => {
    const m = String((e && (e.detail && e.detail.message ? e.detail.message : e.message)) || e);
    if (/Not implemented/i.test(m)) return;
    state.errors.push(m.split("\n")[0].slice(0, 300));
  });

  const beforeParse = (window) => {
    // ---- theo dõi timer: tăng tốc timer dài + biết còn việc chờ hay không
    const ST = window.setTimeout.bind(window), CT = window.clearTimeout.bind(window);
    const SI = window.setInterval.bind(window), CI = window.clearInterval.bind(window);
    if (Number.isInteger(seed)) window.Math.random = seededRandom(seed);
    const scale = (d) => { d = Number(d) || 0; return d >= 300 ? Math.max(30, Math.floor(d / TIME_SCALE)) : d; };
    window.setTimeout = function (fn, delay, ...args) {
      if (typeof fn === "string") { const code = fn; fn = () => window.eval(code); }
      if (typeof fn !== "function") return 0;
      let id;
      state.pending++;
      id = ST(function () {
        if (state.live.delete(id)) state.pending--;
        state.lastTimer = Date.now();
        return fn.apply(this, args);
      }, scale(delay));
      state.live.add(id);
      return id;
    };
    window.clearTimeout = function (id) {
      if (state.live.delete(id)) state.pending--;
      CT(id);
    };
    window.setInterval = function (fn, delay, ...args) {
      state.intervals++;
      if (typeof fn === "string") { const code = fn; fn = () => window.eval(code); }
      const id = SI(fn, scale(delay), ...args);
      state.liveIv.set(id, ++state.ivSeq);
      return id;
    };
    window.clearInterval = function (id) {
      state.liveIv.delete(id);
      CI(id);
    };

    // ---- nhớ phần tử có gắn sự kiện click (nút "tự chế": div / span / a có addEventListener)
    const proto = window.EventTarget && window.EventTarget.prototype;
    if (proto) {
      const add = proto.addEventListener;
      proto.addEventListener = function (type, ...rest) {
        if (type === "click" && this && this.nodeType === 1) state.clickTargets.add(this);
        return add.call(this, type, ...rest);
      };
    }

    // ---- hộp thoại: ghi lại thay vì chặn
    window.alert = (m) => { state.alerts.push(String(m)); };
    window.confirm = () => true;
    window.prompt = (_m, d) => (d === undefined ? "" : String(d));
    window.print = () => {};
    window.open = () => null;
    window.scrollTo = () => {};
    window.focus = () => {};
    window.matchMedia = window.matchMedia || ((q) => ({ matches: false, media: q, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }));
    class Noop { observe() {} unobserve() {} disconnect() {} takeRecords() { return []; } }
    window.IntersectionObserver = window.IntersectionObserver || Noop;
    window.ResizeObserver = window.ResizeObserver || Noop;
    window.Element.prototype.scrollIntoView = function () {};
    try { window.HTMLMediaElement.prototype.play = () => Promise.resolve(); window.HTMLMediaElement.prototype.pause = () => {}; } catch (_) { /* */ }
    try {
      Object.defineProperty(window.navigator, "clipboard", { value: { writeText: () => Promise.resolve(), readText: () => Promise.resolve("") }, configurable: true });
      window.navigator.vibrate = () => true;
      window.navigator.sendBeacon = () => true;
    } catch (_) { /* */ }
    try { window.URL.createObjectURL = () => "blob:tool"; window.URL.revokeObjectURL = () => {}; } catch (_) { /* */ }
    window.speechSynthesis = window.speechSynthesis || { speak() {}, cancel() {}, getVoices: () => [] };

    // ---- canvas: context giả (tool vẽ biểu đồ không bị lỗi, phần chữ kết quả vẫn chạy)
    const ctxStub = new Proxy(function () {}, {
      get: (_t, p) => {
        if (p === "measureText") return () => ({ width: 0 });
        if (p === Symbol.toPrimitive) return () => 0;
        if (p === "then") return undefined;
        if (p === "canvas") return undefined;
        return ctxStub;
      },
      set: () => true,
      apply: () => ctxStub,
    });
    window.HTMLCanvasElement.prototype.getContext = () => ctxStub;
    window.HTMLCanvasElement.prototype.toDataURL = () => "data:,";

    // ---- mạng: mặc định chặn
    if (!ALLOW_NET) {
      const deny = () => Promise.reject(new TypeError("Network disabled in sandbox"));
      window.fetch = deny;
      window.XMLHttpRequest = function () {
        const x = { readyState: 0, status: 0, responseText: "", open() {}, setRequestHeader() {}, abort() {}, addEventListener() {}, removeEventListener() {} };
        x.send = () => { setTimeout(() => { if (typeof x.onerror === "function") x.onerror(new Error("Network disabled")); }, 0); };
        return x;
      };
      window.WebSocket = function () { throw new Error("WebSocket disabled in sandbox"); };
      window.EventSource = function () { throw new Error("EventSource disabled in sandbox"); };
    } else {
      window.fetch = (u, o) => fetch(new URL(String(u), "https://tool.local/"), o);
    }
  };

  const dom = new JSDOM(html, {
    url: "https://tool.local/",
    runScripts: "dangerously",
    resources: new Loader(),
    pretendToBeVisual: true,
    virtualConsole: vc,
    beforeParse,
  });
  const win = dom.window;
  const doc = win.document;

  new win.MutationObserver((recs) => {
    state.lastMut = Date.now();
    if (!state.rec) return;
    for (const r of recs) {
      if (r.type === "attributes") continue;
      let n = r.target;
      if (n && n.nodeType === 3) n = n.parentElement;
      if (n && n.nodeType === 1) state.touched.add(n);
    }
  }).observe(doc, {
    subtree: true, childList: true, attributes: true, characterData: true,
  });

  await new Promise((resolve) => {
    if (doc.readyState === "complete") return resolve();
    win.addEventListener("load", resolve);
    setTimeout(resolve, LOAD_TIMEOUT);
  });
  await settle(state, 3000);
  return { dom, win, doc, state };
}

// chờ tool xử lý xong: hết timer đang chờ + giao diện đứng yên
async function settle(state, maxMs) {
  const t0 = Date.now();
  await sleep(60);
  while (Date.now() - t0 < maxMs) {
    const now = Date.now();
    if (state.pending <= 0) {
      if (now - state.lastMut >= QUIET_MS) return true;
      // trang có setInterval chạy nền (đồng hồ, hiệu ứng...) thì giao diện không bao giờ "đứng yên":
      // coi là xong khi không còn setTimeout nào đang chờ trong một lúc
      if (state.intervals > 0 && now - Math.max(state.lastTimer, t0) >= 500) return true;
    }
    await sleep(30);
  }
  return false;
}

// ------------------------------------------------------------------ nhận diện phần tử
function isHidden(win, el) {
  for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
    if (n.hasAttribute("hidden")) return true;
    const st = n.getAttribute("style") || "";
    if (/display\s*:\s*none/i.test(st) || /visibility\s*:\s*hidden/i.test(st)) return true;
    if (n.classList) for (const c of n.classList) if (HIDDEN_CLASS.has(c)) return true;
    try {
      const cs = win.getComputedStyle(n);
      if (cs.display === "none" || cs.visibility === "hidden") return true;
    } catch (_) { /* */ }
    if (n.localName === "template") return true;
  }
  return false;
}

function textNoControls(el) {
  const c = el.cloneNode(true);
  c.querySelectorAll("input,textarea,select,button,script,style").forEach((n) => n.remove());
  return c.textContent;
}

function prevText(el) {
  let s = el.previousSibling, hops = 0;
  while (s && hops < 4) {
    if (s.nodeType === 3) {
      const t = clean(s.textContent);
      if (t) return t.length <= 120 ? t : "";
    } else if (s.nodeType === 1) {
      const bad = s.matches("input,textarea,select,button,script,style,br,hr") || s.querySelector("input,textarea,select,button");
      if (!bad) {
        const t = clean(s.textContent);
        if (t) return t.length <= 120 ? t : "";
      }
    }
    s = s.previousSibling;
    hops++;
  }
  return "";
}

function labelOf(doc, el) {
  let t = el.getAttribute("aria-label");
  if (t && clean(t)) return clean(t);
  if (el.id) {
    const l = doc.querySelector('label[for="' + cssEsc(el.id) + '"]');
    if (l) { t = clean(textNoControls(l)); if (t) return t; }
  }
  const wrap = el.closest("label");
  if (wrap) { t = clean(textNoControls(wrap)); if (t) return t; }
  const lb = el.getAttribute("aria-labelledby");
  if (lb) {
    const n = doc.getElementById(lb.split(/\s+/)[0]);
    if (n) { t = clean(n.textContent); if (t) return t; }
  }
  t = prevText(el);
  if (t) return t;
  const p = el.parentElement;
  if (p && p.localName !== "body" && p.localName !== "form") {
    t = prevText(p);
    if (t) return t;
  }
  return clean(el.getAttribute("placeholder") || el.getAttribute("title") || "") || humanize(el.name || el.id || "");
}

function optionLabel(doc, el) {
  if (el.id) {
    const l = doc.querySelector('label[for="' + cssEsc(el.id) + '"]');
    if (l) { const t = clean(textNoControls(l)); if (t) return t; }
  }
  const wrap = el.closest("label");
  if (wrap) { const t = clean(textNoControls(wrap)); if (t) return t; }
  const nx = el.nextSibling;
  if (nx) { const t = clean(nx.textContent); if (t && t.length <= 60) return t; }
  return el.value || "";
}

function discoverFields(win, doc) {
  const out = [];
  const used = new Set();
  const radioDone = new Set();
  let n = 0;
  const uniq = (base) => {
    let k = base || "f" + n, i = 2;
    while (used.has(k)) k = (base || "f" + n) + "_" + i++;
    used.add(k);
    return k;
  };
  const nodes = doc.querySelectorAll('input, textarea, select, [contenteditable=""], [contenteditable="true"]');
  for (const el of nodes) {
    n++;
    const tag = el.localName;
    const type = (el.getAttribute("type") || "text").toLowerCase();
    if (tag === "input" && ["hidden", "button", "submit", "reset", "image"].includes(type)) continue;
    if (tag === "input" && type === "file") { out.push({ unsupported: true, label: labelOf(doc, el), kind: "file", el }); continue; }
    if (el.disabled || el.readOnly) continue;
    if (isHidden(win, el)) continue;

    const f = {
      el, label: "", kind: "text", type, placeholder: clean(el.getAttribute("placeholder") || ""),
      default: "", required: el.hasAttribute("required"), options: [],
    };
    if (tag === "textarea") f.kind = "textarea";
    else if (tag === "select") f.kind = el.multiple ? "multiselect" : "select";
    else if (tag === "input" && type === "checkbox") f.kind = "checkbox";
    else if (tag === "input" && type === "radio") f.kind = "radio";
    else if (tag === "input" && type === "range") f.kind = "range";
    else if (tag === "input" && ["number"].includes(type)) f.kind = "number";
    else if (tag === "input" && ["date", "time", "datetime-local", "month", "week", "color"].includes(type)) f.kind = type;
    else if (tag !== "input" && tag !== "textarea" && tag !== "select") f.kind = "editable";

    for (const a of ["min", "max", "step", "maxlength", "pattern"]) if (el.hasAttribute(a)) f[a] = el.getAttribute(a);

    if (f.kind === "radio") {
      const name = el.name || "";
      const gk = (el.form ? "f" : "") + "|" + name;
      if (name && radioDone.has(gk)) continue;
      radioDone.add(gk);
      const group = name
        ? Array.from(doc.querySelectorAll('input[type="radio"]')).filter((r) => r.name === name && (r.form || null) === (el.form || null) && !isHidden(win, r))
        : [el];
      f.radios = group;
      f.options = group.map((r) => ({ value: r.value, label: optionLabel(doc, r) }));
      const chk = group.find((r) => r.checked);
      f.default = chk ? chk.value : "";
      const fs = el.closest("fieldset");
      const legend = fs && fs.querySelector("legend");
      f.label = (legend && clean(legend.textContent)) || prevText(group[0].closest("label") || group[0]) || humanize(name) || "Lựa chọn";
      f.key = uniq(name || el.id);
    } else {
      f.label = labelOf(doc, el);
      f.key = uniq(el.id || el.name);
      if (f.kind === "select" || f.kind === "multiselect") {
        f.options = Array.from(el.options).filter((o) => !o.disabled).map((o) => ({ value: o.value, label: clean(o.textContent) || o.value }));
        if (f.options.length > 1) f.options = f.options.filter((o) => o.value !== "");
        f.default = f.kind === "multiselect"
          ? Array.from(el.selectedOptions).map((o) => o.value).join(",")
          : (el.selectedOptions[0] ? el.selectedOptions[0].value : "");
      } else if (f.kind === "checkbox") {
        f.default = el.checked ? "1" : "0";
      } else if (f.kind === "editable") {
        f.default = clean(el.textContent);
      } else {
        f.default = el.value || "";
      }
    }
    if (!f.label) f.label = "Ô nhập " + (out.filter((x) => !x.unsupported).length + 1);
    out.push(f);
  }
  return out;
}

function discoverActions(win, doc, state, fieldEls, lockedOut) {
  const cands = [];
  const seen = new Set();
  const push = (el, text) => {
    if (seen.has(el)) return;
    seen.add(el);
    cands.push({ el, text });
  };
  doc.querySelectorAll('button, input[type="button"], input[type="submit"], [role="button"], a[onclick], [onclick]').forEach((el) => {
    if (el.localName === "input" && el.type === "reset") return;
    push(el, clean(el.localName === "input" ? el.value : el.textContent) || clean(el.getAttribute("aria-label") || el.title || ""));
  });
  state.clickTargets.forEach((el) => {
    if (!el.isConnected || seen.has(el) || ["body", "html", "form", "input", "textarea", "select", "label"].includes(el.localName)) return;
    const t = clean(el.textContent);
    if (!t || t.length > 40 || el.querySelector("input,textarea,select,button")) return;
    const hint = norm(el.className + " " + el.id);
    if (/(btn|button|click|action|predict|submit|go\b)/.test(hint) || PRIMARY_RE.test(norm(t))) push(el, t);
  });

  const acts = [];
  const seenText = new Set();
  let n = 0;
  for (const c of cands) {
    n++;
    if (!c.text || isHidden(win, c.el)) continue;
    if (c.el.disabled) {  // nút đang KHÓA (vd "Dự đoán" chỉ mở khi đủ ván): không cho bấm nhưng ghi lại để bot biết tool còn thiếu dữ liệu
      if (lockedOut && !fieldEls.some((f) => c.el.contains(f))) {
        const nt = norm(c.text);
        lockedOut.push({ text: c.text.slice(0, 40), primary: PRIMARY_RE.test(nt), secondary: SECONDARY_RE.test(nt) });
      }
      continue;
    }
    if (fieldEls.some((f) => c.el.contains(f))) continue; // vùng bọc cả ô nhập
    const k = norm(c.text);
    if (seenText.has(k)) continue;
    seenText.add(k);
    const hint = norm(c.text + " " + (c.el.id || "") + " " + (c.el.className && c.el.className.baseVal === undefined ? c.el.className : ""));
    const secondary = SECONDARY_RE.test(norm(c.text)) || /\b(reset|clear|copy|close|theme|toggle|download)\b/.test(hint);
    acts.push({ key: c.el.id || "b" + n, text: c.text.slice(0, 40), primary: PRIMARY_RE.test(norm(c.text)), secondary, el: c.el });
  }
  // key không trùng
  const used = new Set();
  for (const a of acts) {
    let k = a.key, i = 2;
    while (used.has(k)) k = a.key + "_" + i++;
    used.add(k);
    a.key = k;
  }
  return acts;
}

// ------------------------------------------------------------------ chụp giao diện (để so sánh trước / sau)
function snapshot(win, doc, skip) {
  const byEl = new Map(), byPath = new Map();
  function render(el, pathStr) {
    if (SKIP_TAGS.has(el.localName)) return "";
    if (skip.has(el)) return "";
    if (el.localName === "input") {
      const ty = (el.getAttribute("type") || "text").toLowerCase();
      const txt = ["hidden", "button", "submit", "reset", "image", "checkbox", "radio", "file"].includes(ty) || !(el.readOnly || el.disabled) ? "" : el.value || "";
      byEl.set(el, txt); byPath.set(pathStr, txt);
      return txt;
    }
    if (el.localName === "textarea") {
      const txt = el.readOnly || el.disabled ? el.value || "" : "";
      byEl.set(el, txt); byPath.set(pathStr, txt);
      return txt;
    }
    if (el.localName === "br") return "\n";
    if (el.hasAttribute("hidden")) return "";
    const st = el.getAttribute("style") || "";
    if (/display\s*:\s*none/i.test(st) || /visibility\s*:\s*hidden/i.test(st)) return "";
    if (el.classList) for (const c of el.classList) if (HIDDEN_CLASS.has(c) && c !== "sr-only") return "";

    const tag = el.localName;
    const isCell = tag === "td" || tag === "th";
    const parts = [];
    let i = 0;
    for (const ch of el.childNodes) {
      if (ch.nodeType === 3) {
        parts.push(ch.textContent);
      } else if (ch.nodeType === 1) {
        const sub = render(ch, pathStr + ">" + ch.localName + i);
        i++;
        if (!sub) continue;
        const ct = ch.localName;
        if (BLOCK_TAGS.has(ct)) parts.push("\n" + sub + "\n");
        else if (ct === "td" || ct === "th") parts.push(sub + " | ");
        else parts.push(" " + sub + " ");
      }
    }
    let txt = parts.join("");
    if (tag === "tr" || isCell) txt = txt.replace(/\s*\|\s*$/, "");
    if (tag === "li") txt = "• " + txt.replace(/^\s+/, "");
    txt = txt.replace(/[ \t\u00a0]+/g, " ").replace(/ *\n */g, "\n").replace(/\n{2,}/g, "\n").trim();
    byEl.set(el, txt);
    byPath.set(pathStr, txt);
    return txt;
  }
  if (doc.body) render(doc.body, "body");
  return { byEl, byPath, paths: null };
}

function pathMap(doc, skip) {
  // đường dẫn từng phần tử (chỉ dùng để so sánh phần tử mới sinh với phần tử cũ cùng vị trí)
  const m = new Map();
  (function walk(el, p) {
    m.set(el, p);
    let i = 0;
    for (const ch of el.children) { walk(ch, p + ">" + ch.localName + i); i++; }
  })(doc.body, "body");
  return m;
}

// ------------------------------------------------------------------ điền dữ liệu + bấm nút
function fire(win, el, type) {
  el.dispatchEvent(new win.Event(type, { bubbles: true, cancelable: true }));
}

function matchOption(options, v) {
  const s = String(v == null ? "" : v).trim();
  const ns = norm(s);
  return options.find((o) => String(o.value) === s)
    || options.find((o) => norm(o.label) === ns)
    || options.find((o) => String(o.value).toLowerCase() === s.toLowerCase())
    || options.find((o) => ns && norm(o.label).includes(ns));
}

function fillField(win, f, v) {
  const el = f.el;
  const s = v == null ? "" : String(v);
  switch (f.kind) {
    case "checkbox": {
      const want = /^(1|true|yes|y|co|có|on|x)$/i.test(s.trim());
      if (el.checked !== want) el.click();
      break;
    }
    case "radio": {
      const o = matchOption(f.options, s);
      if (o) {
        const r = f.radios.find((x) => x.value === o.value);
        if (r && !r.checked) r.click();
      }
      break;
    }
    case "select": {
      const o = matchOption(f.options, s);
      if (o) {
        el.value = o.value;
        fire(win, el, "input"); fire(win, el, "change");
      }
      break;
    }
    case "multiselect": {
      const want = s.split(/[,;\n]/).map((x) => x.trim()).filter(Boolean);
      Array.from(el.options).forEach((op) => {
        const o = matchOption([{ value: op.value, label: clean(op.textContent) }], op.value);
        op.selected = want.some((w) => String(w) === op.value || norm(w) === norm(o ? o.label : ""));
      });
      fire(win, el, "input"); fire(win, el, "change");
      break;
    }
    case "editable":
      el.textContent = s;
      fire(win, el, "input");
      break;
    default:
      el.value = s;
      fire(win, el, "input");
      fire(win, el, "change");
      try { el.dispatchEvent(new win.KeyboardEvent("keyup", { bubbles: true })); } catch (_) { /* */ }
  }
}

// ------------------------------------------------------------------ gom kết quả
function docOrder(a, b) {
  if (a === b) return 0;
  return a.compareDocumentPosition(b) & 4 ? -1 : 1; // 4 = b đứng sau a
}

function collectResult(win, doc, before, beforePaths, after, afterPaths, volatile, blockers, touched) {
  const changed = new Set();
  for (const [el, text] of after.byEl) {
    if (!text) continue;
    if (before.byEl.has(el)) {
      if (before.byEl.get(el) !== text) changed.add(el);
    } else {
      const bp = before.byPath.get(afterPaths.get(el));
      if (bp !== text) changed.add(el);
    }
  }
  if (!changed.size && touched) {
    // tool vẽ lại ĐÚNG chữ cũ (vd 2 lượt liền cùng ra "TÀI") nên không có gì khác để so: lấy phần tool vừa vẽ lại
    for (const el of touched) {
      if (el.isConnected && after.byEl.get(el) && !blockers.some((b) => el.contains(b))) changed.add(el);
    }
  }
  // chỉ giữ phần tử "lá" của thay đổi
  const anc = new Set();
  for (const el of changed) for (let p = el.parentElement; p; p = p.parentElement) anc.add(p);
  let leaves = [...changed].filter((el) => !anc.has(el) && !volatile.has(el));
  if (!leaves.length) return [];

  const blocks = new Set();
  for (const leaf of leaves) {
    let cur = leaf;
    for (;;) {
      const p = cur.parentElement;
      if (!p || p === doc.body || p === doc.documentElement) break;
      if (blockers.some((b) => p.contains(b))) break;
      const len = (after.byEl.get(p) || "").length;
      const isRes = RESULT_RE.test((p.id || "") + " " + (typeof p.className === "string" ? p.className : ""));
      if (len > (isRes ? RESULT_MAX : CARD_MAX)) break;
      cur = p;
    }
    blocks.add(cur);
  }
  // bỏ khối nằm trong khối khác
  let arr = [...blocks];
  arr = arr.filter((b) => !arr.some((o) => o !== b && o.contains(b)));
  arr.sort(docOrder);
  return arr.map((b) => after.byEl.get(b)).filter(Boolean);
}

function fallbackText(doc, snap, blockers) {
  // không có gì thay đổi: chỉ lấy các khung "kết quả" (id/class dạng result, du-doan...) nếu đang có chữ
  const res = [];
  for (const [el, text] of snap.byEl) {
    if (!text) continue;
    if (RESULT_RE.test((el.id || "") + " " + (typeof el.className === "string" ? el.className : "")) && !blockers.some((b) => el.contains(b))) res.push(el);
  }
  const top = res.filter((e) => !res.some((o) => o !== e && o.contains(e))).sort(docOrder);
  return top.map((e) => snap.byEl.get(e));
}


// ------------------------------------------------------------------ TỰ ĐỌC logic: tool có cần tích đủ N ván mới dự đoán không?
// Chỉ đọc những gì file THẬT SỰ viết, không giả định số ván. Kết quả chỉ là GỢI Ý hiện cho khách / admin — không chặn khách dùng tool.
// Chống đọc nhầm (tool KHÔNG cần ván thì phải ra null):
//   · điều kiện độ dài chỉ tính khi TÊN BIẾN là danh sách ván / lịch sử (hist, history, rounds, results, seq, kq...). Tên chung chung
//     (data, list, arr, log, input...) chỉ tính khi câu báo lỗi / thông báo ngay đó cũng nói thiếu dữ liệu;
//   · bằng chứng trong CODE (chặn dự đoán / khóa nút) nặng hơn câu chữ; hằng số chỉ tính khi tên có ROUND / HIST / VAN / PHIEN...;
//   · "dùng 7 ván gần nhất" (cửa sổ tính), "dự đoán 3 ván tới", shift() / pop() / slice() (giới hạn trên) KHÔNG phải điều kiện tối thiểu.
const NEED_MAX = 30;
const NEED_UNIT = "(?:van|phien|luot|ky|ket qua|dong|md5|mau|du lieu|lan)";
const NEED_STRONG = new Set(["hist", "history", "histories", "round", "rounds", "van", "vans", "ketqua", "kq", "result", "results",
  "seq", "sequence", "record", "records", "phien", "session", "sessions", "sample", "samples", "queue", "buf", "buffer"]);
const NEED_WEAK = new Set(["data", "list", "arr", "array", "items", "log", "logs", "stat", "stats", "win", "wins", "input", "rec", "game", "games"]);
const NEED_GUARD = /(return|disabled|throw|alert|toast|chua du|chưa đủ|not enough|need|cần|thiếu|insufficient|wait)/i;
const NEED_MSG = /(chua du|khong du|not enough|insufficient|it nhat|toi thieu|at least|need|can\s+[^\d]{0,14}\d|\d+\s*(?:van|phien|ket qua|luot|lan|mau))/;
const NEED_CAP = /\b(shift|pop|splice|unshift|slice)\b/;

function needKind(id) {
  const s = String(id);
  if (s.endsWith("]")) return null; // hist[i].length = độ dài 1 phần tử, không phải số ván
  const t = s.replace(/([a-z0-9])([A-Z])/g, "$1 $2").split(/[^A-Za-z0-9]+/).filter(Boolean).map((x) => x.toLowerCase());
  if (t.some((x) => NEED_STRONG.has(x))) return "strong";
  if (t.some((x) => NEED_WEAK.has(x))) return "weak";
  return null;
}

function detectNeed(doc) {
  const scripts = Array.from(doc.querySelectorAll("script")).filter((s) => !s.src).map((s) => s.textContent || "").join("\n");
  const body = doc.body ? doc.body.textContent || "" : "";
  const cands = [];
  const seen = new Set();
  const add = (n, why, w, src) => {
    n = parseInt(n, 10);
    if (!(n >= 2 && n <= NEED_MAX) || seen.has(src + ":" + n)) return; // mỗi loại bằng chứng chỉ tính 1 lần / mỗi số
    seen.add(src + ":" + n);
    cands.push({ n, why: clean(why).slice(0, 90), w });
  };
  const aroundOf = (m) => scripts.slice(Math.max(0, m.index - 50), m.index + m[0].length + 90);
  let m;
  // (1) câu chữ: "cần ít nhất 7 ván", "đủ 7 phiên", "tối thiểu 5 kết quả"
  const hayN = norm(scripts + "\n" + body);
  const textRe = new RegExp("\\b(?:it nhat|toi thieu|can|tich du|min|at least|need|require[sd]?)\\s*(\\d{1,3})\\s*" + NEED_UNIT + "\\b", "g");
  while ((m = textRe.exec(hayN))) add(m[1], m[0], 2, "text");
  // "đủ" khác "dự" (dự đoán 5 ván tới không phải điều kiện) -> kiểm tra riêng trên chữ còn dấu
  const hayD = (scripts + "\n" + body).normalize("NFC").toLowerCase().replace(/đ/g, "d");
  const duRe = /\b(?:du|dủ)\s*(\d{1,3})\s*(?:ván|van|phiên|phien|lượt|luot|kỳ|ky|kết quả|ket qua|dòng|dong|md5|mẫu|mau|dữ liệu|du lieu|lần|lan)/g;
  while ((m = duRe.exec(hayD))) add(m[1], m[0], 2, "text");
  // (2) chặn dự đoán theo độ dài lịch sử: hist.length < 7 ... return / alert / "chưa đủ"
  const lenRe = /([A-Za-z_$][\w$.\[\]]*)\.length\s*(<=|<)\s*(\d{1,3})\b/g;
  while ((m = lenRe.exec(scripts))) {
    const kind = needKind(m[1]);
    const around = aroundOf(m);
    if (!kind || !NEED_GUARD.test(around) || NEED_CAP.test(scripts.slice(m.index + m[0].length, m.index + m[0].length + 40))) continue;
    if (kind === "weak" && !NEED_MSG.test(norm(around))) continue;
    add(m[2] === "<=" ? +m[3] + 1 : +m[3], m[0], kind === "strong" ? 4 : 3, "guard");
  }
  // (3) khóa nút theo độ dài: btn.disabled = hist.length < 7  /  btn.disabled = !(hist.length >= 7)
  const disRe = /\.disabled\s*=\s*(!?\s*\(?\s*)[^;\n]*?([A-Za-z_$][\w$.\[\]]*)\.length\s*(<=|<|>=|>)\s*(\d{1,3})\b/g;
  while ((m = disRe.exec(scripts))) {
    const kind = needKind(m[2]);
    if (!kind) continue;
    if (kind === "weak" && !NEED_MSG.test(norm(aroundOf(m)))) continue;
    const neg = /!/.test(m[1]), op = m[3], n = +m[4];
    let need = null;
    if (!neg && op === "<") need = n;
    else if (!neg && op === "<=") need = n + 1;
    else if (neg && op === ">=") need = n;
    else if (neg && op === ">") need = n + 1;
    if (need) add(need, m[0], kind === "strong" ? 4 : 3, "dis");
  }
  // (4) viết ngược: if (hist.length >= 7) { predict } — chỉ tính tên biến "ván", loại cắt bớt lịch sử (shift / pop / slice)
  const geRe = /([A-Za-z_$][\w$.\[\]]*)\.length\s*(>=|>)\s*(\d{1,3})\b/g;
  while ((m = geRe.exec(scripts))) {
    if (needKind(m[1]) !== "strong") continue;
    const before = scripts.slice(Math.max(0, m.index - 24), m.index);
    const after = scripts.slice(m.index + m[0].length, m.index + m[0].length + 60);
    if (!/\bif\s*\(\s*!?\s*\(?\s*$/.test(before) || NEED_CAP.test(after)) continue;
    add(m[2] === ">" ? +m[3] + 1 : +m[3], m[0], 1, "ge");
  }
  // (5) hằng số có tên ván / lịch sử: MIN_ROUNDS = 7, minHistory: 7, needGames = 7 (MIN_AMOUNT, MIN_LENGTH... KHÔNG tính)
  const constRe1 = /\b(?:MIN|NEED|REQ|REQUIRED|WARM)[A-Z0-9_]*(?:ROUND|HIST|VAN|GAME|PHIEN|RESULT|SAMPLE|SEQ|KQ|RECORD|SESSION)[A-Z0-9_]*\s*[:=]\s*(\d{1,3})\b/g;
  while ((m = constRe1.exec(scripts))) add(m[1], m[0], 3, "const");
  const constRe2 = /\b(?:min|need|require|required|warm)[A-Za-z_]*(?:Round|Hist|Van|Game|Phien|Result|Sample|Seq|Kq|Record|Session)[A-Za-z_]*\s*[:=]\s*(\d{1,3})\b/g;
  while ((m = constRe2.exec(scripts))) add(m[1], m[0], 3, "const");
  if (!cands.length) return null;
  const score = new Map();
  for (const c of cands) score.set(c.n, (score.get(c.n) || 0) + c.w);
  let best = null;
  for (const [n, w] of score) if (!best || w > best.w || (w === best.w && n > best.n)) best = { n, w };
  const top = cands.filter((c) => c.n === best.n).sort((a, b) => b.w - a.w)[0];
  return { min: best.n, why: top ? top.why : "", others: [...score.keys()].filter((n) => n !== best.n).slice(0, 4) };
}

// tool tự báo "chưa đủ dữ liệu" (câu chữ) hoặc nút chính đang bị khóa và không còn nút nào bấm được.
// Chỉ coi là "báo thiếu" khi câu chữ nói THIẾU thật ("chưa đủ", "cần thêm", "nhập thêm", "còn thiếu 4 ván"...). Những câu như
// "độ tin cậy tối thiểu 60%" hoặc "không cần thêm dữ liệu" (= đủ rồi) KHÔNG tính.
function detectWaiting(text, alerts, lockedPrimary, enabledCount) {
  let t = norm([text].concat(alerts || []).join(" \n "));
  t = t.replace(/\b(?:khong|ko|chang|dau|khoi|het)\s+(?:can|phai)\s+(?:them|nhap them|cho them|bo sung)[^.\n]*/g, " ");
  const textWait = /(chua du|chua co du|chua duoc du|khong du|can them|can bo sung|nhap them|con thieu|dang thu thap|not enough|insufficient|need more|more data|more rounds)|\b(?:it nhat|toi thieu|at least)\s*\d{1,3}\s*(?:van|phien|luot|ket qua|lan|md5|mau|du lieu|games?|rounds?|results?|samples?)\b/.test(t);
  const lockedWait = lockedPrimary && enabledCount === 0;
  if (!textWait && !lockedWait) return null;
  let have = null, need = null, remain = null, m;
  m = t.match(/(\d{1,3})\s*\/\s*(\d{1,3})/);
  if (m && +m[2] >= 2 && +m[2] <= 60 && +m[1] <= +m[2]) { have = +m[1]; need = +m[2]; }
  if (need === null) {
    m = t.match(/(?:it nhat|toi thieu|can|du|at least|need)\s*(\d{1,3})/);
    if (m && +m[1] >= 2 && +m[1] <= 60) need = +m[1];
  }
  m = t.match(/(?:con thieu|thieu|can them|nhap them|need|more)\s*(\d{1,3})/);
  if (m && +m[1] >= 1 && +m[1] <= 60) remain = +m[1];
  // "locked": nút chính khóa + KHÔNG còn nút nào bấm được -> chỉ còn cách nhập thêm dữ liệu (bot tự hỏi tiếp)
  // "text": tool tự báo thiếu — bot chỉ nhắc, vẫn cho khách xem kết quả
  return { have, need, remain, by: lockedWait ? "locked" : "text" };
}

// ------------------------------------------------------------------ chế độ inspect / run
function publicField(f) {
  const o = { key: f.key, label: f.label, kind: f.kind, type: f.type, placeholder: f.placeholder, default: f.default, required: f.required, options: f.options };
  for (const a of ["min", "max", "step", "maxlength", "pattern"]) if (f[a] !== undefined) o[a] = f[a];
  return o;
}

async function inspect(html) {
  const { win, doc, state, dom } = await loadPage(html);
  const all = discoverFields(win, doc);
  const fields = all.filter((f) => !f.unsupported);
  const unsupported = all.filter((f) => f.unsupported).map((f) => f.label || "file");
  const lockedAtOpen = [];
  const acts = discoverActions(win, doc, state, fields.map((f) => f.el), lockedAtOpen);
  const usable = acts.filter((a) => !a.secondary);
  const primaries = usable.filter((a) => a.primary);
  let def = null;
  if (primaries.length === 1) def = primaries[0].key;
  else if (usable.length === 1) def = usable[0].key;
  const notes = [];
  if (!acts.length && !fields.length) notes.push("Không thấy ô nhập hay nút bấm nào.");
  if (!usable.length && fields.length) notes.push("Không thấy nút chính — bot sẽ chạy bằng cách điền ô nhập (tool tính khi gõ).");
  if (unsupported.length) notes.push("Tool có ô chọn file (" + unsupported.join(", ") + ") — bot không điền được ô này.");
  if (doc.querySelector("canvas")) notes.push("Tool có canvas/biểu đồ — chỉ lấy được phần chữ kết quả.");
  if (state.skippedScripts.length) notes.push("Không nạp được " + state.skippedScripts.length + " tài nguyên ngoài (CDN lạ / mạng bị chặn).");
  const scripts = Array.from(doc.querySelectorAll("script")).filter((s) => !s.src && (s.textContent || "").trim()).length;
  const res = {
    ok: true,
    title: clean((doc.title || "") || (doc.querySelector("h1") || {}).textContent || ""),
    fields: fields.map(publicField),
    actions: acts.map((a) => ({ key: a.key, text: a.text, primary: a.primary, secondary: a.secondary })),
    defaultAction: def,
    locked: lockedAtOpen.filter((a) => !a.secondary).slice(0, 6).map((a) => ({ text: a.text, primary: a.primary })),
    needHint: detectNeed(doc),
    inlineScripts: scripts,
    loadedScripts: state.loadedScripts,
    skippedScripts: state.skippedScripts,
    notes,
    errors: state.errors.slice(0, 5),
  };
  win.close();
  return res;
}

// tìm lại nút sau khi trang đã thay đổi: ưu tiên đúng cả key lẫn chữ trên nút
function findAction(acts, key, text) {
  const t = norm(text || "");
  return acts.find((a) => a.key === key && (!t || norm(a.text) === t))
    || (t && acts.find((a) => norm(a.text) === t))
    || acts.find((a) => a.key === key);
}

function scanPage(win, doc, state, lockedOut) {
  const fields = discoverFields(win, doc).filter((f) => !f.unsupported);
  const acts = discoverActions(win, doc, state, fields.map((f) => f.el), lockedOut);
  return { fields, acts };
}

function fillAll(win, fields, values) {
  // giữ nguyên giá trị đang có với ô khách không gửi
  for (const f of fields) {
    if (Object.prototype.hasOwnProperty.call(values, f.key)) fillField(win, f, values[f.key]);
  }
}

function submitForm(doc, acts) {
  const form = doc.querySelector("form");
  if (form && typeof form.requestSubmit === "function" && !acts.some((a) => !a.secondary)) {
    try { form.requestSubmit(); } catch (_) { /* */ }
  }
}

// chờ nhanh khi phát lại 1 lượt cũ: chỉ đợi những việc (timer / interval) mà lượt đó còn dang dở
async function quickSettle(state, background, ivBefore) {
  const cap = background ? 150 : 2000;
  const t0 = Date.now();
  await sleep(5);
  while (Date.now() - t0 < cap) {
    if (state.pending <= 0 && ![...state.liveIv.values()].some((n) => n > ivBefore)) break;
    await sleep(15);
  }
}

// phát lại 1 lượt khách đã làm trong phiên này (điền ô + bấm nút)
async function replayStep(win, doc, state, step, background) {
  let iv = state.ivSeq;
  const filled = scanPage(win, doc, state);
  fillAll(win, filled.fields, step.values || {});
  await quickSettle(state, background, iv);
  const { acts } = scanPage(win, doc, state);
  iv = state.ivSeq;
  if (step.action) {
    const a = findAction(acts, step.action, step.text);
    if (a) a.el.click();
    else state.replayMiss = (state.replayMiss || 0) + 1;
  } else {
    submitForm(doc, acts);
  }
  await quickSettle(state, background, iv);
}

async function run(html, values, actionKey, opts) {
  const { history, seed, actionText } = opts || {};
  const { win, doc, state } = await loadPage(html, seed);
  const past = Array.isArray(history) ? history : [];
  const background = state.pending > 0; // trang có vòng timer chạy nền sẵn từ lúc mở
  for (const step of past) await replayStep(win, doc, state, step, background);
  if (past.length) await settle(state, 1000);
  const all = discoverFields(win, doc);
  const fields = all.filter((f) => !f.unsupported);
  const acts = discoverActions(win, doc, state, fields.map((f) => f.el));
  const blockers = fields.map((f) => f.el).concat(acts.filter((a) => !a.secondary).map((a) => a.el));
  const skip = new Set(fields.map((f) => f.el));
  fields.forEach((f) => (f.radios || []).forEach((r) => skip.add(r)));

  // phát hiện phần tử "nhảy số liên tục" (đồng hồ...) để loại khỏi kết quả
  const volatile = new Set();
  const A = snapshot(win, doc, skip);
  if (state.intervals > 0) {
    await sleep(350);
    const B = snapshot(win, doc, skip);
    for (const [el, t] of B.byEl) if (A.byEl.has(el) && A.byEl.get(el) !== t) volatile.add(el);
  }
  const before = state.intervals > 0 ? snapshot(win, doc, skip) : A;
  const beforePaths = pathMap(doc);
  state.alerts.length = 0;

  // điền dữ liệu của lượt này
  state.touched = new Set();
  state.rec = true;
  fillAll(win, fields, values);
  await settle(state, 2500); // một số tool tính ngay khi gõ

  let target = null;
  if (actionKey) {
    const a = findAction(scanPage(win, doc, state).acts, actionKey, actionText);
    if (!a) return { ok: false, error: "Nút '" + (actionText || actionKey) + "' hiện không bấm được trong tool." };
    target = a.el;
  }
  const preClick = snapshot(win, doc, skip);
  if (target) state.touched.clear(); // có nút bấm: chỉ quan tâm phần tool vẽ lại SAU khi bấm
  if (target) {
    target.click();
  } else {
    submitForm(doc, acts);
  }
  const finished = await settle(state, RUN_TIMEOUT);
  state.rec = false;

  const after = snapshot(win, doc, skip);
  const afterPaths = pathMap(doc);
  // so sánh với trạng thái ngay trước khi bấm (loại cả phần tool tự tính khi gõ nếu không có nút) — nhưng vẫn
  // lấy các thay đổi so với lúc mới nạp nếu không có nút để bấm
  const base = target ? preClick : before;
  const basePaths = target ? pathMap(doc) : beforePaths;
  let blocks = collectResult(win, doc, base, target ? afterPaths : beforePaths, after, afterPaths, volatile, blockers, state.touched);
  let fallback = false;
  if (!blocks.length) {
    blocks = collectResult(win, doc, before, beforePaths, after, afterPaths, volatile, blockers, state.touched);
  }
  if (!blocks.length && !state.alerts.length) {
    fallback = true;
    blocks = fallbackText(doc, after, blockers);
  }
  // "Tổng:" xuống dòng rồi mới tới giá trị -> gộp lại thành "Tổng: 15" cho gọn
  let text = blocks.join("\n\n").trim().replace(/(^|\n)([^\n]{1,40}[:：])\n(?=[^\n])/g, "$1$2 ");
  if (text.length > RESULT_MAX) text = text.slice(0, RESULT_MAX - 1) + "…";
  const lockedNow = [];
  const nowActs = scanPage(win, doc, state, lockedNow).acts.filter((a) => !a.secondary);
  const lockedPrimary = lockedNow.some((a) => a.primary && !a.secondary);
  const res = {
    ok: true,
    text,
    // nút đang bấm được SAU lượt này (nút bị khóa tới khi đủ dữ liệu được báo riêng ở "locked" / "waiting")
    actions: nowActs.slice(0, 10).map((a) => ({ key: a.key, text: a.text, primary: a.primary })),
    locked: lockedNow.filter((a) => !a.secondary).slice(0, 5).map((a) => ({ text: a.text, primary: a.primary })),
    waiting: detectWaiting(text, state.alerts, lockedPrimary, nowActs.length),
    replayMiss: state.replayMiss || 0,
    alerts: state.alerts.slice(0, 5),
    fallback,
    timedOut: !finished,
    logs: state.logs.slice(-5),
    errors: state.errors.slice(0, 5),
  };
  win.close();
  return res;
}

// ------------------------------------------------------------------ main
function readStdin() {
  return new Promise((resolve, reject) => {
    const chunks = [];
    process.stdin.on("data", (c) => chunks.push(c));
    process.stdin.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    process.stdin.on("error", reject);
  });
}

function out(obj) {
  process.stdout.write(JSON.stringify(obj), () => process.exit(0));
}

const errors = [];
process.on("unhandledRejection", (e) => { errors.push(String((e && e.message) || e)); });
process.on("uncaughtException", (e) => { errors.push(String((e && e.message) || e)); });

(async () => {
  let req;
  try {
    req = JSON.parse(await readStdin());
  } catch (e) {
    return out({ ok: false, error: "Đầu vào không hợp lệ: " + e.message });
  }
  try {
    const html = String(req.html || "");
    if (req.mode === "inspect") return out(await inspect(html));
    if (req.mode === "run") {
      const opts = { history: req.history, seed: req.seed, actionText: req.actionText };
      return out(await run(html, req.values || {}, req.action || null, opts));
    }
    return out({ ok: false, error: "mode không hợp lệ" });
  } catch (e) {
    return out({ ok: false, error: String((e && e.message) || e).slice(0, 400) });
  }
})();
'''


def _is_html_doc(doc):
    name = (doc.file_name or "").lower()
    return name.endswith((".html", ".htm")) or (doc.mime_type or "").lower() == "text/html"


KIND_VN = {
    "text": "chữ", "textarea": "nhiều dòng", "number": "số", "select": "chọn 1", "radio": "chọn 1", "checkbox": "bật/tắt",
    "multiselect": "chọn nhiều", "range": "thanh trượt", "date": "ngày", "time": "giờ", "editable": "chữ",
}


def tool_schema(t):
    """Phần bot đã đọc được từ file HTML của tool (ô nhập + nút bấm), lưu sẵn trong DB lúc admin gửi file."""
    try:
        sc = json.loads(t["schema"] or "{}")
        return sc if isinstance(sc, dict) else {}
    except (ValueError, TypeError):
        return {}


def tool_summary(sc):
    """Admin xem lại bot đọc được gì từ file HTML (để kiểm tra trước khi cho khách dùng)."""
    fields, acts = sc.get("fields") or [], sc.get("actions") or []
    lines = [f"🔎 <b>Bot đọc được từ file:</b> {len(fields)} ô nhập"]
    for i, f in enumerate(fields[:12], 1):
        lines.append(f"   {i}. {esc(_short(f.get('label') or f.get('key'), 40))} <i>({KIND_VN.get(f.get('kind'), 'chữ')})</i>")
    if len(fields) > 12:
        lines.append(f"   … và {len(fields) - 12} ô nữa")
    use = [a for a in acts if not a.get("secondary")]
    lines.append("🔘 Nút chạy: " + (", ".join(f"<b>{esc(a['text'])}</b>" for a in use[:6]) if use else "<i>không có — tool tự tính khi nhập</i>"))
    nh = sc.get("needHint") or {}
    if nh.get("min"):
        lines.append(f"📐 Logic file: cần tích <b>≥ {int(nh['min'])}</b> ván mới dự đoán · <i>{esc(_short(nh.get('why'), 60))}</i>")
    else:
        lines.append("📐 Không thấy điều kiện tích đủ ván trong logic file → bot cho dự đoán ngay; nếu tool tự báo thiếu dữ liệu, bot sẽ nhắc khách nhập tiếp.")
    lk = [a for a in (sc.get("locked") or []) if a.get("text")]
    if lk:
        lines.append("🔒 Nút đang khóa lúc mở: " + ", ".join(f"<b>{esc(a['text'])}</b>" for a in lk[:4]) + " <i>(tool mở khóa khi đủ dữ liệu)</i>")
    for n in (sc.get("notes") or [])[:3]:
        lines.append("⚠️ " + esc(_short(n, 140)))
    for e in (sc.get("errors") or [])[:2]:
        lines.append("🛠 Lỗi script: <code>" + esc(_short(e, 120)) + "</code>")
    return "\n".join(lines)


_tool_sem = None
_tool_last = {}  # uid -> thời điểm chạy tool lần gần nhất (chống spam)
_tool_flags_cache = None
TOOL_CDN_CACHE = os.path.join(BASE, ".tool_runner", "cdn_cache")  # nơi tool_runner cache thư viện <script src> từ CDN


async def _tool_flags():
    """Cờ khoá tiến trình Node chạy tool: dùng Permission Model của Node (>= 22.13 / 23.5) nếu có —
    chỉ cho đọc tool_runner.js + node_modules + thư mục cache CDN; cấm ghi file khác, cấm spawn tiến trình / worker.
    jsdom KHÔNG phải sandbox bảo mật (script trong HTML có thể với tới tiến trình Node), nên đây là lớp chặn thêm."""
    global _tool_flags_cache
    if _tool_flags_cache is not None:
        return _tool_flags_cache
    d = os.path.dirname(os.path.realpath(TOOL_RUNNER)) or "."
    os.makedirs(TOOL_CDN_CACHE, exist_ok=True)
    cache = os.path.realpath(TOOL_CDN_CACHE)
    nm = os.path.join(os.path.dirname(os.path.abspath(TOOL_RUNNER)), "node_modules")
    reads = {os.path.realpath(TOOL_RUNNER), os.path.abspath(TOOL_RUNNER), os.path.realpath(nm), nm, cache}  # cả đường dẫn thật lẫn symlink
    flags = ["--permission", *[f"--allow-fs-read={x}" for x in sorted(reads)], f"--allow-fs-write={cache}"]
    ok = False
    try:
        p = await asyncio.create_subprocess_exec(
            TOOL_NODE, *flags, "-e", "0", stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
        )
        ok = (await asyncio.wait_for(p.wait(), 15)) == 0
    except (OSError, asyncio.TimeoutError):
        ok = False
    if not ok:
        log.warning("Node trên server không có --permission (cần Node >= 22.13): tool HTML chạy KHÔNG có lớp khoá file / tiến trình. Nên nâng Node.")
    _tool_flags_cache = flags if ok else []
    return _tool_flags_cache


def _tool_env():
    """Môi trường tối thiểu cho tiến trình Node: KHÔNG kế thừa BOT_TOKEN / SUNVIW_BOT_SECRET / mã API bank... của bot."""
    keep = ("PATH", "LANG", "LC_ALL", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "TOOL_ALLOW_NET", "TOOL_CDN_ALLOW")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env["TOOL_CDN_CACHE"] = TOOL_CDN_CACHE
    return env


async def tool_node(req, timeout):
    """Gọi tool_runner.js (Node + jsdom). Luôn trả dict; lỗi hạ tầng có cờ infra=True."""
    global _tool_sem
    setup_err = await tool_setup()
    if setup_err:
        return {"ok": False, "infra": True, "error": setup_err}
    if _tool_sem is None:
        _tool_sem = asyncio.Semaphore(TOOL_PARALLEL)
    async with _tool_sem:
        try:
            proc = await asyncio.create_subprocess_exec(
                TOOL_NODE, "--max-old-space-size=256", *(await _tool_flags()), TOOL_RUNNER,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                cwd=os.path.dirname(TOOL_RUNNER) or None, env=_tool_env(),
            )
        except FileNotFoundError:
            return {"ok": False, "infra": True, "error": f"Không chạy được Node.js (lệnh “{TOOL_NODE}”)."}
        try:
            out, err = await asyncio.wait_for(proc.communicate(json.dumps(req).encode("utf-8")), timeout)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
            return {"ok": False, "error": f"Tool chạy quá lâu (hơn {timeout}s) nên đã bị dừng."}
    txt = out.decode("utf-8", "replace").strip()
    if not txt:
        e = err.decode("utf-8", "replace").strip()
        if "Cannot find module" in e:
            return {"ok": False, "infra": True, "error": "Thiếu thư viện jsdom — xoá thư mục .tool_runner cạnh bot.py rồi khởi động lại bot để cài lại."}
        log.warning("tool_runner không trả dữ liệu: %s", e[-400:])
        return {"ok": False, "error": "Tool bị dừng giữa chừng (hết bộ nhớ hoặc script lỗi nặng)."}
    try:
        res = json.loads(txt.splitlines()[-1])
        return res if isinstance(res, dict) else {"ok": False, "error": "Kết quả không hợp lệ."}
    except ValueError:
        return {"ok": False, "error": "Kết quả không hợp lệ."}


def _decode_html(raw):
    for enc in ("utf-8-sig", "utf-16"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return raw.decode("utf-8", "replace")


async def tool_file_received(ctx, user, st, doc):
    """Admin chính gửi file (dạng Document) ở bước thêm tool / cập nhật tool.
    File .html -> bot đọc cấu trúc + logic (tool_runner inspect), khách dùng trực tiếp trong bot.
    File khác -> giữ kiểu cũ (khách nhận file để tải về)."""
    if not is_main(user["id"]):
        return
    chat, mid = st["chat"], st["msg"]
    back = st.get("back") or PROMPT_BACK[st["type"]]
    kb_back = K([[B("⬅️ Quay lại", callback_data=back)]])
    if not doc:  # gửi ảnh thường / không phải file
        await edit_or_send(
            ctx.bot, chat, mid,
            f"{prompt_of(st)}\n\n⚠️ <b>Cần gửi dạng FILE (Document).</b> Với ảnh: chọn <b>gửi dạng File</b>.",
            kb_back,
        )
        return
    if st["type"] == "tool_upd" and not _is_html_doc(doc):
        await edit_or_send(ctx.bot, chat, mid, f"{prompt_of(st)}\n\n⚠️ Chỉ nhận file <b>.html</b>.", kb_back)
        return
    if not _is_html_doc(doc):  # tool kiểu cũ: gửi file cho khách tải về
        nst = {
            "type": "tool_name", "chat": chat, "msg": mid, "back": back, "kind": "file",
            "fid": doc.file_id, "fuid": doc.file_unique_id, "fname": doc.file_name or "tool",
            "fsize": doc.file_size or 0, "mime": doc.mime_type or "",
        }
        ctx.user_data["await"] = nst
        await edit_or_send(ctx.bot, chat, mid, prompt_of(nst), K([[B("⬅️ Hủy", callback_data=back)]]))
        return

    # ---- file HTML: tải về, để tool_runner đọc cấu trúc + chạy thử phần khởi tạo
    if (doc.file_size or 0) > TOOL_HTML_MAX:
        await edit_or_send(ctx.bot, chat, mid, f"{prompt_of(st)}\n\n⚠️ File quá lớn (tối đa {fmt_size(TOOL_HTML_MAX)}).", kb_back)
        return
    await edit_or_send(ctx.bot, chat, mid, f"{prompt_of(st)}\n\n⏳ <i>Đang đọc logic trong file HTML...</i>", kb_back)
    try:
        f = await ctx.bot.get_file(doc.file_id)
        raw = bytes(await f.download_as_bytearray())
    except TelegramError:
        log.exception("Không tải được file HTML Share Tool")
        await edit_or_send(ctx.bot, chat, mid, f"{prompt_of(st)}\n\n⚠️ Không tải được file về, hãy gửi lại.", kb_back)
        return
    source = _decode_html(raw)
    res = await tool_node({"mode": "inspect", "html": source}, 25)
    if not res.get("ok"):
        await edit_or_send(ctx.bot, chat, mid, f"{prompt_of(st)}\n\n⚠️ <b>Không đọc được file:</b> {esc(_short(res.get('error'), 300))}", kb_back)
        return
    sc = {k: res.get(k) for k in ("fields", "actions", "defaultAction", "title", "notes", "errors", "locked", "needHint")}
    sc["fields"] = sc["fields"] or []
    sc["actions"] = sc["actions"] or []
    if not sc["fields"] and not sc["actions"]:  # không có gì để khách nhập / bấm -> không dùng được
        await edit_or_send(
            ctx.bot, chat, mid,
            f"{prompt_of(st)}\n\n⚠️ <b>Không thấy ô nhập hay nút bấm nào trong file</b> nên bot không chạy được tool này. "
            f"Hãy kiểm tra lại file .html (logic phải nằm trong thẻ &lt;script&gt; của file).",
            kb_back,
        )
        return
    now = int(time.time())
    if st["type"] == "tool_upd":  # thay file cho tool đã có (giữ tên + thống kê)
        ctx.user_data.pop("await", None)
        ok = db.execute(
            "UPDATE share_tools SET kind='html', html=?, schema=?, file_id=?, file_unique_id=?, file_name=?, file_size=?, mime=?, updated=? WHERE id=?",
            (source, json.dumps(sc, ensure_ascii=False), doc.file_id, doc.file_unique_id, doc.file_name or "tool.html", doc.file_size or len(raw),
             doc.mime_type or "text/html", now, st.get("tid") or 0),
        ).rowcount
        note = ("✅ Đã cập nhật file tool.\n" + tool_summary(sc)) if ok else "⚠️ Tool này không còn nữa."
        await edit_or_send(ctx.bot, chat, mid, *tools_admin_screen(st.get("page", 0), note))
        return
    nst = {
        "type": "tool_name", "chat": chat, "msg": mid, "back": back, "kind": "html", "html": source,
        "schema": json.dumps(sc, ensure_ascii=False), "summary": tool_summary(sc),
        "fid": doc.file_id, "fuid": doc.file_unique_id, "fname": doc.file_name or "tool.html",
        "fsize": doc.file_size or len(raw), "mime": doc.mime_type or "text/html",
    }
    ctx.user_data["await"] = nst
    await edit_or_send(ctx.bot, chat, mid, prompt_of(nst), K([[B("⬅️ Hủy", callback_data=back)]]))


# ============================== SHARE TOOL: KHÁCH DÙNG TOOL HTML NGAY TRONG BOT ==============================
# Luồng: chọn tool -> MÀN NHẬP (phiên + MD5; gửi cả 2 trong 1 tin cũng được) -> bot chạy chính JavaScript của file
# (tool_runner.js) và CHỈ hiện phần dự đoán -> nếu tool có nút Đúng / Sai: khách bấm, bot lưu ván đó rồi TỰ quay về màn nhập
# để làm ván mới (không có nút Đúng / Sai thì bấm "Nhập ván tiếp"). Dữ liệu nhập tay nằm trong ctx.user_data["toolrun"];
# tin nhắn khách gõ được route vào tool_text_in qua ctx.user_data["await"] (type tool_in).
# PHIÊN DÙNG TOOL: các lượt đã làm (ses["hist"]) được phát lại mỗi lần chạy, nhờ vậy tool tích đủ ván mới dự đoán được
# (số ván do bot tự đọc từ logic file). Dữ liệu được LƯU vào bảng tool_ses sau mỗi lượt (sống qua cả lúc bot khởi động lại)
# và CHỈ bị XÓA khi khách thoát tool (Share Tool / Trang chủ / mục khác / /start) -> quay về trang nạp tiền / mua key.

TOOL_SESSION_CALLBACKS = ("tlv:", "tlk:", "tla:", "tlp", "tlg", "tlm")  # nút bấm TRONG phiên dùng tool


def tool_drop(ctx, uid=None, keep_saved=False):
    """Khách THOÁT tool: xóa dữ liệu phiên trong RAM và (trừ khi keep_saved) cả bản đã lưu trong database của khách này."""
    ctx.user_data.pop("toolrun", None)
    if uid and not keep_saved:
        try:
            db.execute("DELETE FROM tool_ses WHERE user_id=?", (uid,))
        except sqlite3.Error:
            log.exception("Không xóa được dữ liệu tool đã lưu của %s", uid)


def tool_ses_save(uid, ses):
    """Lưu các ván khách đã nhập (kèm đúng / sai) sau mỗi lượt chạy, để tool dự đoán tiếp kể cả khi bot khởi động lại."""
    meta = {
        "ok": int((ses.get("tally") or {}).get("ok", 0)), "bad": int((ses.get("tally") or {}).get("bad", 0)),
        "rounds": int(ses.get("rounds") or 0), "main": ses.get("main"),
    }
    try:
        db.execute(
            "INSERT INTO tool_ses(user_id,tool_id,ver,seed,hist,meta,updated) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(user_id,tool_id) DO UPDATE SET ver=excluded.ver, seed=excluded.seed, hist=excluded.hist, "
            "meta=excluded.meta, updated=excluded.updated",
            (uid, ses["tid"], ses["ver"], ses["seed"], json.dumps(ses["hist"], ensure_ascii=False), json.dumps(meta), int(time.time())),
        )
    except sqlite3.Error:
        log.exception("Không lưu được dữ liệu tool của %s", uid)


def tool_ses_load(uid, t):
    """Dữ liệu đã lưu của khách cho đúng tool này (None nếu chưa có / admin đã thay file HTML mới)."""
    try:
        db.execute("DELETE FROM tool_ses WHERE user_id=? AND tool_id!=?", (uid, t["id"]))  # chỉ giữ dữ liệu của tool đang dùng
        r = db.execute("SELECT * FROM tool_ses WHERE user_id=? AND tool_id=?", (uid, t["id"])).fetchone()
        if not r:
            return None
        hist, meta = json.loads(r["hist"] or "[]"), json.loads(r["meta"] or "{}")
        if r["ver"] != t["updated"] or not isinstance(hist, list) or not hist or not isinstance(meta, dict):
            db.execute("DELETE FROM tool_ses WHERE user_id=? AND tool_id=?", (uid, t["id"]))
            return None
        seed = int(r["seed"]) if r["seed"] is not None else secrets.randbits(31)
        return {"hist": hist, "seed": seed, "meta": meta}
    except (sqlite3.Error, ValueError, TypeError):
        log.exception("Không đọc được dữ liệu tool đã lưu của %s", uid)
        return None


TOOL_FB_POS = ("dung", "trung", "thang", "win", "correct", "right")  # nút báo "dự đoán ĐÚNG" của tool
TOOL_FB_NEG = ("sai", "truot", "thua", "lose", "wrong")  # nút báo "dự đoán SAI"
TOOL_FB_FILLER = {"ket", "qua", "du", "doan", "da", "la", "bao", "phien", "nay", "van"}  # "Dự đoán đúng", "Kết quả sai"...


def _nrm(s):
    """Chữ thường, bỏ dấu tiếng Việt."""
    s = unicodedata.normalize("NFD", str(s or "").lower().replace("đ", "d"))
    return "".join(c for c in s if not unicodedata.combining(c))


def tool_fb_kind(text):
    """Nút của tool có phải nút báo Đúng / Sai (hoặc nút kết quả thật TÀI / XỈU) không? -> 'ok' | 'bad' | 'tai' | 'xiu' | None. Chỉ nhận chữ ngắn BẮT ĐẦU bằng từ khóa
    (\"Đúng\", \"Sai rồi\", \"Dự đoán đúng\", \"✅\"), nên \"Xóa nội dung\" hay \"Dự đoán\" không bị nhầm."""
    raw = str(text or "")
    toks = re.findall(r"[a-z0-9]+", _nrm(raw))
    if not toks:
        return "ok" if re.search("[✅✔☑👍]", raw) else ("bad" if re.search("[❌✖✘👎]", raw) else None)
    if len(toks) > 4:
        return None
    while toks and toks[0] in TOOL_FB_FILLER:
        toks.pop(0)
    if not toks or len(toks) > 2:
        return None
    if toks[0] in TOOL_FB_POS:
        return "ok"
    if toks[0] in TOOL_FB_NEG:
        return "bad"
    return toks[0] if len(toks) == 1 and toks[0] in ("tai", "xiu") else None  # nút KẾT QUẢ THẬT: tool tự chấm đúng / sai


def tool_acts(t, ses):
    """Các nút chạy đang dùng được: sau lượt gần nhất (nếu có), không thì theo file lúc mới mở."""
    if ses.get("acts") is not None:
        return ses["acts"]
    return [a for a in tool_schema(t).get("actions") or [] if not a.get("secondary")]


def tool_act_rows(acts, fb=False):
    """Nút của tool. fb=False: nút chạy / dự đoán · fb=True: nút Đúng / Sai. Chỉ số trong callback tla:<k> là vị trí trong CẢ danh sách acts."""
    btns = []
    for k, a in enumerate(acts):
        kind = tool_fb_kind(a.get("text"))
        if bool(kind) != fb:
            continue
        label = re.sub(r"^[^\w]+", "", str(a.get("text") or "")).strip() or str(a.get("text") or "")
        icon = {"ok": "✅", "bad": "❌", "tai": "🎲", "xiu": "🎲"}.get(kind, "▶️")
        btns.append(B(f"{icon} {_short(label, 28)}", callback_data=f"tla:{k}"))
    return [btns[j:j + 2] for j in range(0, len(btns), 2)]


def tool_need_hint(t):
    """Số ván tối thiểu bot ĐỌC ĐƯỢC từ logic file (None = không thấy điều kiện tích ván)."""
    try:
        n = int(((tool_schema(t).get("needHint") or {}).get("min")) or 0)
    except (TypeError, ValueError):
        n = 0
    return n if 2 <= n <= TOOL_NEED_MAX else None


def tool_wait_note(t, ses):
    """Dòng nhắc khi tool chưa đủ dữ liệu để dự đoán (lấy số ván từ chính tool, không thì từ logic file)."""
    w = ses.get("wait")
    if not w:
        return ""
    n = len(ses.get("hist") or [])
    need = w.get("need") or tool_need_hint(t)
    have = w.get("have")
    if need and have is not None:
        prog = f"đã có <b>{have}/{need}</b>"
    elif need:
        prog = f"đã nhập <b>{n}</b> lượt · cần khoảng <b>{need}</b>"
    elif w.get("remain"):
        prog = f"còn thiếu <b>{w['remain']}</b>"
    else:
        prog = f"đã nhập <b>{n}</b> lượt"
    return f"⏳ <b>Tool chưa đủ dữ liệu để dự đoán</b> ({prog}). Nhập tiếp, đủ là tool tự dự đoán."


def tool_hist_line(ses):
    """Dòng thống kê trên màn nhập: số ván đã lưu + đúng / sai thật khách đã báo."""
    tl = ses.get("tally") or {}
    ok, bad = int(tl.get("ok", 0)), int(tl.get("bad", 0))
    n = ok + bad or int(ses.get("rounds") or 0)
    if not n:
        return ""
    s = f"📚 Đã lưu <b>{n}</b> ván"
    if ok + bad:
        s += f" · ✅ {ok} · ❌ {bad} ({round(ok * 100 / (ok + bad))}%)"
    return s + " · <i>thoát tool là xóa hết</i>"


def _tool_is_md5_field(f):
    return bool(re.search(r"md5|hash", _nrm(f"{f.get('label') or ''} {f.get('key') or ''}")))


def tool_multi_ok(fields, i):
    """Còn ≥2 ô nhập chữ trong đó có ô MD5 -> khách được gửi cả phiên + MD5 trong 1 tin."""
    rest = fields[i:]
    return (len(rest) >= 2 and any(_tool_is_md5_field(f) for f in rest)
            and all(f.get("kind") not in ("select", "radio", "checkbox", "multiselect", "textarea") for f in rest))


def tool_multi_fill(fields, i, text):
    """Khách gửi nhiều ô trong 1 tin (vd \"2458136 5d41402abc4b2a76b9719d911017c592\") -> {key: giá trị} cho các ô còn lại.
    Chỉ nhận khi có ĐÚNG 1 chuỗi MD5 (32 ký tự hex) và số phần tử khớp số ô còn lại; MD5 tự về đúng ô MD5 dù gõ trước hay sau.
    Không khớp -> None, bot hỏi từng ô như cũ."""
    if not tool_multi_ok(fields, i):
        return None
    rest = fields[i:]
    toks = text.split()
    if len(toks) != len(rest):
        return None
    hx = [k for k, tk in enumerate(toks) if re.fullmatch(r"[0-9a-fA-F]{32}", tk)]
    if len(hx) != 1:
        return None
    md5f = [k for k, f in enumerate(rest) if _tool_is_md5_field(f)]
    if len(md5f) == 1 and md5f[0] != hx[0]:
        toks[md5f[0]], toks[hx[0]] = toks[hx[0]], toks[md5f[0]]
    out = {}
    for f, tk in zip(rest, toks):
        if f.get("kind") == "number":
            tk = tk.replace(",", ".")
            if not re.fullmatch(r"-?\d+(\.\d+)?", tk):
                return None
        out[f["key"]] = tk
    return out


def tool_trim(ses):
    """Phiên quá dài: bỏ ván CŨ NHẤT (cả cặp dự đoán + đúng / sai) để dùng tiếp, không bắt khách xóa dữ liệu."""
    h = ses["hist"]
    if len(h) < TOOL_HIST_MAX:
        return
    cut = len(h) - (TOOL_HIST_MAX - 2)
    while cut < len(h) and h[cut].get("fb"):  # không cắt giữa 1 ván: bước đúng / sai phải đi sau bước dự đoán của nó
        cut += 1
    del h[:cut]


def tool_session(ctx):
    ses = ctx.user_data.get("toolrun")
    if not ses:
        return None, None
    t = db.execute("SELECT * FROM share_tools WHERE id=?", (ses["tid"],)).fetchone()
    if not t or t["updated"] != ses["ver"] or (t["kind"] or "file") != "html":  # tool bị xóa / admin vừa thay file
        ctx.user_data.pop("toolrun", None)
        return None, None
    return ses, t


def _val_short(v, n=40):
    return esc(_short(v, n))


def tool_step_view(t, ses, note=""):
    """Màn hình của bước hiện tại. Trả (text, kb, cần_gõ_chữ)."""
    sc = tool_schema(t)
    fields = sc.get("fields") or []
    i = ses["i"]
    head = f"🧰 <b>{esc(t['name'])}</b>\n{LINE}\n"
    if ses.get("hist"):
        head += tool_hist_line(ses) + "\n\n"
    nav = [B("⬅️ Share Tool", callback_data=f"tls:{ses['page']}"), B("🚪 Thoát tool", callback_data="home")]
    done = [
        f"✔️ {esc(_short(f.get('label'), 24))}: <code>{_val_short(ses.get('disp', {}).get(f['key'], ses['vals'][f['key']]), 30)}</code>"
        for f in fields[:i] if f["key"] in ses["vals"]
    ]
    done_txt = ("\n".join(done[-6:]) + "\n\n") if done else ""
    if i >= len(fields):  # hết ô nhập -> chọn nút để chạy
        rows = tool_act_rows(tool_acts(t, ses))
        if fields:
            rows.append([B("◀️ Sửa bước trước", callback_data="tlp")])
        rows.append(nav)
        return head + done_txt + (f"{note}\n\n" if note else "") + "👇 <b>Chọn thao tác để chạy:</b>", K(rows), False

    f = fields[i]
    kind = f.get("kind")
    lines = [f"📝 Bước <b>{i + 1}/{len(fields)}</b> · <b>{esc(_short(f.get('label') or f.get('key'), 60))}</b>"]
    if f.get("placeholder"):
        lines.append(f"💡 Ví dụ: <code>{_val_short(f['placeholder'], 80)}</code>")
    rows, typing = [], False
    default = f.get("default")
    if kind in ("select", "radio"):
        lines.append("👇 Chọn một mục:")
        btns = []
        for k, o in enumerate((f.get("options") or [])[:TOOL_OPT_MAX]):
            mark = " ✓" if str(o.get("value")) == str(default) else ""
            btns.append(B(_short((o.get("label") or o.get("value") or "—"), 26) + mark, callback_data=f"tlv:{i}:{k}"))
        rows += [btns[j:j + 2] for j in range(0, len(btns), 2)]
    elif kind == "checkbox":
        lines.append("👇 Bật hay tắt?")
        rows.append([B("✅ Bật", callback_data=f"tlv:{i}:1"), B("❌ Tắt", callback_data=f"tlv:{i}:0")])
    else:
        typing = True
        if kind == "multiselect":
            lines.append("📋 Các mục: " + ", ".join(esc(_short(o.get("label") or o.get("value"), 20)) for o in (f.get("options") or [])[:15]))
            lines.append("✍️ Gõ các mục muốn chọn, cách nhau bằng dấu phẩy.")
        elif kind == "number":
            rng = " · ".join(x for x in (f"từ {f['min']}" if f.get("min") not in (None, "") else "", f"đến {f['max']}" if f.get("max") not in (None, "") else "") if x)
            lines.append("✍️ Gõ một <b>số</b> rồi gửi vào đây" + (f" ({rng})" if rng else "") + ".")
        elif kind == "textarea":
            lines.append("✍️ Gõ hoặc dán dữ liệu rồi gửi vào đây (nhiều dòng được).")
        else:
            lines.append("✍️ Gõ giá trị rồi gửi vào đây.")
        if default not in ("", None):
            lines.append(f"Mặc định: <code>{_val_short(default, 60)}</code>")
        if default not in ("", None) or not f.get("required"):
            rows.append([B("⏭ Giữ mặc định" if default not in ("", None) else "⏭ Bỏ qua", callback_data=f"tlk:{i}")])
    if typing and tool_multi_ok(fields, i):
        lines.append("⚡ <i>Nhập nhanh: gửi " + " + ".join(f"<b>{esc(_short(x.get('label') or x.get('key'), 20))}</b>" for x in fields[i:])
                     + " trong 1 tin, cách nhau bằng dấu cách — tool dự đoán ngay.</i>")
    if i > 0:
        rows.append([B("◀️ Bước trước", callback_data="tlp")])
    rows.append(nav)
    return head + done_txt + (f"{note}\n\n" if note else "") + "\n".join(lines), K(rows), typing


async def tool_render(ctx, ses, t, q=None, note=""):
    """Hiện bước hiện tại (sửa tại tin cũ) và bật / tắt chế độ chờ khách gõ chữ."""
    text, kb, typing = tool_step_view(t, ses, note)
    if typing:
        ctx.user_data["await"] = {"type": "tool_in", "chat": ses["chat"], "msg": ses["msg"], "back": "tls"}
    else:
        ctx.user_data.pop("await", None)
    if q is not None:
        m = await show(q, ctx, text, kb)
    else:
        m = await edit_or_send(ctx.bot, ses["chat"], ses["msg"], text, kb)
    if m is not None and getattr(m, "message_id", None):
        ses["msg"] = m.message_id
        if typing:
            ctx.user_data["await"]["msg"] = m.message_id


async def tool_begin(q, ctx, t, page):
    sc = tool_schema(t)
    if not sc.get("fields") and not sc.get("actions"):
        await show(q, ctx, *tools_screen(page))
        return "Tool này chưa đọc được ô nhập / nút bấm nào, vui lòng báo admin."
    saved = tool_ses_load(q.from_user.id, t)  # còn dữ liệu đã lưu (chưa thoát tool, vd bot vừa khởi động lại) -> làm tiếp
    meta = (saved or {}).get("meta") or {}
    ses = {
        "tid": t["id"], "ver": t["updated"], "page": page, "vals": {}, "i": 0, "act": None,
        "chat": q.message.chat_id, "msg": q.message.message_id, "busy": False,
        "hist": saved["hist"] if saved else [], "acts": None, "wait": None,
        "seed": saved["seed"] if saved else secrets.randbits(31),  # phiên mới = dữ liệu trống
        "tally": {"ok": int(meta.get("ok") or 0), "bad": int(meta.get("bad") or 0)},
        "rounds": int(meta.get("rounds") or 0), "main": meta.get("main"),
    }
    ctx.user_data["toolrun"] = ses
    need = tool_need_hint(t)
    if saved:
        note = "♻️ Đã khôi phục các ván bạn đã lưu. Nhập ván tiếp theo để tool dự đoán tiếp."
    else:
        note = (f"ℹ️ Theo logic trong file, tool cần tích khoảng <b>{need}</b> ván rồi mới dự đoán. "
                f"Bot sẽ hỏi lần lượt, đủ dữ liệu là tự dự đoán.") if need else ""
    await tool_advance(ctx, ses, t, q.from_user.id, q, note)


async def tool_advance(ctx, ses, t, uid, q=None, note=""):
    """Còn ô nhập -> hỏi tiếp. Nhập đủ -> CHẠY LUÔN nút dự đoán (nút Đúng / Sai không bao giờ tự bấm);
    chỉ khi tool có nhiều nút dự đoán mà chưa biết dùng nút nào mới hỏi chọn."""
    if ses["i"] < len(tool_schema(t).get("fields") or []):
        return await tool_render(ctx, ses, t, q, note)
    acts = tool_acts(t, ses)
    main = [a for a in acts if not tool_fb_kind(a.get("text"))] or acts  # tool chỉ còn nút đúng / sai -> như cũ
    if len(main) > 1:
        if ses.get("main") in [a["key"] for a in main]:
            return await tool_run(ctx, ses, t, uid, ses["main"], q)
        ctx.user_data.pop("await", None)
        return await tool_render(ctx, ses, t, q, note)
    return await tool_run(ctx, ses, t, uid, main[0]["key"] if main else None, q)


_VERDICT_KEY = re.compile(r"\b(vote|ket luan|chot|tong hop|tong ket)\b")  # dòng chốt của tool
_VERDICT_BAD = re.compile(r"\b(bam|nhap|khi co)\b")  # "khi có kết quả bấm TÀI / XỈU..." là hướng dẫn, KHÔNG phải kết luận
_ARROW = re.compile(r"(?:→|->|=>|:)\s*(?:du doan\s*)?(tai|xiu|skip)\b[^a-z]{0,15}$")  # "... → TÀI", "Dự đoán: XỈU (6/9)"
_DIRECT = re.compile(r"^[^a-z0-9]*(?:du doan|ket luan|chot)\b[^a-z0-9]*(?:phien\s*\d+[^a-z0-9]*)?(tai|xiu|skip)\b[^a-z]{0,15}$")
_STAND = re.compile(r"^[^a-z0-9]*(tai|xiu|skip)[^a-z0-9]*$")  # dòng chỉ có đúng 1 chữ TÀI / XỈU / SKIP (ô kết quả lớn của tool)


def _verdict_counts(n):
    """Dòng có số phiếu cả 2 bên (\"TÀI 6 / XỈU 3\", \"6 TÀI - 3 XỈU\") -> bên nhiều phiếu hơn; hòa / không rõ -> None."""
    n = re.sub(r"\b\d+\s*(?:logic|l)\b", " ", n)  # "9 logic" là số logic, không phải phiếu
    cnt = {}
    for m in re.finditer(r"(\d+)\s*(tai|xiu)\b", n):
        cnt.setdefault(m.group(2), int(m.group(1)))
    if len(cnt) < 2:
        cnt = {}
        for m in re.finditer(r"\b(tai|xiu)\b\s*[:=\-x]?\s*(\d+)", n):
            cnt.setdefault(m.group(1), int(m.group(2)))
    if len(cnt) == 2 and cnt["tai"] != cnt["xiu"]:
        return max(cnt, key=cnt.get)
    return None


def tool_verdict(text):
    """Lấy KẾT LUẬN 'TÀI' / 'XỈU' từ chữ tool in ra (dòng 'Vote ... → TÀI', 'Dự đoán: XỈU'...). Không chắc -> None
    (khi đó bot hiện nguyên văn như cũ, không đoán bừa). Các dòng chi tiết từng logic [L1] ... → TÀI không bao giờ được lấy."""
    N = [_nrm(x.strip()) for x in str(text or "").splitlines() if x.strip()]

    def ok_line(n):
        return not _VERDICT_BAD.search(n) and "?" not in n

    def name(s):
        return {"tai": "TÀI", "xiu": "XỈU", "skip": "SKIP"}[s]

    idx = next((i for i in range(len(N) - 1, -1, -1) if _VERDICT_KEY.search(N[i]) and ok_line(N[i])), None)
    if idx is not None:
        n = N[idx]  # trên chính dòng chốt: mũi tên · chỉ 1 bên xuất hiện · số phiếu
        m = _ARROW.search(n)
        if m:
            return name(m.group(1))
        sides = set(re.findall(r"\b(tai|xiu|skip)\b", n))
        if len(sides) == 1:
            return name(sides.pop())
        s = _verdict_counts(n) if sides == {"tai", "xiu"} else None
        if s:
            return name(s)
        for n in N[idx + 1: idx + 4]:  # dòng ngay sau: chỉ nhận mũi tên / "dự đoán: X" / số phiếu cả 2 bên, KHÔNG nhận dòng chỉ nhắc 1 bên
            if not ok_line(n):
                continue
            m = _ARROW.search(n) or _DIRECT.match(n)
            if m:
                return name(m.group(1))
            s = _verdict_counts(n)
            if s:
                return name(s)
    for n in N[-8:]:
        m = _DIRECT.match(n) if ok_line(n) else None
        if m:
            return name(m.group(1))
    stand = {m.group(1) for m in (_STAND.match(n) for n in N) if m}  # không có dòng chốt: lấy ô kết quả lớn, nếu chỉ có 1 giá trị
    return name(stand.pop()) if len(stand) == 1 else None


def tool_compact(t, ses, text):
    """Màn gọn: chỉ Phiên · MD5 · Dự đoán. None nếu không tách được kết luận chắc chắn."""
    side = tool_verdict(text)
    if not side:
        return None
    sv = tool_session_value(t, ses)
    if not sv:
        m = re.search(r"phien\s*:?\s*#?(\d+)", _nrm(text))
        sv = m.group(1) if m else ""
    md5 = ""
    for f in tool_schema(t).get("fields") or []:
        if _tool_is_md5_field(f):
            md5 = str(ses["vals"].get(f["key"]) or "").strip()
            break
    if not md5:
        m = re.search(r"\b[0-9a-fA-F]{32}\b", text)
        md5 = m.group(0) if m else ""
    out = ["🎯 <b>DỰ ĐOÁN</b>"]
    if sv:
        out.append(f"📌 Phiên: <code>{esc(_short(sv, 24))}</code>")
    if md5:
        out.append(f"🔑 MD5: <code>{esc(_short(md5, 64))}</code>")
    out.append(f"🔮 Dự đoán: <b>{side}</b>" + (" <i>(bỏ qua phiên này)</i>" if side == "SKIP" else ""))
    return "\n".join(out)


def tool_session_value(t, ses):
    """Số phiên khách đã nhập (ô có nhãn 'phiên' / 'session'), để ghi vào dòng dự đoán."""
    for f in tool_schema(t).get("fields") or []:
        n = _nrm(f"{f.get('label') or ''} {f.get('key') or ''}")
        if re.search(r"phien|session", n) and not re.search(r"md5|hash", n):
            return str(ses["vals"].get(f["key"]) or "").strip()
    return ""


def tool_result_view(t, ses, res, uid):
    """Màn kết quả GỌN: chỉ dự đoán (kèm số phiên). Tool có nút Đúng / Sai -> hiện nút đó để khách báo rồi bot lưu + về màn nhập."""
    head = f"🧰 <b>{esc(t['name'])}</b>\n{LINE}\n"
    body = []
    if not res.get("ok"):
        body.append("⚠️ " + esc(_short(res.get("error") or "Không chạy được tool.", 300)))
        if res.get("infra") and not is_main(uid):
            body = ["⚠️ Tool đang tạm thời không chạy được, vui lòng báo admin."]
    else:
        text = (res.get("text") or "").strip()
        compact = tool_compact(t, ses, text) if text else None
        if compact:  # tách được kết luận -> bỏ hết đoạn phân tích dài, chỉ giữ Phiên · MD5 · Dự đoán
            body.append(compact)
        elif text:  # không chắc kết luận nằm ở đâu -> hiện nguyên văn (không đoán bừa)
            sv = tool_session_value(t, ses)
            body.append("🎯 <b>DỰ ĐOÁN" + (f" PHIÊN <code>{esc(_short(sv, 24))}</code>" if sv else "") + "</b>\n" + esc(text[:3500]))
        for a in ([] if compact else (res.get("alerts") or [])):
            body.append("💬 Tool báo: " + esc(_short(a, 300)))
        if not text and not res.get("alerts"):
            body.append("⚠️ Tool chưa trả về kết quả. Hãy nhập tiếp hoặc kiểm tra lại dữ liệu.")
        if res.get("timedOut"):
            body.append("<i>⏱ Tool xử lý hơi lâu, kết quả có thể chưa đầy đủ.</i>")
        errs = res.get("errors") or []
        if errs and is_admin(uid):  # lỗi script trong file HTML: chỉ admin thấy để sửa file
            body.append("🛠 <i>Lỗi script (chỉ admin thấy):</i> <code>" + esc(_short(" | ".join(errs[:3]), 300)) + "</code>")
    if res.get("ok") and ses.get("wait"):
        body.append(tool_wait_note(t, ses))
    if res.get("ok") and res.get("replayMiss") and is_admin(uid):  # nút ở lượt cũ bị khóa / đổi tên -> dữ liệu tích ván có thể thiếu
        body.append(f"🛠 <i>Chỉ admin thấy: {int(res['replayMiss'])} lượt cũ không phát lại được (nút bị khóa hoặc đổi tên) — dữ liệu tích ván có thể thiếu.</i>")
    fields = tool_schema(t).get("fields") or []
    acts = tool_acts(t, ses)
    fb_rows = tool_act_rows(acts, fb=True) if res.get("ok") else []
    rows = []
    if fb_rows:
        kinds = {tool_fb_kind(a.get("text")) for a in acts}
        if kinds & {"tai", "xiu"} and not kinds & {"ok", "bad"}:
            body.append("👇 <b>Có kết quả thật thì bấm TÀI / XỈU</b> để tool chấm đúng / sai. Bot lưu lại và quay về màn nhập ván mới.")
        else:
            body.append("👇 <b>Ván này dự đoán đúng hay sai?</b> Chọn xong bot lưu lại và quay về màn nhập ván mới.")
        rows += fb_rows
        if fields:
            rows.append([B("⏭ Bỏ qua, nhập ván tiếp", callback_data="tlm")])
    else:
        if fields:
            rows.append([B("➕ Nhập ván tiếp", callback_data="tlm")])
        rows += tool_act_rows(acts)
        if not fields and not acts:
            rows.append([B("🔄 Chạy lại", callback_data="tlg")])
    rows.append([B("⬅️ Share Tool", callback_data=f"tls:{ses['page']}"), B("🚪 Thoát tool", callback_data="home")])
    return head + "\n\n".join(body), K(rows)


async def tool_run(ctx, ses, t, uid, action, q=None, fb=None):
    """Chạy tool bằng dữ liệu khách đã nhập và hiện kết quả. fb = 'ok' / 'bad' khi khách vừa bấm nút Đúng / Sai:
    chạy xong thì LƯU ván đó và tự quay về màn nhập ván mới."""
    if ses.get("busy"):
        return "⏳ Tool đang chạy, vui lòng đợi."
    tool_trim(ses)
    atext = next((a["text"] for a in tool_acts(t, ses) if a["key"] == action), None)
    if atext is None and ses["hist"] and ses["hist"][-1]["action"] == action:
        atext = ses["hist"][-1]["text"]
    ses["busy"] = True
    ctx.user_data.pop("await", None)
    try:
        wait = TOOL_COOLDOWN - (time.time() - _tool_last.get(uid, 0))
        if wait > 0:
            await asyncio.sleep(min(wait, TOOL_COOLDOWN))
        _tool_last[uid] = time.time()
        wait_txt = f"🧰 <b>{esc(t['name'])}</b>\n{LINE}\n⏳ <i>Đang chạy tool, vui lòng đợi...</i>"
        if q is not None:
            m = await show(q, ctx, wait_txt, None)
        else:
            m = await edit_or_send(ctx.bot, ses["chat"], ses["msg"], wait_txt, None)
        if m is not None and getattr(m, "message_id", None):
            ses["msg"] = m.message_id
        req = {
            "mode": "run", "html": t["html"] or "", "values": ses["vals"], "action": action, "actionText": atext,
            "history": ses["hist"], "seed": ses["seed"],
        }
        res = await tool_node(req, TOOL_TIMEOUT + len(ses["hist"]) // 2)
        if res.get("ok"):
            ses["hist"].append({"values": dict(ses["vals"]), "action": action, "text": atext, "fb": fb})
            if fb:  # khách báo đúng / sai (hoặc kết quả thật) -> cộng thống kê
                key = fb
                if fb in ("tai", "xiu"):  # kết quả thật: đúng nếu trùng dự đoán; dự đoán SKIP / không rõ thì không tính
                    key = ("ok" if ses.get("pred") == ("TÀI" if fb == "tai" else "XỈU") else "bad") if ses.get("pred") in ("TÀI", "XỈU") else None
                ses["fb_key"] = key
                if key:
                    ses.setdefault("tally", {})[key] = int(ses.get("tally", {}).get(key, 0)) + 1
            else:
                ses["main"] = action
                ses["rounds"] = int(ses.get("rounds") or 0) + 1
                ses["pred"] = tool_verdict(res.get("text") or "")  # để đối chiếu khi khách bấm kết quả thật
            if isinstance(res.get("actions"), list):  # runner riêng (TOOL_RUNNER) không trả -> giữ nút theo file
                ses["acts"] = res["actions"]
            w = res.get("waiting")
            ses["wait"] = w if isinstance(w, dict) else None
            now = int(time.time())  # tính 1 lượt dùng
            db.execute(
                "INSERT INTO share_tool_dl(tool_id,user_id,cnt,first_at,last_at) VALUES(?,?,1,?,?) "
                "ON CONFLICT(tool_id,user_id) DO UPDATE SET cnt=cnt+1, last_at=excluded.last_at",
                (t["id"], uid, now, now),
            )
            tool_ses_save(uid, ses)  # lưu dữ liệu khách ngay sau mỗi lượt (chỉ xóa khi khách thoát tool)
        elif res.get("infra"):
            log.error("Share Tool #%s không chạy được: %s", t["id"], res.get("error"))
        fields = tool_schema(t).get("fields") or []
        if res.get("ok") and fb and fields:
            # khách vừa báo đúng / sai -> đã lưu, về thẳng màn nhập phiên + MD5 để làm ván mới
            ses["i"], ses["vals"], ses["disp"] = 0, {}, {}
            if fb in ("ok", "bad"):
                note = "💾 <b>Đã lưu ván vừa rồi:</b> " + ("✅ Đúng" if fb == "ok" else "❌ Sai")
            else:
                real = "TÀI" if fb == "tai" else "XỈU"
                k = ses.get("fb_key")
                note = f"💾 <b>Đã lưu ván vừa rồi:</b> kết quả thật <b>{real}</b>" + (
                    (" → ✅ Đúng" if k == "ok" else " → ❌ Sai") if k else " <i>(dự đoán SKIP, không tính đúng / sai)</i>")
            if ses.get("wait"):
                note += "\n" + tool_wait_note(t, ses)
            await tool_render(ctx, ses, t, None, note)
            return
        if res.get("ok") and ses.get("wait") and ses["wait"].get("by") == "locked" and fields:
            # nút chính đang khóa, không còn nút nào bấm được => tool chỉ còn thiếu dữ liệu: hỏi luôn lượt nhập kế tiếp
            ses["i"], ses["vals"], ses["disp"] = 0, {}, {}
            shown = (res.get("text") or "").strip()
            note = tool_wait_note(t, ses) + (f"\n\n📊 {esc(_short(shown, 600))}" if shown else "")
            await tool_render(ctx, ses, t, None, note)
            return
        text, kb = tool_result_view(t, ses, res, uid)
        m = await edit_or_send(ctx.bot, ses["chat"], ses["msg"], text, kb)
        if m is not None and getattr(m, "message_id", None):
            ses["msg"] = m.message_id
    finally:
        ses["busy"] = False


async def tool_cb(q, ctx, data, user):
    """Các nút trong lúc dùng tool: chọn giá trị (tlv) · giữ mặc định (tlk) · bước trước (tlp) · bấm nút của tool, gồm Đúng / Sai (tla) · chạy lại (tlg) · nhập ván tiếp (tlm)."""
    uid = user["id"]
    ses, t = tool_session(ctx)
    if not ses:
        await show(q, ctx, *tools_screen(0))
        return "Phiên dùng tool đã hết hạn, hãy chọn lại tool."
    if q.message.message_id != ses["msg"]:  # nút trên tin cũ: không cho đụng vào dữ liệu phiên mới
        return "Nút này thuộc phiên cũ (dữ liệu đã xóa). Hãy dùng tin nhắn mới nhất."
    if ses.get("busy"):
        return "⏳ Tool đang chạy, vui lòng đợi."
    ses["chat"], ses["msg"] = q.message.chat_id, q.message.message_id
    sc = tool_schema(t)
    fields = sc.get("fields") or []
    p = data.split(":")
    cmd = p[0]
    if cmd == "tlp":
        ses["i"] = max(0, min(ses["i"], len(fields)) - 1)
        return await tool_advance(ctx, ses, t, uid, q)
    if cmd == "tlm":  # nhập lượt mới, GIỮ các lượt đã nhập
        ses["i"], ses["vals"], ses["disp"] = 0, {}, {}
        return await tool_render(ctx, ses, t, q)
    if cmd == "tlg":  # tool không có nút: chạy thêm 1 lượt
        return await tool_run(ctx, ses, t, uid, None, q)
    if cmd == "tla":
        acts = tool_acts(t, ses)
        if len(p) < 2 or not p[1].isdigit() or int(p[1]) >= len(acts):
            return
        a = acts[int(p[1])]
        return await tool_run(ctx, ses, t, uid, a["key"], q, fb=tool_fb_kind(a.get("text")))
    # tlv / tlk: thuộc ô đang hỏi
    if len(p) < 2 or not p[1].isdigit() or int(p[1]) != ses["i"] or ses["i"] >= len(fields):
        return await tool_advance(ctx, ses, t, uid, q)  # nút của bước cũ: hiện lại bước hiện tại
    f = fields[ses["i"]]
    if cmd == "tlk":
        ses["vals"].pop(f["key"], None)
        ses.setdefault("disp", {}).pop(f["key"], None)
    elif cmd == "tlv" and len(p) > 2 and p[2].isdigit():
        k = int(p[2])
        if f.get("kind") == "checkbox":
            ses["vals"][f["key"]] = "1" if k == 1 else "0"
            ses.setdefault("disp", {})[f["key"]] = "Bật" if k == 1 else "Tắt"
        else:
            opts = (f.get("options") or [])[:TOOL_OPT_MAX]
            if k >= len(opts):
                return
            ses["vals"][f["key"]] = opts[k].get("value", "")
            ses.setdefault("disp", {})[f["key"]] = opts[k].get("label") or opts[k].get("value", "")
    else:
        return
    ses["i"] += 1
    await tool_advance(ctx, ses, t, uid, q)


async def tool_text_in(ctx, uid, st, text):
    """Khách gõ giá trị cho ô đang hỏi."""
    ses, t = tool_session(ctx)
    if not ses or ses.get("busy"):
        return
    sc = tool_schema(t)
    fields = sc.get("fields") or []
    if ses["i"] >= len(fields):
        return
    f = fields[ses["i"]]
    if f.get("kind") in ("select", "radio", "checkbox") or not text:
        return  # ô chọn bằng nút: bỏ qua chữ gõ
    ses["chat"], ses["msg"] = st["chat"], st["msg"]
    if len(text) > TOOL_FIELD_MAX:
        return await tool_render(ctx, ses, t, None, f"⚠️ Quá dài ({len(text)}/{TOOL_FIELD_MAX} ký tự). Hãy rút gọn.")
    multi = tool_multi_fill(fields, ses["i"], text)  # "<phiên> <md5>" trong 1 tin -> điền hết các ô còn lại, chạy luôn
    if multi:
        ses["vals"].update(multi)
        ses["i"] = len(fields)
        return await tool_advance(ctx, ses, t, uid, None)
    if f.get("kind") == "number":
        num = text.replace(" ", "").replace(",", ".")
        if not re.fullmatch(r"-?\d+(\.\d+)?", num):
            return await tool_render(ctx, ses, t, None, "⚠️ Ô này cần nhập <b>số</b>.")
        text = num
    ses["vals"][f["key"]] = text
    ses["i"] += 1
    await tool_advance(ctx, ses, t, uid, None)


# ============================== FEEDBACK (ảnh + nội dung -> admin duyệt -> đăng lên box) ==============================


def mask_name(name):
    name = (name or "").strip() or "Khách"
    return name[0] + "***" if FEEDBACK_MASK_NAME else name


def fb_clip(text):
    text = (text or "").strip()
    return text if len(text) <= FB_MAX else text[: FB_MAX - 1] + "…"


async def fb_preview(ctx, user, chat, prompt_mid, photos, text, game=None, tool=None):
    """Gửi tin XÁC NHẬN (ảnh + nội dung + nút Xác nhận / Hủy), thay thế tin nhắc nhập.
    photos = [{"id": file_id, "doc": True/False}, ...]. 1 ảnh: ảnh + chú thích + nút như cũ.
    Nhiều ảnh: gửi album trước, rồi 1 tin chữ (nội dung + nút) ngay dưới album (album Telegram không gắn được nút).
    Ảnh gửi dạng FILE (doc=True) được tải về rồi gửi lại thành ẢNH thường, các bước sau chỉ dùng file_id ảnh."""
    text = fb_clip(text)
    photos = photos[:FB_PHOTOS_MAX]
    if not photos:
        await ctx.bot.send_message(chat, "⚠️ Chưa có ảnh nào, vui lòng gửi lại.", reply_markup=back_home_kb())
        return
    ctx.user_data.pop("await", None)
    with tx() as c:
        c.execute("UPDATE feedback SET status='canceled' WHERE user_id=? AND status='draft'", (user["id"],))
        fid = c.execute(
            "INSERT INTO feedback(user_id,text,at,photo_id,photos,status,game,tool) VALUES(?,?,?,?,?,?,?,?)",
            (user["id"], text, int(time.time()), photos[0]["id"], json.dumps([p["id"] for p in photos]), "draft", game, tool),
        ).lastrowid
    gname, _ = fb_game_info(game)
    cap = (
        f"📝 <b>XÁC NHẬN FEEDBACK</b>\n{LINE}\n"
        + (f"🎮 Game: <b>{esc(gname)}</b>\n" if gname else "")
        + (f"🧰 Tool Free: <b>{esc(tool)}</b>\n" if tool else "")
        + (f"🖼 Số ảnh: <b>{len(photos)}</b>\n" if len(photos) > 1 else "")
        + f"{esc(text)}\n{LINE}\n"
        f"ℹ️ Feedback sẽ được gửi cho admin duyệt. Nếu được duyệt sẽ <b>đăng công khai lên box</b>.\n"
        f"Bấm <b>Xác nhận gửi</b> để gửi, hoặc <b>Hủy</b> để bỏ."
    )
    kb = K([[B("✅ Xác nhận gửi", callback_data=f"fbok:{fid}"), B("❌ Hủy", callback_data=f"fbno:{fid}")]])
    await delete_by_id(ctx.bot, chat, prompt_mid)
    album_msgs = []
    try:
        media = []
        for ph in photos:
            if ph.get("doc"):
                f = await ctx.bot.get_file(ph["id"])
                media.append(bytes(await f.download_as_bytearray()))
            else:
                media.append(ph["id"])
        if len(media) == 1:
            msg = await ctx.bot.send_photo(chat, media[0], caption=cap, reply_markup=kb)
            ids, album = [msg.photo[-1].file_id], []
        else:
            album_msgs = list(await ctx.bot.send_media_group(chat, [InputMediaPhoto(m) for m in media]))
            ids = [m.photo[-1].file_id for m in album_msgs]
            album = [m.message_id for m in album_msgs]
            msg = await ctx.bot.send_message(chat, cap, reply_markup=kb)
        db.execute(
            "UPDATE feedback SET photo_id=?, photos=?, album=? WHERE id=?",
            (ids[0], json.dumps(ids), json.dumps(album), fid),
        )
    except TelegramError as e:
        log.warning("Không gửi được ảnh xác nhận feedback: %s", e)
        db.execute("UPDATE feedback SET status='canceled' WHERE id=?", (fid,))
        for m in album_msgs:
            await delete_by_id(ctx.bot, chat, m.message_id)
        await ctx.bot.send_message(chat, "⚠️ Không xử lý được ảnh, vui lòng thử gửi lại.", reply_markup=back_home_kb())
        return
    db.execute("UPDATE feedback SET msg_id=? WHERE id=?", (msg.message_id, fid))


def fb_photo_ids(fb):
    """Danh sách file_id ảnh của 1 feedback (feedback cũ chỉ có photo_id -> 1 ảnh)."""
    try:
        ids = json.loads(fb["photos"] or "[]")
    except (ValueError, TypeError):
        ids = []
    ids = [i for i in ids if isinstance(i, str) and i]
    return ids or ([fb["photo_id"]] if fb["photo_id"] else [])


async def delete_fb_album(bot, chat, fb):
    """Xóa album xem trước (nhiều ảnh) ở chat khách."""
    try:
        mids = json.loads(fb["album"] or "[]")
    except (ValueError, TypeError):
        mids = []
    for m in mids:
        await delete_by_id(bot, chat, m)


def fb_decided(fid):
    """True nếu feedback đã chốt (duyệt / từ chối / không còn) -> không cần tin yêu cầu duyệt nữa.
    'approving' (đang đăng box, lỗi thì quay lại chờ) chưa tính là đã chốt."""
    r = db.execute("SELECT status FROM feedback WHERE id=?", (fid,)).fetchone()
    return not r or r["status"] not in ("pending", "approving")


async def send_fb_media(bot, chat_id, fb, caption, kb=None):
    """Gửi ảnh feedback cho admin. 1 ảnh: ảnh + chú thích + nút. Nhiều ảnh: album rồi tin chữ (nội dung + nút).
    GHI NHỚ id mọi tin đã gửi để khi 1 admin duyệt / từ chối thì xóa ở TẤT CẢ admin."""
    fid = fb["id"]
    if fb_decided(fid):
        return

    def remember(m):
        db.execute("INSERT OR IGNORE INTO fb_msgs(fb_id,chat_id,msg_id) VALUES(?,?,?)", (fid, chat_id, m.message_id))

    ids = fb_photo_ids(fb)
    if len(ids) <= 1:
        remember(await bot.send_photo(chat_id, ids[0], caption=caption, reply_markup=kb))
    else:
        for m in await bot.send_media_group(chat_id, [InputMediaPhoto(i) for i in ids[:FB_PHOTOS_MAX]]):
            remember(m)
        remember(await bot.send_message(chat_id, caption, reply_markup=kb))
    if fb_decided(fid):  # admin khác đã xử lý trong lúc đang gửi -> dọn luôn tin vừa gửi
        await clear_fb_msgs(bot, fid)


FB_IMG_MIMES = {"image/jpeg", "image/jpg", "image/png", "image/webp"}
FB_IMG_EXTS = (".jpg", ".jpeg", ".png", ".webp")
FB_IMG_MAX = 10 * 1024 * 1024  # Telegram chỉ cho đăng ảnh (send_photo) tối đa 10MB


async def on_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Nhận ảnh feedback: ảnh thường HOẶC ảnh gửi dạng file (vd qr.jpg). Nhận nhiều ảnh (album hoặc từng ảnh),
    gom lại vào st["photos"]; sau FB_ALBUM_WAIT giây không có ảnh mới thì mới xử lý (xem fb_photos_ready)."""
    m = update.message
    st = ctx.user_data.get("await")
    doc = m.document
    caption = (m.caption or "").strip()
    await safe_delete(m)  # file_id vẫn dùng được sau khi xóa tin gốc
    if st and st["type"] in ("tool_file", "tool_name", "tool_upd"):  # admin chính đang gửi file cho Share Tool
        await tool_file_received(ctx, get_user(m.from_user), st, doc)
        return
    if not st or st["type"] not in ("fb_photo", "fb_text", "bc", "bc_text"):
        return
    user = get_user(m.from_user)
    if user["banned"] and not is_admin(user["id"]):
        return
    is_bc = st["type"] in ("bc", "bc_text")  # ảnh đính kèm thông báo toàn bot (admin có quyền broadcast)
    if is_bc and not has_perm(user["id"], "broadcast"):
        return
    chat, mid = st["chat"], st["msg"]
    if doc:
        is_img = (doc.mime_type or "").lower() in FB_IMG_MIMES or (doc.file_name or "").lower().endswith(FB_IMG_EXTS)
        if not is_img or (doc.file_size or 0) > FB_IMG_MAX:
            await edit_or_send(
                ctx.bot, chat, mid,
                f"{prompt_of(st)}\n\n⚠️ <b>File không hợp lệ.</b> Chỉ nhận ảnh JPG / PNG / WEBP dưới 10MB.",
                K([[B("⬅️ Quay lại", callback_data=PROMPT_BACK[st["type"]])]]),
            )
            return
        item = {"id": doc.file_id, "u": doc.file_unique_id, "doc": True}
    else:
        ph = m.photo[-1]
        item = {"id": ph.file_id, "u": ph.file_unique_id, "doc": False}
    photos = st.setdefault("photos", [])
    if not any(p["u"] == item["u"] for p in photos):  # bỏ ảnh trùng
        if len(photos) >= FB_PHOTOS_MAX:
            st["over"] = True
        else:
            photos.append(item)
    if caption and not st.get("caption"):
        st["caption"] = caption
    st["flush"] = st.get("flush", 0) + 1
    bg((bc_photos_ready if is_bc else fb_photos_ready)(ctx, user, st, st["flush"]))


async def bc_photos_ready(ctx, user, st, gen):
    """Như fb_photos_ready nhưng cho thông báo toàn bot: có chú thích thì sang xem trước, chưa có thì xin nội dung
    (hoặc admin bấm 'Gửi chỉ ảnh')."""
    await asyncio.sleep(FB_ALBUM_WAIT)
    if ctx.user_data.get("await") is not st or st.get("flush") != gen:
        return  # có ảnh mới hơn đang chờ gom, hoặc admin đã thoát / đổi bước
    chat, mid = st["chat"], st["msg"]
    photos = st.get("photos") or []
    if not photos:
        return
    try:
        if st.get("caption"):
            await bc_preview(ctx, chat, mid, photos, st["caption"])
        else:
            st["type"] = "bc_text"
            warn = f"\n\n⚠️ Tối đa {FB_PHOTOS_MAX} ảnh, các ảnh dư đã bị bỏ qua." if st.pop("over", False) else ""
            await edit_or_send(ctx.bot, chat, mid, prompt_of(st) + warn, bc_text_kb())
    except Exception:
        log.exception("Lỗi xử lý ảnh thông báo toàn bot")


async def fb_photos_ready(ctx, user, st, gen):
    """Chạy sau FB_ALBUM_WAIT giây kể từ ảnh cuối: đủ ảnh rồi -> có chú thích thì sang xác nhận, chưa có thì xin nội dung."""
    await asyncio.sleep(FB_ALBUM_WAIT)
    if ctx.user_data.get("await") is not st or st.get("flush") != gen:
        return  # có ảnh mới hơn đang chờ gom, hoặc khách đã thoát / đổi bước
    chat, mid = st["chat"], st["msg"]
    photos = st.get("photos") or []
    if not photos:
        return
    try:
        if st.get("caption"):
            await fb_preview(ctx, user, chat, mid, photos, st["caption"], st.get("game"), st.get("tool"))
        else:  # chưa có nội dung -> xin nội dung (vẫn cho gửi thêm ảnh)
            st["type"] = "fb_text"
            warn = f"\n\n⚠️ Tối đa {FB_PHOTOS_MAX} ảnh, các ảnh dư đã bị bỏ qua." if st.pop("over", False) else ""
            await edit_or_send(ctx.bot, chat, mid, prompt_of(st) + warn, K([[B("⬅️ Hủy", callback_data="home")]]))
    except Exception:
        log.exception("Lỗi xử lý ảnh feedback")


def submit_feedback(uid, fid):
    with tx() as c:
        n = c.execute(
            "UPDATE feedback SET status='pending', submitted=? WHERE id=? AND user_id=? AND status='draft'",
            (int(time.time()), fid, uid),
        ).rowcount
        return c.execute("SELECT * FROM feedback WHERE id=?", (fid,)).fetchone() if n else None


def claim_feedback(fid):
    """Admin bấm Duyệt/Từ chối: chiếm đơn (pending -> approving) để 2 admin không xử lý trùng."""
    with tx() as c:
        n = c.execute("UPDATE feedback SET status='approving' WHERE id=? AND status='pending'", (fid,)).rowcount
        return c.execute("SELECT * FROM feedback WHERE id=?", (fid,)).fetchone() if n else None


def fb_card(fb):
    u = reload_user(fb["user_id"])
    uname = f" (@{esc(u['username'])})" if u and u["username"] else ""
    gname, _ = fb_game_info(fb["game"])
    game_txt = f"🎮 Game: <b>{esc(gname)}</b>\n" if gname else ""
    if fb["tool"]:
        game_txt = f"🧰 Tool Free: <b>{esc(fb['tool'])}</b>\n"
    return (
        f"💬 <b>FEEDBACK #{fb['id']}</b>\n{LINE}\n"
        f"👤 <b>{esc(u['name'] if u else '?')}</b>{uname}\n🆔 <code>{fb['user_id']}</code>\n{game_txt}\n"
        f"{esc(fb['text'])}\n{LINE}\n🕐 {fmt_time(fb['submitted'] or fb['at'])}"
    )


def fb_kb(fid):
    return K([[B("✅ Duyệt & đăng box", callback_data=f"fa:ok:{fid}"), B("❌ Từ chối", callback_data=f"fa:no:{fid}")]])


async def notify_admins_photo(bot, fb, caption, kb=None, perm="feedback"):
    """Gửi feedback (1 hoặc nhiều ảnh) cho mọi admin có quyền duyệt feedback."""
    sent = 0
    for aid in admins_with(perm):
        try:
            await send_fb_media(bot, aid, fb, caption, kb)
            sent += 1
        except TelegramError as e:
            log.warning("Không gửi được cho admin %s: %s", aid, e)
    return sent


async def bot_username(bot):
    """@username của bot (để ghi 'Mua key tại @bot' dưới bài feedback)."""
    name = getattr(bot, "username", None)
    if not name:
        try:
            name = (await bot.get_me()).username
        except TelegramError:
            name = None
    return name


def clip_to(text, room):
    """Cắt text sao cho sau khi thoát HTML vẫn <= room ký tự."""
    if len(esc(text)) <= room:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(esc(text[:mid])) + 1 <= room:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "…"


def fb_footer(bot_user, fb):
    """Phần thêm dưới bài feedback đã duyệt: 'Mua key tại @bot' + link game khách đã chọn (link chỉnh ở panel sunviw)."""
    lines = []
    if fb["tool"]:  # feedback Tool Free: ghi tên tool + nơi dùng
        lines.append(f"🧰 Tool Free: <b>{esc(fb['tool'])}</b>")
        if bot_user:
            lines.append(f"🤖 Dùng tool free tại @{esc(bot_user)}")
    elif bot_user:
        lines.append(f"🛒 Mua key tại @{esc(bot_user)}")
    gname, link = fb_game_info(fb["game"])
    if link:
        label = f"Link game {esc(gname)}" if gname else "Link game"
        lines.append(f"🎮 {label}:\n{esc(link)}")
    return ("\n" + LINE + "\n" + "\n".join(lines)) if lines else ""


async def post_feedback_to_box(bot, fb):
    """Đăng feedback đã duyệt lên box. Định dạng GIỮ NGUYÊN như cũ, thêm phía dưới: 'Mua key tại @bot' + link game.
    Trả về None nếu OK, hoặc chuỗi lỗi."""
    if FEEDBACK_CHAT is None:
        return "Chưa cấu hình FEEDBACK_CHAT_ID (config.env hoặc panel sunviw → Bot Tele) nên chưa đăng được lên box."
    u = reload_user(fb["user_id"])
    title = "FEEDBACK TOOL FREE" if fb["tool"] else "FEEDBACK KHÁCH HÀNG"
    head = f"⭐ <b>{title}</b>\n{LINE}\n👤 <b>{esc(mask_name(u['name'] if u else ''))}</b>\n\n"
    footer = fb_footer(await bot_username(bot), fb)
    room = max(80, 1024 - len(head) - len(footer) - 4)  # chú thích ảnh Telegram tối đa 1024 ký tự
    cap = head + esc(clip_to(fb["text"] or "", room)) + footer
    extra = {"message_thread_id": FEEDBACK_THREAD_ID} if FEEDBACK_THREAD_ID else {}
    targets = [FEEDBACK_CHAT]
    if isinstance(FEEDBACK_CHAT, int) and FEEDBACK_CHAT < 0 and not str(FEEDBACK_CHAT).startswith("-100"):
        # Telegram Web (link #-4294961954) chỉ hiện ID rút gọn; supergroup/kênh thật là -100 + số đó
        targets.append(int(f"-100{-FEEDBACK_CHAT}"))
    err = None
    ids = fb_photo_ids(fb)[:FB_PHOTOS_MAX]
    for target in targets:  # targets có thể được thêm ID mới trong vòng lặp (nhóm vừa nâng cấp)
        try:
            if len(ids) <= 1:
                await bot.send_photo(target, ids[0], caption=cap, **extra)
            else:  # nhiều ảnh: gửi album, nội dung nằm ở chú thích của ảnh đầu
                media = [InputMediaPhoto(ids[0], caption=cap, parse_mode=ParseMode.HTML)] + [InputMediaPhoto(i) for i in ids[1:]]
                await bot.send_media_group(target, media, **extra)
            if target != FEEDBACK_CHAT:
                log.warning("Đăng box được bằng ID %s -> hãy sửa FEEDBACK_CHAT_ID trong config.env thành giá trị này.", target)
            return None
        except ChatMigrated as e:
            err = e
            if e.new_chat_id not in targets:
                targets.append(e.new_chat_id)
        except TelegramError as e:
            err = e
    log.warning("Đăng feedback lên box lỗi: %s", err)
    return f"Không đăng được lên box ({err}). Kiểm tra bot đã vào box & có quyền gửi tin, và FEEDBACK_CHAT_ID đúng (dùng /chatid trong box)."


async def notify_user_feedback(bot, fb):
    if fb["status"] == "approved":
        text = (
            f"✅ <b>FEEDBACK ĐÃ ĐƯỢC DUYỆT</b>\n{LINE}\n"
            f"Feedback của bạn đã được đăng lên box. Cảm ơn bạn! 💖"
        )
    else:
        text = (
            f"❌ <b>FEEDBACK CHƯA ĐƯỢC DUYỆT</b>\n{LINE}\n"
            f"Rất tiếc feedback của bạn chưa phù hợp để đăng. Cảm ơn bạn đã gửi!"
        )
    await edit_or_send(bot, fb["user_id"], fb["msg_id"], text, back_home_kb())


# ============================== ĐỒNG BỘ VỚI SUNVIW + BROADCAST ==============================
# Bot giữ BẢN SAO danh mục (game, gói, giá, link, online) + cấu hình + danh sách admin, cập nhật mỗi vài giây từ sunviw.
# Mất liên lạc quá SYNC_FRESH giây -> bot tự coi như bảo trì (không bán key); khi sunviw trả lời lại là mở bán lại.
SYNC_EVERY = 6
_sync_lock = None
_sync_state = {"fails": 0, "was_ok": None}
_bc_seen = set()
_bc_lock = None
_loops = []


def apply_catalog(r):
    """Ghi danh mục sunviw vào DB bot. Game có BẤT KỲ bàn nào OFF -> online=0 -> biến mất khỏi 'Mua Key' (sunviw đã tính sẵn)."""
    codes = []
    with tx() as c:
        for i, g in enumerate(r.get("games") or []):
            code = str(g.get("code") or "").lower()
            if not re.fullmatch(r"[a-z0-9_]{1,20}", code):
                continue
            codes.append(code)
            link = str(g.get("link") or "").strip()
            c.execute(
                "INSERT INTO games(code,name,online,sort,api,sell,link,offt) VALUES(?,?,?,?,1,?,?,?) "
                "ON CONFLICT(code) DO UPDATE SET name=excluded.name, online=excluded.online, sort=excluded.sort, api=1, "
                "sell=excluded.sell, link=excluded.link, offt=excluded.offt",
                (code, str(g.get("name") or code)[:30], 1 if g.get("online") else 0, i + 1, 1 if g.get("sell", True) else 0,
                 link if re.fullmatch(r"https?://\S{4,300}", link) else "", ", ".join(str(x) for x in (g.get("off_tables") or []))[:200]),
            )
            keep = set()
            for p in g.get("packages") or []:
                try:
                    days, price = int(p["days"]), int(p["price"])
                except (KeyError, TypeError, ValueError):
                    continue
                if days < 1 or price <= 0:
                    continue
                c.execute(
                    "INSERT INTO packages(game,code,price) VALUES(?,?,?) ON CONFLICT(game,code) DO UPDATE SET price=excluded.price",
                    (code, f"{days}d", price),
                )
                keep.add(f"{days}d")
            for row in c.execute("SELECT id, code FROM packages WHERE game=?", (code,)).fetchall():
                if row["code"] not in keep:
                    c.execute("DELETE FROM packages WHERE id=?", (row["id"],))
        # game cũ (kho nội bộ) hoặc game sunviw không còn bán -> ẩn hẳn
        if codes:
            c.execute(f"UPDATE games SET api=0, online=0 WHERE api=1 AND code NOT IN ({','.join('?' * len(codes))})", codes)
        else:
            c.execute("UPDATE games SET api=0, online=0 WHERE api=1")
        c.execute("UPDATE games SET online=0 WHERE api=0")
    tools = r.get("tools")
    if isinstance(tools, list):  # file API mới: danh sách game thật + trạng thái OFF (bản cũ không có khóa này -> giữ cách cũ)
        with tx() as c:
            tcodes = []
            for i, t in enumerate(tools):
                code = str(t.get("code") or "").lower()
                if not re.fullmatch(r"[a-z0-9_]{1,20}", code) or code in tcodes:
                    continue
                tcodes.append(code)
                link = str(t.get("link") or "").strip()
                c.execute(
                    "INSERT INTO tool_games(code,name,link,is_off,offt,sort,shared) VALUES(?,?,?,?,?,?,?) "
                    "ON CONFLICT(code) DO UPDATE SET name=excluded.name, link=excluded.link, is_off=excluded.is_off, "
                    "offt=excluded.offt, sort=excluded.sort, shared=excluded.shared",
                    (code, str(t.get("name") or code)[:30], link if re.fullmatch(r"https?://\S{4,300}", link) else "",
                     1 if t.get("off") else 0, ", ".join(str(x) for x in (t.get("off_tables") or []))[:200], i + 1,
                     0 if t.get("shared") is False else 1),
                )
            if tcodes:
                c.execute(f"DELETE FROM tool_games WHERE code NOT IN ({','.join('?' * len(tcodes))})", tcodes)
            else:
                c.execute("DELETE FROM tool_games")


def apply_admins(a):
    subs = {}
    for s in (a or {}).get("subs") or []:
        try:
            tg = int(s["tg"])
        except (KeyError, TypeError, ValueError):
            continue
        subs[tg] = {"name": str(s.get("name") or "")[:40], "perms": {str(p) for p in (s.get("perms") or [])}}
    SUBS.clear()
    SUBS.update(subs)


def seed_payload():
    return {k: v for k, v in ENV_CFG.items() if v is not None and v != "" and v != []}


async def sync_once(app):
    """Đồng bộ 1 lần với sunviw -> True nếu thành công."""
    global _sync_lock
    if not api.ready:
        SYNC["err"] = api.why
        return False
    if _sync_lock is None:
        _sync_lock = asyncio.Lock()
    async with _sync_lock:
        try:
            if not SYNC["seeded"]:  # lần đầu: gửi cấu hình config.env lên panel (chỉ điền ô CHƯA có, không ghi đè)
                sr = await api.call("seed", {"cfg": seed_payload()})
                SYNC["seeded"] = bool(sr.get("ok"))
            r = await api.call("catalog")
            if not r.get("ok"):
                raise ApiDown(f"catalog lỗi: {r.get('code')}")
        except ApiDown as e:
            SYNC["err"] = str(e)
            _sync_state["fails"] += 2 if "404" in str(e) else 1
            if _sync_state["was_ok"] is not False:
                log.warning("⚠️ Mất liên lạc sunviw (%s) — bot tạm ẩn Mua Key. Kiểm tra SUNVIW_URL / SUNVIW_BOT_SECRET / SUNVIW_BOT_IPS (404 = sai secret, sai IP hoặc lệch giờ).", e)
            _sync_state["was_ok"] = False
            return False
        apply_catalog(r)
        apply_cfg(r.get("cfg"))
        apply_admins(r.get("admins"))
        SYNC["ok_at"], SYNC["err"] = time.time(), ""
        _sync_state["fails"] = 0
        if _sync_state["was_ok"] is False:
            log.info("✅ Đã kết nối lại sunviw — mở bán trở lại.")
        _sync_state["was_ok"] = True
        for it in r.get("bc") or []:
            if it.get("id") and it["id"] not in _bc_seen:
                _bc_seen.add(it["id"])
                bg(panel_broadcast(app, it))
        for it in r.get("bcdel") or []:  # admin bấm "Xóa tin" ở panel
            if it.get("id") and it["id"] not in _bcdel_busy:
                bg(panel_delete(app, it))
        return True


async def sync_loop(app):
    while True:
        try:
            ok = await sync_once(app)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Lỗi đồng bộ sunviw")
            ok = False
        # sai secret/IP thì giãn nhịp ra (sunviw sẽ tạm khoá IP nếu bị gọi sai dồn dập)
        await asyncio.sleep(SYNC_EVERY if ok else min(SYNC_EVERY * 2 ** min(_sync_state["fails"], 5), 120))


# ---------- Broadcast: gửi thông báo cho TẤT CẢ khách ----------
def bc_targets():
    return [r["id"] for r in db.execute("SELECT id FROM users WHERE blocked=0 ORDER BY id")]


def bc_message(text):
    head = "📢 <b>THÔNG BÁO</b>"
    return f"{head}\n{LINE}\n{esc(text)}" if text else head  # thông báo chỉ có ảnh: chỉ còn tiêu đề


BC_CAP = 1024  # Telegram giới hạn chú thích ảnh 1024 ký tự; dài hơn thì gửi ảnh trước, chữ thành tin riêng ngay sau


def bc_text_kb():
    """Nút ở bước 'đã nhận ảnh, chờ nội dung' của thông báo toàn bot."""
    return K([[B("📤 Gửi chỉ ảnh (không kèm chữ)", callback_data="bc:np")], [B("❌ Hủy", callback_data="adm")]])


async def bc_send(bot, chat_id, text, photos=None, kb=None, acc=None, extra=None):
    """Gửi 1 thông báo tới 1 chat -> danh sách Message đã gửi. photos = list file_id (str) hoặc bytes (tối đa FB_PHOTOS_MAX).
    · Không ảnh : 1 tin chữ + nút.
    · 1 ảnh     : ảnh kèm chú thích (chữ) + nút.
    · Nhiều ảnh : album, chữ nằm ở chú thích ảnh đầu (album Telegram không gắn được nút).
    · Chữ dài hơn BC_CAP: ảnh gửi trước, chữ + nút thành tin riêng ngay sau.
    acc (list, tùy chọn): mỗi tin gửi xong được thêm vào đây NGAY -> lỗi giữa chừng vẫn biết đã gửi những tin nào (để xóa lại được).
    extra (dict, tùy chọn): tham số gửi thêm, vd {"message_thread_id": ...} khi gửi vào 1 chủ đề của box."""
    msg = bc_message(text)
    photos = list(photos or [])[:FB_PHOTOS_MAX]
    sent = acc if acc is not None else []
    ex = extra or {}
    if not photos:
        sent.append(await bot.send_message(chat_id, msg, reply_markup=kb, **ex))
        return sent
    caption = msg if len(msg) <= BC_CAP else None
    if len(photos) == 1:
        sent.append(await bot.send_photo(chat_id, photos[0], caption=caption, reply_markup=kb if caption else None, **ex))
    else:
        media = [
            InputMediaPhoto(p, caption=caption, parse_mode=ParseMode.HTML) if (i == 0 and caption) else InputMediaPhoto(p)
            for i, p in enumerate(photos)
        ]
        sent += list(await bot.send_media_group(chat_id, media, **ex))
    if caption is None:
        sent.append(await bot.send_message(chat_id, msg, reply_markup=kb, **ex))
    return sent


async def post_box_notice(bot, text, photos=None):
    """Đăng thông báo toàn bot lên box (đúng nội dung khách nhận, kèm ảnh nếu có) -> [(chat_id, message_id)] các tin đã đăng; rỗng nếu không đăng được."""
    msgs = await box_send(bot, lambda t, ex: bc_send(bot, t, text, photos, None, None, ex))
    return [(m.chat_id, m.message_id) for m in (msgs or [])]


def _retry_secs(e):
    ra = getattr(e, "retry_after", 1)
    return float(ra.total_seconds() if hasattr(ra, "total_seconds") else ra)


async def do_broadcast(bot, text, progress=None, photos=None, bc_id=None):
    """Gửi lần lượt (≈20 tin/giây, tôn trọng giới hạn Telegram; mỗi ảnh tính là 1 tin nên thông báo nhiều ảnh gửi chậm lại tương ứng).
    Khách đã chặn bot bị đánh dấu & bỏ qua lần sau. photos = list file_id ảnh đính kèm (tùy chọn). -> (đã gửi, lỗi, tổng).
    bc_id: id dòng trong bảng broadcasts -> mã tin của MỌI tin đã gửi được lưu (bảng bc_msgs) để sau này xóa lại; xong tự chốt trạng thái."""
    global _bc_lock
    if _bc_lock is None:
        _bc_lock = asyncio.Lock()
    async with _bc_lock:
        ids = bc_targets()
        kb = K([[B("🏠 Vào Bot", callback_data="home")]])
        photos = list(photos or [])
        sent = failed = 0
        warned = False
        buf = []  # (chat_id, message_id) chờ ghi DB (ghi theo lô cho nhẹ)
        try:
            for i, uid in enumerate(ids):
                cost = 1  # số tin Telegram đã gửi cho khách này (để giãn nhịp)
                acc = []  # các tin đã gửi cho khách này (kể cả lần thử lại / gửi dở)
                for attempt in (1, 2, 3):
                    try:
                        out = await bc_send(bot, uid, text, photos, kb, acc)
                        cost = max(1, len(out))
                        sent += 1
                    except RetryAfter as e:
                        if attempt < 3:
                            await asyncio.sleep(_retry_secs(e) + 1)
                            continue
                        failed += 1
                    except Forbidden:
                        failed += 1
                        db.execute("UPDATE users SET blocked=1 WHERE id=?", (uid,))
                    except TelegramError as e:
                        failed += 1
                        if not warned:  # ghi log lần đầu để biết vì sao lỗi (vd ảnh hỏng) mà không spam log
                            warned = True
                            log.warning("Broadcast: gửi cho khách %s lỗi: %s", uid, e)
                    break
                buf += [(uid, m.message_id) for m in acc]
                await asyncio.sleep(0.05 * cost)
                if bc_id and len(buf) >= 100:
                    bc_store(bc_id, buf)
                    buf = []
                if progress and (i + 1) % 40 == 0:
                    await progress(i + 1, len(ids))
        finally:  # kể cả bị ngắt giữa chừng: vẫn lưu mã tin đã gửi + chốt trạng thái (để còn xóa được phần đã gửi)
            if bc_id:
                bc_store(bc_id, buf)
                bc_finish(bc_id, sent, failed)
        return sent, failed, len(ids)


async def report_broadcast(op, body):
    for _ in range(5):  # báo kết quả về sunviw (panel xem được lịch sử); lỗi mạng thì thử lại
        try:
            return await api.call(op, body)
        except ApiDown:
            await asyncio.sleep(5)
    return None


async def panel_broadcast(app, it):
    """Thông báo admin soạn ở PANEL sunviw: bot nhận (claim 1 lần) -> gửi -> báo kết quả."""
    try:
        r = await api.call("bc_claim", {"id": it["id"]})
    except ApiDown:
        _bc_seen.discard(it["id"])  # lần đồng bộ sau thử lại
        return
    if not r.get("ok"):
        return  # đã có người nhận / bị hủy
    text = str(r.get("text") or "")
    bid = bc_new(text, it.get("by") or "panel", it["id"])
    sent, failed, total = await do_broadcast(app.bot, text, bc_id=bid)
    await bc_report_msgs(it["id"], bc_pairs(bid))  # báo mã tin TRƯỚC bc_done -> panel hiện nút "Xóa tin"
    await report_broadcast("bc_done", {"id": it["id"], "sent": sent, "failed": failed})
    for aid in ADMIN_IDS[:1]:
        try:
            await app.bot.send_message(aid, f"📢 Thông báo từ panel đã gửi xong: <b>{sent}/{total}</b> khách (lỗi {failed}).")
        except TelegramError:
            pass


async def run_bot_broadcast(bot, chat, mid, text, by_name, photos=None, to_box=False):
    """Thông báo admin soạn NGAY TRONG BOT (nút 📢 hoặc /broadcast), có thể kèm ảnh.
    to_box=True: vừa gửi cho TẤT CẢ khách vừa đăng cùng nội dung lên box."""
    photos = list(photos or [])

    async def progress(done, total):
        await edit_or_send(bot, chat, mid, f"📤 <b>Đang gửi...</b> {done}/{total}", None)

    bid = bc_new(text, by_name)
    box_note = ""
    if to_box:  # đăng lên box ngay (trước khi gửi dài cho khách) để box và khách nhận cùng lúc
        box_pairs = await post_box_notice(bot, text, photos)
        if box_pairs:
            bc_store(bid, box_pairs)  # nhớ mã tin trên box -> "Xóa thông báo" cũng gỡ luôn tin ở box
            box_note = "\n📢 Box: <b>đã đăng</b>"
        else:
            box_note = "\n⚠️ Box: <b>chưa đăng được</b> (chưa cấu hình FEEDBACK_CHAT_ID / NOTIFY_CHAT_ID, hoặc bot chưa có quyền gửi tin)"
    sent, failed, total = await do_broadcast(bot, text, progress, photos, bc_id=bid)
    rows = []
    if has_perm(chat, "bcdel"):  # admin có quyền xóa: hiện luôn nút thu hồi thông báo vừa gửi
        rows.append([B("🗑 Xóa thông báo này", callback_data=f"adm:bcv:{bid}")])
    rows.append([B("🛠 Bảng admin", callback_data="adm")])
    await edit_or_send(
        bot, chat, mid,
        f"✅ <b>ĐÃ GỬI THÔNG BÁO</b>\n{LINE}\n👥 Tổng khách: <b>{total}</b>\n"
        + (f"🖼 Kèm ảnh: <b>{len(photos)}</b>\n" if photos else "")
        + f"📨 Gửi được: <b>{sent}</b>\n⚠️ Lỗi / đã chặn bot: <b>{failed}</b>"
        + box_note,
        K(rows),
    )
    log_text = text or "(chỉ có ảnh)"
    if photos:  # lịch sử ở panel sunviw chỉ lưu chữ -> ghi chú số ảnh (vẫn trong giới hạn BC_MAX của sunviw)
        suffix = f" [+{len(photos)} ảnh]"
        log_text = log_text[: BC_MAX - len(suffix)] + suffix
    pairs = bc_pairs(bid)
    r = await report_broadcast(
        "bc_log", {"text": log_text, "sent": sent, "failed": failed, "by": by_name, "msgs": [[c, m] for c, m in pairs[:BC_MSG_CHUNK]]}
    )
    pid = (r or {}).get("id") if isinstance(r, dict) else None
    if pid:  # sunviw trả id -> nhớ để panel / bot đồng bộ trạng thái xóa; các lô mã tin còn lại báo tiếp
        db.execute("UPDATE broadcasts SET panel_id=? WHERE id=?", (str(pid), bid))
        await bc_report_msgs(str(pid), pairs, skip=BC_MSG_CHUNK)


def bc_confirm(d):
    """Tin điều khiển ở bước xem trước. d = bản nháp {"text", "photos", ...}. Có ảnh thì tin xem trước (ảnh + chữ) nằm ngay phía trên."""
    n = len(bc_targets())
    rows = [[B(f"✅ Gửi cho {n} khách", callback_data="bc:ok")]]
    if NOTIFY_CHAT is not None:  # đã cấu hình box -> cho chọn vừa gửi toàn bot vừa đăng lên box
        rows.append([B(f"✅📢 Gửi {n} khách + đăng lên box", callback_data="bc:okb")])
    rows.append([B("✏️ Soạn lại", callback_data="bc:go"), B("❌ Hủy", callback_data="adm")])
    kb = K(rows)
    if d.get("photos"):
        what = f"<b>{len(d['photos'])}</b> ảnh" + (" + chữ" if d.get("text") else " (không kèm chữ)")
        body = f"⬆️ Phía trên là tin khách sẽ nhận: {what}."
    else:
        body = bc_message(d["text"])
    box = "\n<i>Chọn <b>✅📢</b> để đăng thêm cùng nội dung này lên box.</i>" if NOTIFY_CHAT is not None else ""
    return f"📢 <b>XEM TRƯỚC THÔNG BÁO</b>\n{LINE}\n{body}\n{LINE}\nSẽ gửi tới <b>{n}</b> khách. Xác nhận?{box}", kb


async def bc_del_msgs(bot, d):
    """Xóa các tin xem trước (ảnh) của bản nháp ở chat admin."""
    if d and d.get("msgs"):
        await asyncio.gather(*(delete_by_id(bot, d["chat"], m) for m in d["msgs"]))


async def bc_drop(ctx):
    """Bỏ bản nháp thông báo + dọn tin xem trước (nếu có)."""
    await bc_del_msgs(ctx.bot, ctx.user_data.pop("bc_draft", None))


async def bc_preview(ctx, chat, prompt_mid, photos, text):
    """Bước xem trước thông báo. Chỉ chữ: sửa tin nhắc nhập thành màn xác nhận. Có ảnh: gửi cho admin ĐÚNG tin khách sẽ nhận
    (ảnh + chữ), kèm 1 tin điều khiển Gửi / Soạn lại / Hủy ngay dưới. photos = [{"id": file_id, "doc": True/False}, ...];
    ảnh gửi dạng file được tải về rồi gửi lại thành ảnh thường, từ đây chỉ lưu file_id ảnh để dùng khi phát cho khách."""
    ctx.user_data.pop("await", None)
    await bc_drop(ctx)
    text = (text or "").strip()
    photos = (photos or [])[:FB_PHOTOS_MAX]
    if not photos:  # chỉ chữ (như trước đây)
        d = {"text": text, "photos": [], "msgs": [], "chat": chat}
        ctx.user_data["bc_draft"] = d
        t, kb = bc_confirm(d)
        await edit_or_send(ctx.bot, chat, prompt_mid, t, kb)
        return
    await delete_by_id(ctx.bot, chat, prompt_mid)
    sent = []
    try:
        media = []
        for ph in photos:
            if ph.get("doc"):
                f = await ctx.bot.get_file(ph["id"])
                media.append(bytes(await f.download_as_bytearray()))
            else:
                media.append(ph["id"])
        sent = await bc_send(ctx.bot, chat, text, media, None)
        ids = [m.photo[-1].file_id for m in sent if getattr(m, "photo", None)]
        if len(ids) != len(media):
            raise TelegramError("số ảnh gửi xem trước không khớp")
    except TelegramError as e:
        log.warning("Không dựng được bản xem trước thông báo (ảnh): %s", e)
        for m in sent:
            await delete_by_id(ctx.bot, chat, m.message_id)
        await ctx.bot.send_message(
            chat, "⚠️ Không xử lý được ảnh, vui lòng thử gửi lại.", reply_markup=K([[B("⬅️ Bảng admin", callback_data="adm")]])
        )
        return
    d = {"text": text, "photos": ids, "msgs": [m.message_id for m in sent], "chat": chat}
    ctx.user_data["bc_draft"] = d
    t, kb = bc_confirm(d)
    await ctx.bot.send_message(chat, t, reply_markup=kb)


# ============================== NHẮC KEY SẮP HẾT HẠN ==============================
# Job nền: hỏi sunviw hạn key của từng khách (cùng nguồn với nút "Game Đã Mua Key"). Key còn dưới ngưỡng (mặc định 24 giờ,
# gói ngắn thì ngưỡng nhỏ hơn) -> nhắn khách ĐÚNG 1 LẦN / key kèm nút "Mua lại". Khách đã có key khác cùng game còn dài thì không nhắc.
# Chỉ chạy khi bot đang liên lạc được với sunviw (để hạn chính xác). Tắt: EXPIRY_REMIND_HOURS=0 trong config.env.
_exp_state = {}  # khách -> {"mid": id đơn key mới nhất đã xem, "next": lúc cần kiểm tra lại}


def exp_threshold(it):
    """Còn dưới số giây này thì nhắc: tối đa EXPIRY_REMIND; gói ngắn thì nhỏ hơn (key 1 ngày không bị nhắc ngay sau khi mua)."""
    secs = it.get("secs") or (it["days"] or 0) * 86400
    if secs < 86400:  # gói theo GIỜ (key tặng): nhắc khi còn ~25% thời lượng (tối thiểu 10 phút)
        return max(600, int(secs * 0.25))
    return min(EXPIRY_REMIND, max(3600, int(secs * 0.34)))


def exp_pick(items):
    """-> [(key, có_nhắc_không)] cho key đang chạy và còn dưới ngưỡng. Đã có key khác CÙNG GAME còn dài (khách gia hạn rồi) -> chỉ ghi nhận, không nhắc."""
    out = []
    for it in items:
        if it["act"] is not True or it["left"] <= 0:
            continue
        thr = exp_threshold(it)
        if it["left"] > thr:
            continue
        covered = any(o is not it and o["game"] == it["game"] and o["left"] > thr for o in items)
        out.append((it, not covered))
    return out


def exp_next_check(items):
    """Bao lâu nữa (giây) cần hỏi lại khách này: tới lúc key gần nhất chạm ngưỡng, tối đa 3 giờ; chưa rõ hạn thì 10 phút."""
    nxt = 3 * 3600
    for it in items:
        if it["act"] is None:
            return 600
        if it["act"] is True and it["left"] > exp_threshold(it):
            nxt = min(nxt, it["left"] - exp_threshold(it))
    return max(300, nxt)


def exp_candidates(now):
    """Khách (không bị chặn / khóa) có đơn key hoàn tất trong 400 ngày gần đây + id đơn key mới nhất của họ."""
    return db.execute(
        "SELECT p.user_id, MAX(p.id) mid FROM purchases p JOIN users u ON u.id=p.user_id AND u.blocked=0 AND u.banned=0 "
        "WHERE p.status='done' AND p.key_text IS NOT NULL AND p.key_text<>'' AND COALESCE(p.done,p.created,0)>? "
        "GROUP BY p.user_id",
        (now - 400 * 86400,),
    ).fetchall()


async def send_expiry_reminder(bot, uid, items):
    """Nhắn khách các key sắp hết hạn kèm nút mua lại. -> True nếu xong (kể cả khách chặn bot), False nếu lỗi tạm thời (thử lại sau)."""
    items = sorted(items, key=lambda x: x["left"])
    names = {g["code"]: g["name"] for g in games_all()}
    online = {g["code"] for g in games_online()}
    blocks = [
        f"🎮 <b>{esc(names.get(it['game'], it['game']))}</b> · ⏱ {pkg_label(it['pkg'])}\n"
        f"🔑 <code>{esc(it['key'])}</code>\n"
        f"📅 Hết hạn: <b>{fmt_dt(it['exp'])}</b> · ⏳ còn <b>{fmt_left(it['left'])}</b>"
        for it in items[:5]
    ]
    more = f"\n<i>… và {len(items) - 5} key khác</i>" if len(items) > 5 else ""
    text = (
        f"⏰ <b>KEY SẮP HẾT HẠN</b>\n{LINE}\n" + f"\n{LINE}\n".join(blocks) + more
        + f"\n{LINE}\nMua key mới trước khi hết hạn để không bị gián đoạn 👇"
    )
    rows, seen = [], set()
    for it in items:
        key = (it["game"], it["pkg"])
        pk = db.execute("SELECT id, price FROM packages WHERE game=? AND code=?", key).fetchone()
        if it["game"] in online and pk and key not in seen and len(seen) < 3:
            seen.add(key)
            price, _ = key_price(it["game"], it["pkg"], pk["price"])
            rows.append([B(f"🔄 Mua lại {names.get(it['game'], it['game'])} · {pkg_label(it['pkg'])} · {money(price)}", callback_data=f"p:{pk['id']}")])
    rows.append([B("🛒 Mua Key", callback_data="buy"), B("🏠 Trang chủ", callback_data="home")])
    for attempt in (1, 2):
        try:
            await bot.send_message(uid, text, reply_markup=K(rows))
            return True
        except RetryAfter as e:
            if attempt == 1:
                await asyncio.sleep(_retry_secs(e) + 1)
                continue
            return False
        except Forbidden:
            db.execute("UPDATE users SET blocked=1 WHERE id=?", (uid,))
            return True
        except TelegramError as e:
            log.warning("Nhắc hết hạn khách %s lỗi: %s", uid, e)
            return False
    return False


async def expiry_tick(app):
    if not EXPIRY_REMIND or not api_fresh():
        return
    now = time.time()
    due = []
    for r in exp_candidates(now):
        st = _exp_state.get(r["user_id"])
        if not st or st["mid"] != r["mid"] or st["next"] <= now:  # có đơn key mới, hoặc tới lúc kiểm tra lại
            due.append(r)
    for r in due[:EXPIRY_BATCH]:
        uid = r["user_id"]
        items = await refresh_keys(uid, force=True, timeout=8)
        now = time.time()
        _exp_state[uid] = {"mid": r["mid"], "next": now + exp_next_check(items)}
        fresh = []
        for it, notify in exp_pick(items):
            added = db.execute(
                "INSERT OR IGNORE INTO key_reminders(key_text,user_id,exp,at) VALUES(?,?,?,?)", (it["key"], uid, it["exp"], int(now))
            ).rowcount
            if added and notify:
                fresh.append(it)
        if fresh and not await send_expiry_reminder(app.bot, uid, fresh):
            for it in fresh:  # gửi lỗi tạm thời -> bỏ ghi nhận để lượt sau nhắc lại
                db.execute("DELETE FROM key_reminders WHERE key_text=?", (it["key"],))
            _exp_state[uid]["next"] = now + 600
        await asyncio.sleep(0.3)


async def expiry_loop(app):
    await asyncio.sleep(60)  # chờ bot đồng bộ xong với sunviw
    while True:
        try:
            await expiry_tick(app)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Lỗi job nhắc key sắp hết hạn")
        await asyncio.sleep(EXPIRY_TICK)


async def post_init(app):
    db.execute("UPDATE broadcasts SET status='done' WHERE status IN ('sending','deleting')")  # bot tắt giữa chừng: phần đã gửi vẫn xóa được, xóa dở thì làm lại được
    if not api.ready:
        log.error("❌ %s — bot vẫn chạy nhưng KHÔNG bán được key.", api.why)
    else:
        await sync_once(app)
    _loops.append(asyncio.ensure_future(sync_loop(app)))
    _loops.append(asyncio.ensure_future(purchase_recovery_loop(app)))
    _loops.append(asyncio.ensure_future(gift_box_loop(app)))  # tin gifcode trên box tự cập nhật khi có người nhập
    _loops.append(asyncio.ensure_future(tool_warmup()))  # chuẩn bị sẵn môi trường chạy tool HTML (cài jsdom lần đầu)
    if EXPIRY_REMIND:
        _loops.append(asyncio.ensure_future(expiry_loop(app)))
        log.info("⏰ Nhắc khách key sắp hết hạn: BẬT (trước %sh)", EXPIRY_REMIND // 3600)
    else:
        log.info("⏰ Nhắc khách key sắp hết hạn: TẮT (EXPIRY_REMIND_HOURS=0)")
    if bank_ready():
        _loops.append(asyncio.ensure_future(bank_loop(app)))
        log.info("💳 Nạp tiền TỰ ĐỘNG qua API ngân hàng: BẬT (dò mỗi %ss)", BANK_POLL_SEC)
    else:
        log.warning("💳 Chưa có BANK_API_URL / BANK_API_TOKEN -> nạp tiền vẫn DUYỆT TAY.")


async def post_shutdown(app):
    for t in _loops:
        t.cancel()


# ============================== BẢNG ADMIN ==============================
# Admin = ID nằm trong ADMIN_CHAT_IDS (config.env). Bấm /start hoặc /admin sẽ thấy nút "🛠 Bảng Admin".
# Admin chính (ID đầu tiên) tạo ưu đãi / gifcode bằng nút bấm (wizard); admin phụ chỉ duyệt đơn, xem kho.

KIND_NAME = {
    "key_pct": "Giảm % giá key",
    "key_flat": "Giảm tiền giá key",
    "dep_pct": "Nạp tặng thêm %",
    "money": "Tặng tiền vào số dư",
    "key": "Tặng 1 key",
}
WIZ_VALUE_PROMPT = {
    "key_pct": "Nhập <b>% giảm giá key</b> (1–99). Ví dụ: <code>20</code>",
    "key_flat": "Nhập <b>số tiền giảm cho mỗi key</b>. Ví dụ: <code>5000</code> hoặc <code>5k</code>",
    "dep_pct": "Nhập <b>% tặng thêm</b> trên giá trị nạp (1–200). Ví dụ: <code>10</code>",
    "money": "Nhập <b>số tiền tặng</b> vào số dư. Ví dụ: <code>50000</code> hoặc <code>50k</code>",
}
WIZ_ORDER = ["k", "value", "game", "pkg", "min", "secs", "uses", "count", "box"]  # thứ tự các lựa chọn (lùi bước thì xóa từ đó trở đi)
WIZ_FIRST_KEY = {
    "pgroup": "k", "ptype": "k", "gtype": "k", "value": "value", "game": "game", "pkg": "pkg",
    "min": "min", "min_c": "min", "dur": "secs", "dur_c": "secs", "uses": "uses", "uses_c": "uses", "box": "box",
    "hours": "pkg", "hours_c": "pkg", "count": "count", "count_c": "count",
}
WIZ_CMD_STEP = {  # nút nào chỉ có tác dụng ở bước nào (chặn bấm nhầm nút của tin cũ)
    "pg": ("pgroup",), "t": ("ptype", "gtype"), "g": ("game",), "k": ("pkg",), "m": ("min",), "mc": ("min",),
    "d": ("dur",), "dc": ("dur",), "u": ("uses",), "uc": ("uses",), "x": ("box",), "cc": ("confirm",), "ok": ("confirm",),
    "h": ("hours",), "hc": ("hours",), "n": ("count",), "nc": ("count",),
}


def admin_panel(uid):
    perms = perms_of(uid)
    n_user = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    n_ord = db.execute("SELECT COUNT(*) FROM orders WHERE status='pending'").fetchone()[0]
    n_fb = db.execute("SELECT COUNT(*) FROM feedback WHERE status='pending'").fetchone()[0]
    n_gift = db.execute("SELECT COUNT(*) FROM giftcodes WHERE used_count<max_uses").fetchone()[0]
    n_pur = db.execute("SELECT COUNT(*) FROM purchases WHERE status='pending'").fetchone()[0]
    n_sg = db.execute("SELECT COUNT(*) FROM suggestions WHERE read_at IS NULL").fetchone()[0]
    text = (
        f"🛠 <b>BẢNG ADMIN</b> · <b>{role_text(uid)}</b>\n{LINE}\n"
        f"👥 Khách: <b>{n_user}</b>\n"
        f"⏳ Chờ duyệt: <b>{n_ord}</b> đơn nạp · <b>{n_fb}</b> feedback\n"
        f"🔥 Ưu đãi đang chạy: <b>{len(active_promos())}</b>\n"
        f"🎁 Gifcode còn lượt: <b>{n_gift}</b>\n"
        + (f"📮 Hòm thư: <b>{n_sg}</b> góp ý chưa đọc\n" if "mail" in perms else "")
        + (f"⚠️ Đơn key đang chờ sunviw: <b>{n_pur}</b>\n" if n_pur and is_main(uid) else "")
        + (f"🧰 Share Tool: <b>{tools_count()}</b> tool\n" if is_main(uid) else "")
        + f"{LINE}\n"
    )
    if not is_main(uid):
        have = "\n".join("• " + PERM_NAME[p] for p in BOT_PERMS if p in perms) or "• (chưa có quyền nào)"
        text += f"🔐 <b>Quyền của bạn</b>\n{have}\n<i>Cần thêm quyền? Nhờ admin chính tích thêm ở panel — áp dụng sau vài giây.</i>\n{LINE}\n"
    text += "Chọn chức năng 👇"
    rows = []
    if "promo" in perms:
        rows.append([B("🔥 Tạo Ưu Đãi", callback_data="aw:promo"), B("📋 DS Ưu Đãi", callback_data="adm:promos")])
    if "gift" in perms:
        rows.append([B("🎁 Tạo Gifcode", callback_data="aw:gift"), B("🎟 DS Gifcode", callback_data="adm:gifts")])
    row = []
    if perms & {"deposit", "feedback"}:
        row.append(B("⏳ Chờ Duyệt", callback_data="adm:pending"))
    row.append(B("🎮 Trạng Thái Game", callback_data="adm:stock"))
    rows.append(row)
    # Quản lý khách · Hòm thư · Lịch sử giao dịch · Xóa thông báo: hiện theo QUYỀN (admin chính có hết; bấm lén khi thiếu quyền vẫn bị chặn ở admin_route)
    ops = []
    if "customers" in perms:
        ops.append(B("👥 Quản Lý Khách", callback_data="adm:cm"))
    if "mail" in perms:
        ops.append(B(f"📮 Hòm Thư ({n_sg})" if n_sg else "📮 Hòm Thư", callback_data="adm:mail"))
    if ops:
        rows.append(ops)
    ops = []
    if "txhistory" in perms:
        ops.append(B("📜 Lịch Sử Giao Dịch", callback_data="adm:txh:a:1:0"))  # nạp tiền + mua key của TOÀN BỘ khách
    if "bcdel" in perms:
        ops.append(B("🗑 Xóa Thông Báo", callback_data="adm:bcl"))
    if ops:
        rows.append(ops)
    if is_main(uid):  # Share Tool: chỉ admin chính (gửi file + đặt tên cho khách tải về)
        rows.append([B("📤 Share Tool", callback_data="adm:sh:0")])
    if "broadcast" in perms:
        rows.append([B("📢 Thông Báo Toàn Bot", callback_data="bc:go")])
    rows.append([B("📖 Lệnh Khác", callback_data="adm:help"), B("🏠 Trang chủ", callback_data="home")])
    return text, K(rows)


def promo_list_screen():
    rows = db.execute("SELECT * FROM promos ORDER BY id DESC LIMIT 6").fetchall()
    now = int(time.time())
    out, btns = [], []
    for p in rows:
        st = "⏰" if (p["ends"] and p["ends"] <= now) else ("🟢" if p["active"] else "⚪")
        out.append(f"{st} <code>#{p['id']}</code> {promo_line(p)}")
        btns.append(
            [
                B(("⏸ Tắt" if p["active"] else "▶️ Bật") + f" #{p['id']}", callback_data=f"adm:pt:{p['id']}"),
                B(f"🗑 Xóa #{p['id']}", callback_data=f"adm:pd:{p['id']}"),
            ]
        )
    body = "\n".join(out) if out else "<i>Chưa có ưu đãi nào.</i>"
    text = f"📋 <b>DANH SÁCH ƯU ĐÃI</b>\n{LINE}\n{body}\n{LINE}\n🟢 đang chạy · ⚪ đã tắt · ⏰ hết hạn"
    btns.append([B("🔥 Tạo Ưu Đãi", callback_data="aw:promo")])
    btns.append([B("⬅️ Bảng admin", callback_data="adm")])
    return text, K(btns)


def gift_list_screen():
    rows = db.execute("SELECT * FROM giftcodes WHERE batch IS NULL ORDER BY created DESC LIMIT 6").fetchall()
    lots = db.execute(
        "SELECT batch, kind, amount, game, pkg_code, max_uses, COUNT(*) n, "
        "SUM(CASE WHEN used_count>0 THEN 1 ELSE 0 END) used, SUM(CASE WHEN used_count<max_uses THEN 1 ELSE 0 END) free, MIN(created) c "
        "FROM giftcodes WHERE batch IS NOT NULL GROUP BY batch ORDER BY c DESC LIMIT 4"
    ).fetchall()
    out = [
        f"📦 <code>#{l['batch']}</code> · <b>{l['n']}</b> mã · {gift_reward_text(l)} · đã dùng <b>{l['used']}/{l['n']}</b> mã · còn lượt <b>{l['free']}</b>"
        for l in lots
    ]
    out += [
        f"🎟 <code>{esc(g['code'])}</code> · {gift_reward_text(g)} · đã nhập <b>{g['used_count']}/{g['max_uses']}</b>"
        for g in rows
    ]
    body = "\n".join(out) if out else "<i>Chưa có gifcode nào.</i>"
    text = (
        f"🎟 <b>DANH SÁCH GIFCODE</b>\n{LINE}\n{body}\n{LINE}\n"
        f"<i>📦 = lô tạo hàng loạt (4 lô mới nhất) · 🎟 = mã lẻ (6 mã mới nhất). Với mỗi lô: 📋 Xem mã còn lượt · 📢 Đăng cả lô lên box · 🗑 Xóa lô.</i>"
    )
    btns = []
    for l in lots:
        btns.append([
            B(f"📋 Xem #{l['batch']}", callback_data=f"adm:gbx:{l['batch']}"),
            B(f"📢 Box #{l['batch']}", callback_data=f"adm:gbp:{l['batch']}"),
            B(f"🗑 Xóa #{l['batch']}", callback_data=f"adm:gbd:{l['batch']}"),
        ])
    dels = [B(f"🗑 {g['code']}", callback_data=f"adm:gd:{g['code']}") for g in rows if len(g["code"]) <= 40]
    btns += [dels[i : i + 2] for i in range(0, len(dels), 2)]
    btns.append([B("🎁 Tạo Gifcode", callback_data="aw:gift")])
    btns.append([B("⬅️ Bảng admin", callback_data="adm")])
    return text, K(btns)


def wiz_new(ctx, kind, uid):
    ctx.user_data["wiz"] = {"kind": kind, "uid": uid, "hist": [], "step": None}


def wiz_go(ctx, step):
    w = ctx.user_data["wiz"]
    if w["step"]:
        w["hist"].append(w["step"])
    w["step"] = step


def wiz_back(ctx):
    """Lùi 1 bước và xóa các lựa chọn từ bước đó trở đi. Hết lịch sử -> step None (về bảng admin)."""
    w = ctx.user_data["wiz"]
    w["step"] = w["hist"].pop() if w["hist"] else None
    key = WIZ_FIRST_KEY.get(w["step"])
    if key:
        for k in WIZ_ORDER[WIZ_ORDER.index(key) :]:
            w.pop(k, None)


def wiz_next(ctx, step, sub=False):
    """Đi tới bước kế. sub=True: đang ở bước nhập chữ con (vd 'dur_c') -> thoát về bước cha trước khi đi tiếp."""
    w = ctx.user_data["wiz"]
    if sub and w["hist"]:
        w["step"] = w["hist"].pop()
    if w["step"] != step:
        wiz_go(ctx, step)


def wiz_lines(w):
    """Các lựa chọn admin đã chọn tới lúc này."""
    k, out = w.get("k"), []
    if k:
        out.append(f"• Loại: <b>{KIND_NAME[k]}</b>")
    if w.get("value") is not None:
        out.append("• Giá trị: <b>" + (f"{w['value']}%" if k in ("key_pct", "dep_pct") else money(w["value"])) + "</b>")
    if "game" in w:
        gm = db.execute("SELECT name FROM games WHERE code=?", (w["game"],)).fetchone() if w["game"] else None
        out.append("• Game: <b>" + (esc(gm["name"]) if gm else (esc(w["game"]) if w["game"] else "tất cả game")) + "</b>")
    if "pkg" in w:
        out.append("• Gói: <b>" + (pkg_label(w["pkg"]) if w["pkg"] else "tất cả gói") + "</b>")
    if w.get("min"):
        out.append(f"• Nạp tối thiểu: <b>{money(w['min'])}</b>")
    if "secs" in w:
        out.append("• Thời hạn: <b>" + (fmt_span(w["secs"]) if w["secs"] else "không giới hạn") + "</b>")
    if w.get("uses"):
        out.append(f"• Số lượng nhập: <b>{w['uses']}</b> lượt" + (" / mã" if (w.get("count") or 1) > 1 else ""))
    if w.get("count"):
        out.append(f"• Số mã tạo: <b>{w['count']}</b> mã" + (" (hàng loạt)" if w["count"] > 1 else ""))
    if "box" in w:
        out.append("• Đăng gifcode lên box: <b>" + ("có" if w["box"] else "không") + "</b>")
    return "\n".join(out) + "\n\n" if out else ""


def wiz_render(ctx, chat, mid, uid=None):
    """Vẽ bước hiện tại của wizard -> (text, kb). Bước nhập chữ sẽ đặt ctx.user_data['await']."""
    ctx.user_data.pop("await", None)
    w = ctx.user_data.get("wiz")
    if not w or not w.get("step"):
        return admin_panel(uid or (w or {}).get("uid") or MAIN_ADMIN)
    is_promo = w["kind"] == "promo"
    head = (f"🔥 <b>TẠO ƯU ĐÃI</b>\n{LINE}\n" if is_promo else f"🎁 <b>TẠO GIFCODE</b>\n{LINE}\n") + wiz_lines(w)
    nav = [B("⬅️ Quay lại", callback_data="aw:b"), B("❌ Hủy", callback_data="adm")]
    step = w["step"]

    def ask(text):  # bước nhập chữ
        ctx.user_data["await"] = {"type": "wiz", "chat": chat, "msg": mid}
        return head + text, K([nav])

    if step == "pgroup":
        return head + "Chọn loại ưu đãi muốn tạo 👇", K(
            [
                [B("🛒 Ưu đãi mua key", callback_data="aw:pg:key")],
                [B("💰 Ưu đãi nạp tiền", callback_data="aw:pg:dep")],
                nav,
            ]
        )
    if step == "ptype":
        return head + "🛒 <b>Ưu đãi mua key</b> — chọn cách giảm 👇", K(
            [
                [B("📉 Giảm theo %", callback_data="aw:t:key_pct")],
                [B("💵 Giảm số tiền cố định", callback_data="aw:t:key_flat")],
                nav,
            ]
        )
    if step == "gtype":
        return head + "Chọn loại phần thưởng của gifcode 👇", K(
            [
                [B("💰 Nạp tiền: tặng thêm % giá trị đơn", callback_data="aw:t:dep_pct")],
                [B("🛒 Mua key: giảm theo %", callback_data="aw:t:key_pct")],
                [B("🛒 Mua key: giảm số tiền", callback_data="aw:t:key_flat")],
                [B("💲 Tặng tiền vào số dư", callback_data="aw:t:money")],
                [B("🔑 Tặng 1 key", callback_data="aw:t:key")],
                nav,
            ]
        )
    if step == "value":
        return ask(WIZ_VALUE_PROMPT[w["k"]])
    if step == "game":
        games = games_all()
        btns = [B(g["name"], callback_data=f"aw:g:{g['code']}") for g in games]
        rows = [[B("🌐 Tất cả game", callback_data="aw:g:*")]] if is_promo else []
        rows += [btns[i : i + 2] for i in range(0, len(btns), 2)]
        return head + "Chọn <b>game</b> áp dụng 👇", K(rows + [nav])
    if step == "pkg":
        if w.get("game"):
            codes = [r["code"] for r in db.execute("SELECT code FROM packages WHERE game=? ORDER BY price", (w["game"],))]
        else:
            codes = [r["code"] for r in db.execute(
                "SELECT p.code, MIN(p.price) mp FROM packages p JOIN games g ON g.code=p.game AND g.api=1 GROUP BY p.code ORDER BY mp")]
        btns = [B(pkg_label(c), callback_data=f"aw:k:{c}") for c in codes]
        rows = [[B("📦 Tất cả gói", callback_data="aw:k:*")]] if is_promo else []
        rows += [btns[i : i + 3] for i in range(0, len(btns), 3)]
        if not is_promo:  # gifcode tặng key: ngoài gói theo ngày còn tặng được key theo GIỜ
            rows.append([B(f"⏱ Tặng theo GIỜ (1 – {GIFT_HOURS_MAX} giờ)", callback_data="aw:k:h")])
        return head + "Chọn <b>gói</b> áp dụng 👇", K(rows + [nav])
    if step == "hours":
        rows = [
            [B(f"{n} giờ", callback_data=f"aw:h:{n}") for n in (1, 3, 6)],
            [B(f"{n} giờ", callback_data=f"aw:h:{n}") for n in (12, 24, 48)],
            [B("✏️ Nhập số giờ khác", callback_data="aw:hc")],
        ]
        return head + "⏱ Key tặng dài bao nhiêu <b>giờ</b>? 👇\n<i>Hạn tính từ lần dùng đầu tiên của khách.</i>", K(rows + [nav])
    if step == "hours_c":
        return ask(f"Nhập <b>số giờ</b> của key tặng (1 – {GIFT_HOURS_MAX}). Ví dụ: <code>2</code>")
    if step == "min":
        rows = [
            [B("Không tối thiểu", callback_data="aw:m:0")],
            [B(money(a), callback_data=f"aw:m:{a}") for a in (50000, 100000, 200000)],
            [B(money(500000), callback_data="aw:m:500000"), B("✏️ Nhập số khác", callback_data="aw:mc")],
        ]
        return head + "Mức <b>nạp tối thiểu</b> để được ưu đãi? 👇", K(rows + [nav])
    if step == "min_c":
        return ask("Nhập mức nạp tối thiểu. Ví dụ: <code>50000</code> hoặc <code>50k</code> (<code>0</code> = không tối thiểu)")
    if step == "dur":
        rows = [
            [B("1 ngày", callback_data="aw:d:1d"), B("3 ngày", callback_data="aw:d:3d")],
            [B("7 ngày", callback_data="aw:d:7d"), B("30 ngày", callback_data="aw:d:30d")],
            [B("♾ Không giới hạn", callback_data="aw:d:0"), B("✏️ Nhập khác", callback_data="aw:dc")],
        ]
        return head + "Ưu đãi chạy trong bao lâu? 👇", K(rows + [nav])
    if step == "dur_c":
        return ask("Nhập thời hạn: <code>30m</code> (phút), <code>12h</code> (giờ), <code>2d</code> (ngày) hoặc <code>0</code> = không giới hạn")
    if step == "uses":
        rows = [
            [B(str(n), callback_data=f"aw:u:{n}") for n in (1, 5, 10)],
            [B(str(n), callback_data=f"aw:u:{n}") for n in (50, 100, 500)],
            [B("1000", callback_data="aw:u:1000"), B("✏️ Nhập số khác", callback_data="aw:uc")],
        ]
        return head + "<b>Số lượng</b>: mỗi gifcode cho nhập tối đa bao nhiêu lần? (mỗi khách chỉ nhập 1 lần / mã) 👇", K(rows + [nav])
    if step == "uses_c":
        return ask("Nhập số lượng được nhập (1 – 100000). Ví dụ: <code>30</code>")
    if step == "count":
        rows = [
            [B(str(n), callback_data=f"aw:n:{n}") for n in (1, 5, 10)],
            [B(str(n), callback_data=f"aw:n:{n}") for n in (20, 50, 100)],
            [B("200", callback_data="aw:n:200"), B("✏️ Nhập số khác", callback_data="aw:nc")],
        ]
        return head + (
            "🎟 <b>Tạo bao nhiêu gifcode?</b>\n"
            "<i>1 = một mã (được đặt mã riêng / đăng box). Từ 2 trở lên = tạo HÀNG LOẠT mã ngẫu nhiên, "
            "bot gửi danh sách mã và cho bạn chọn đăng cả lô lên box.</i> 👇"
        ), K(rows + [nav])
    if step == "count_c":
        return ask(f"Nhập <b>số gifcode</b> muốn tạo (1 – {GIFT_BULK_MAX}). Ví dụ: <code>50</code>")
    if step == "box":
        warn = (
            ""
            if NOTIFY_CHAT is not None
            else "\n\n⚠️ <i>Chưa cấu hình box (FEEDBACK_CHAT_ID / NOTIFY_CHAT_ID) — nếu chọn đăng thì bot cũng chưa đăng được.</i>"
        )
        return (
            head
            + "Có <b>đăng gifcode này lên box</b> không?\n"
            + "<i>Đăng: mã hiện công khai trong box để mọi người cùng nhập (tối đa theo số lượng bạn đặt).\n"
            + "Không đăng: bot chỉ tạo mã, bạn tự gửi riêng cho ai muốn tặng.</i>"
            + warn,
            K(
                [
                    [B("📢 Đăng lên box", callback_data="aw:x:1")],
                    [B("🔒 Không đăng", callback_data="aw:x:0")],
                    nav,
                ]
            ),
        )
    if step == "code_c":
        return ask("Nhập mã gifcode riêng (4–20 ký tự: chữ, số, <code>-</code> hoặc <code>_</code>). Ví dụ: <code>TET2026</code>")
    # confirm
    if is_promo:
        p = {"kind": w["k"], "value": w["value"], "game": w.get("game"), "pkg_code": w.get("pkg"), "min_amount": w.get("min", 0)}
        when = f"<b>{fmt_span(w['secs'])}</b>" if w["secs"] else "<b>không giới hạn thời gian</b>"
        body = (
            f"{'💰' if w['k'] == 'dep_pct' else '🛒'} {promo_desc(p)}\n"
            f"⏳ Áp dụng {when}\n\n<i>Tạo xong bot sẽ tự đăng thông báo lên box.</i>"
        )
        rows = [[B("✅ Tạo ưu đãi", callback_data="aw:ok")]]
    else:
        w.setdefault("code", gen_code())
        gft = {"kind": w["k"], "amount": w.get("value", 0), "game": w.get("game"), "pkg_code": w.get("pkg")}
        cnt = int(w.get("count") or 1)
        if cnt > 1:
            body = (
                f"📦 Tạo <b>{cnt}</b> gifcode ngẫu nhiên (1 lô)\n"
                f"Phần thưởng mỗi mã: {gift_reward_text(gft)}\n"
                f"🔢 Mỗi mã nhập tối đa: <b>{w.get('uses', 1)}</b> lượt (mỗi khách chỉ nhập được 1 mã trong lô)\n\n"
                f"<i>Tạo xong bot gửi danh sách mã, kèm nút 📢 Đăng cả lô lên box nếu bạn muốn.</i>"
            )
            rows = [[B(f"✅ Tạo {cnt} gifcode", callback_data="aw:ok")]]
        else:
            body = (
                f"🎟 Mã: <code>{esc(w['code'])}</code>\n"
                f"Phần thưởng: {gift_reward_text(gft)}\n"
                f"🔢 Số lượng nhập: <b>{w.get('uses', 1)}</b> lượt (mỗi khách 1 lần)\n\n"
                f"<i>Khách nhập mã ở mục Nạp Tiền / Mua Key → 🎁 Nhập Gifcode.</i>"
            )
            rows = [[B("✅ Tạo gifcode", callback_data="aw:ok"), B("✏️ Đặt mã riêng", callback_data="aw:cc")]]
    return f"{head}📝 <b>XÁC NHẬN</b>\n{body}", K(rows + [nav])


def wiz_apply(ctx, w, cmd, arg):
    """Áp dụng 1 lựa chọn bằng nút vào wizard. Trả về chuỗi cảnh báo nếu lựa chọn không hợp lệ."""
    is_promo = w["kind"] == "promo"
    if cmd == "pg":
        if arg == "key":
            wiz_go(ctx, "ptype")
        elif arg == "dep":
            w["k"] = "dep_pct"
            wiz_go(ctx, "value")
        else:
            return "Lựa chọn không hợp lệ."
    elif cmd == "t":
        ok = ("key_pct", "key_flat", "dep_pct") if is_promo else ("dep_pct", "key_pct", "key_flat", "money", "key")
        if arg not in ok:
            return "Lựa chọn không hợp lệ."
        w["k"] = arg
        wiz_go(ctx, "game" if arg == "key" else "value")
    elif cmd == "g":
        if arg == "*":
            if not is_promo:
                return "Gifcode tặng key phải chọn 1 game cụ thể."
            w["game"] = None
        elif db.execute("SELECT 1 FROM games WHERE code=? AND api=1", (arg,)).fetchone():
            w["game"] = arg
        else:
            return "Game không tồn tại."
        wiz_go(ctx, "pkg")
    elif cmd == "k":
        if arg == "h":  # gifcode tặng key theo GIỜ
            if is_promo:
                return "Lựa chọn không hợp lệ."
            wiz_go(ctx, "hours")
            return
        if arg == "*":
            if not is_promo:
                return "Gifcode tặng key phải chọn 1 gói cụ thể."
            w["pkg"] = None
        else:
            sql, args = "SELECT 1 FROM packages WHERE code=?", [arg]
            if w.get("game"):
                sql, args = sql + " AND game=?", args + [w["game"]]
            if not db.execute(sql, args).fetchone():
                return "Gói không tồn tại."
            w["pkg"] = arg
        wiz_go(ctx, "dur" if is_promo else "uses")
    elif cmd == "m":
        if not arg.isdigit():
            return "Lựa chọn không hợp lệ."
        w["min"] = int(arg)
        wiz_go(ctx, "dur")
    elif cmd == "mc":
        wiz_go(ctx, "min_c")
    elif cmd == "d":
        secs = parse_duration(arg)
        if secs is None:
            return "Lựa chọn không hợp lệ."
        w["secs"] = secs
        wiz_go(ctx, "confirm")
    elif cmd == "dc":
        wiz_go(ctx, "dur_c")
    elif cmd == "h":
        if is_promo or not arg.isdigit() or not 1 <= int(arg) <= GIFT_HOURS_MAX:
            return "Lựa chọn không hợp lệ."
        w["pkg"] = f"{int(arg)}h"
        wiz_go(ctx, "uses")
    elif cmd == "hc":
        wiz_go(ctx, "hours_c")
    elif cmd == "u":
        if not arg.isdigit() or not 1 <= int(arg) <= 100000:
            return "Lựa chọn không hợp lệ."
        w["uses"] = int(arg)
        wiz_go(ctx, "count")
    elif cmd == "uc":
        wiz_go(ctx, "uses_c")
    elif cmd == "n":
        if not arg.isdigit() or not 1 <= int(arg) <= GIFT_BULK_MAX:
            return "Lựa chọn không hợp lệ."
        w["count"] = int(arg)
        wiz_go(ctx, "box" if w["count"] == 1 else "confirm")  # hàng loạt: không hỏi đăng box
    elif cmd == "nc":
        wiz_go(ctx, "count_c")
    elif cmd == "x":  # chọn có đăng gifcode lên box hay không
        if arg not in ("0", "1"):
            return "Lựa chọn không hợp lệ."
        w["box"] = arg == "1"
        wiz_go(ctx, "confirm")
    elif cmd == "cc":
        wiz_go(ctx, "code_c")


async def wiz_text(ctx, st, text):
    """Admin gõ chữ ở bước nhập tay của wizard (giá trị / mức nạp tối thiểu / thời hạn / số lượng / mã riêng)."""
    w = ctx.user_data.get("wiz")
    if not w or not w.get("step"):
        return
    chat, mid, step = st["chat"], st["msg"], w["step"]
    err = nxt = None
    sub = step.endswith("_c")  # bước nhập tay con của một bước nút bấm
    if step == "value":
        v = parse_value(w["k"], text)
        if v is None:
            err = "⚠️ <b>Giá trị không hợp lệ.</b> Hãy nhập lại."
        else:
            w["value"] = v
            nxt = ("min" if w["k"] == "dep_pct" else "game") if w["kind"] == "promo" else "uses"
    elif step == "min_c":
        v = parse_amount(text)
        if v is None:
            err = "⚠️ <b>Số tiền không hợp lệ.</b> Ví dụ: <code>50000</code> hoặc <code>50k</code>."
        else:
            w["min"], nxt = v, "dur"
    elif step == "dur_c":
        v = parse_duration(text)
        if v is None:
            err = "⚠️ <b>Thời hạn không hợp lệ.</b> Ví dụ: <code>12h</code>, <code>2d</code>."
        else:
            w["secs"], nxt = v, "confirm"
    elif step == "hours_c":
        m = re.fullmatch(r"([0-9]{1,4})\s*h?", text.lower())
        if m and 1 <= int(m.group(1)) <= GIFT_HOURS_MAX:
            w["pkg"], nxt = f"{int(m.group(1))}h", "uses"
        else:
            err = f"⚠️ <b>Số giờ không hợp lệ.</b> Nhập số từ 1 đến {GIFT_HOURS_MAX}."
    elif step == "uses_c":
        if re.fullmatch(r"[0-9]{1,6}", text) and 1 <= int(text) <= 100000:
            w["uses"], nxt = int(text), "count"
        else:
            err = "⚠️ <b>Số lượng không hợp lệ.</b> Nhập số từ 1 đến 100000."
    elif step == "count_c":
        if re.fullmatch(r"[0-9]{1,4}", text) and 1 <= int(text) <= GIFT_BULK_MAX:
            w["count"] = int(text)
            nxt = "box" if w["count"] == 1 else "confirm"
        else:
            err = f"⚠️ <b>Số gifcode không hợp lệ.</b> Nhập số từ 1 đến {GIFT_BULK_MAX}."
    elif step == "code_c":
        code = text.upper()
        if re.fullmatch(r"[A-Z0-9_-]{4,20}", code):
            w["code"], nxt = code, "confirm"
        else:
            err = "⚠️ <b>Mã không hợp lệ.</b> Dùng 4–20 ký tự: chữ, số, <code>-</code> hoặc <code>_</code>."
    else:
        return  # bước chọn bằng nút: bỏ qua chữ gõ vào
    if err:
        t, kb = wiz_render(ctx, chat, mid, w["uid"])
        await edit_or_send(ctx.bot, chat, mid, f"{t}\n\n{err}", kb)
        return
    wiz_next(ctx, nxt, sub=sub)
    t, kb = wiz_render(ctx, chat, mid, w["uid"])
    await edit_or_send(ctx.bot, chat, mid, t, kb)


async def wiz_finish(q, ctx, w, uid):
    """Bấm ✅ Tạo ở bước xác nhận."""
    if w["kind"] == "promo":
        if "value" not in w or "secs" not in w:
            return "Thiếu thông tin, hãy tạo lại."
        p = create_promo(w["k"], w["value"], w.get("game"), w.get("pkg"), w.get("min", 0), w["secs"])
        ctx.user_data.pop("wiz", None)
        posted = await post_box(ctx.bot, promo_box_text(p))  # báo ưu đãi mới lên box (kèm thời gian áp dụng)
        note = (
            "📢 Đã đăng thông báo lên box."
            if posted
            else "⚠️ Chưa đăng được lên box (chưa cấu hình FEEDBACK_CHAT_ID / NOTIFY_CHAT_ID, hoặc bot chưa có quyền gửi tin)."
        )
        text = f"🔥 <b>ĐÃ TẠO ƯU ĐÃI #{p['id']}</b>\n{LINE}\n{promo_line(p)}\n\n{note}"
        kb = K([[B("🔥 Tạo thêm", callback_data="aw:promo"), B("🛠 Bảng admin", callback_data="adm")]])
    else:
        if "uses" not in w or (w["k"] == "key" and not (w.get("game") and w.get("pkg"))) or (w["k"] != "key" and "value" not in w):
            return "Thiếu thông tin, hãy tạo lại."
        if w["k"] == "key" and pkg_hours(w.get("pkg")) and not 1 <= pkg_hours(w["pkg"]) <= GIFT_HOURS_MAX:
            return "Số giờ không hợp lệ, hãy tạo lại."
        cnt = int(w.get("count") or 1)
        if cnt > 1:  # tạo HÀNG LOẠT: mã ngẫu nhiên, gửi danh sách mã + nút đăng cả lô lên box
            batch, codes = create_gift_batch(uid, w["k"], w.get("value", 0), w.get("game"), w.get("pkg"), w["uses"], cnt)
            ctx.user_data.pop("wiz", None)
            gft = {"kind": w["k"], "amount": w.get("value", 0), "game": w.get("game"), "pkg_code": w.get("pkg")}
            await show(
                q, ctx,
                f"🎁 <b>ĐÃ TẠO {len(codes)} GIFCODE</b> · lô <code>#{batch}</code>\n{LINE}\n"
                f"Phần thưởng mỗi mã: {gift_reward_text(gft)}\n"
                f"🔢 Mỗi mã nhập tối đa: <b>{w['uses']}</b> lượt (mỗi khách chỉ nhập được 1 mã trong lô)\n\n"
                f"<i>Danh sách mã gửi ngay bên dưới — bấm 📢 Đăng cả lô lên box ở cuối danh sách nếu muốn đăng.</i>",
                None,  # nút nằm ở tin cuối của danh sách (sát dưới cùng, đỡ phải cuộn lên)
            )
            await send_gift_batch(ctx.bot, q.message.chat_id, batch, codes, gft, w["uses"], gift_batch_kb(batch))
            return
        g = create_gift(uid, w["k"], w.get("value", 0), w.get("game"), w.get("pkg"), w["uses"], w["code"])
        if not g:
            return "❌ Mã này đã tồn tại. Bấm ✏️ Đặt mã riêng để đổi mã khác."
        ctx.user_data.pop("wiz", None)
        if w.get("box"):  # admin chọn đăng gifcode lên box (đăng xong mới báo kết quả)
            ok, total = await post_gift_box(ctx.bot, [g["code"]], g, g["max_uses"], await bot_username(ctx.bot))
            posted = ok == total
            note = (
                "📢 Đã đăng gifcode lên box (tự cập nhật khi có người nhập)."
                if posted
                else "⚠️ Chưa đăng được lên box (chưa cấu hình FEEDBACK_CHAT_ID / NOTIFY_CHAT_ID, hoặc bot chưa có quyền gửi tin). Bạn tự gửi mã cho khách nhé."
            )
        else:
            note = "🔒 Không đăng lên box — bạn tự gửi mã cho khách."
        text = (
            f"🎁 <b>ĐÃ TẠO GIFCODE</b>\n{LINE}\n"
            f"🎟 Mã: <code>{esc(g['code'])}</code>\n"
            f"Phần thưởng: {gift_reward_text(g)}\n"
            f"🔢 Số lượng nhập: <b>{g['max_uses']}</b> lượt\n"
            f"{note}\n\n"
            f"<i>Chạm vào mã để sao chép.\nKhách nhập ở mục Nạp Tiền / Mua Key → 🎁 Nhập Gifcode.</i>"
        )
        kb = K([[B("🎁 Tạo thêm", callback_data="aw:gift"), B("🛠 Bảng admin", callback_data="adm")]])
    await show(q, ctx, text, kb)


async def wiz_route(q, ctx, data, uid):
    chat, mid = q.message.chat_id, q.message.message_id
    parts = data.split(":", 2)  # aw:<lệnh>[:<tham số>]
    cmd, arg = parts[1], (parts[2] if len(parts) > 2 else "")
    alert = None
    if cmd in ("promo", "gift"):
        if not has_perm(uid, cmd):
            return "⛔ Bạn chưa được cấp quyền này."
        wiz_new(ctx, cmd, uid)
        wiz_go(ctx, "pgroup" if cmd == "promo" else "gtype")
    else:
        w = ctx.user_data.get("wiz")
        if w and (w.get("uid") != uid or not has_perm(uid, w["kind"])):
            ctx.user_data.pop("wiz", None)
            await show(q, ctx, *admin_panel(uid))
            return "⛔ Bạn chưa được cấp quyền này."
        if not w or not w.get("step"):
            await show(q, ctx, *admin_panel(uid))
            return "Phiên tạo đã hết hạn, hãy mở lại từ Bảng Admin."
        if cmd == "b":
            wiz_back(ctx)
            if not w["step"]:
                ctx.user_data.pop("wiz", None)
        elif w["step"] in WIZ_CMD_STEP.get(cmd, ()):
            if cmd == "ok":
                return await wiz_finish(q, ctx, w, uid)
            alert = wiz_apply(ctx, w, cmd, arg)
        # nút của tin cũ (không đúng bước hiện tại): bỏ qua, chỉ vẽ lại bước hiện tại
    await show(q, ctx, *wiz_render(ctx, chat, mid, uid))
    return alert


# ============================== HÒM THƯ GÓP Ý ==============================
# Khách bấm "📮 Góp Ý" ở trang chủ -> gõ chữ -> lưu bảng suggestions. CHỈ admin chính đọc ở Bảng admin → "📮 Hòm Thư".
# Chưa đọc = read_at IS NULL; mở 1 góp ý là tự đánh dấu đã đọc.


def mail_counts():
    r = db.execute("SELECT COUNT(*) a, SUM(CASE WHEN read_at IS NULL THEN 1 ELSE 0 END) n FROM suggestions").fetchone()
    return r["a"] or 0, r["n"] or 0


def mail_snip(text, n=60):
    t = " ".join((text or "").split())
    return esc(t if len(t) <= n else t[: n - 1] + "…")


def mail_list_screen(flt="n", page=0):
    """flt: n = chỉ chưa đọc · a = tất cả. Mới nhất lên đầu."""
    total, unread = mail_counts()
    count = unread if flt == "n" else total
    pages = max(1, -(-count // MAIL_PER_PAGE))
    page = min(max(page, 0), pages - 1)
    where = "WHERE s.read_at IS NULL" if flt == "n" else ""
    rows = db.execute(
        "SELECT s.id, s.user_id, s.text, s.at, s.read_at, s.replied_at, u.name FROM suggestions s "
        f"LEFT JOIN users u ON u.id=s.user_id {where} ORDER BY s.id DESC LIMIT ? OFFSET ?",
        (MAIL_PER_PAGE, page * MAIL_PER_PAGE),
    ).fetchall()
    out, btns = [], []
    for r in rows:
        mark = "⚪" if r["read_at"] else "🔵"
        rep = " ↩️" if r["replied_at"] else ""
        out.append(f"{mark} <code>#{r['id']}</code>{rep} <b>{esc(r['name'] or 'Khách')}</b> · {fmt_time(r['at'])}\n      {mail_snip(r['text'])}")
        btns.append(B(f"{mark} #{r['id']}{rep}", callback_data=f"adm:mv:{r['id']}:{flt}:{page}"))
    body = "\n".join(out) if out else ("<i>Không có góp ý chưa đọc 🎉</i>" if flt == "n" else "<i>Hòm thư đang trống.</i>")
    text = (
        f"📮 <b>HÒM THƯ GÓP Ý</b>\n{LINE}\n"
        f"📬 Chưa đọc: <b>{unread}</b> · Tổng: <b>{total}</b>\n{LINE}\n"
        f"{body}\n{LINE}\n"
        f"🔵 chưa đọc · ⚪ đã đọc · ↩️ đã trả lời · <i>Bấm số góp ý để đọc &amp; trả lời</i>"
    )
    kb = [btns[i : i + 3] for i in range(0, len(btns), 3)]
    kb.append(
        [
            B(("• " if flt == "n" else "") + "🔵 Chưa đọc", callback_data="adm:mail:n:0"),
            B(("• " if flt == "a" else "") + "📚 Tất cả", callback_data="adm:mail:a:0"),
        ]
    )
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(B("◀️ Trước", callback_data=f"adm:mail:{flt}:{page - 1}"))
        nav.append(B(f"{page + 1}/{pages}", callback_data=f"adm:mail:{flt}:{page}"))
        if page < pages - 1:
            nav.append(B("Sau ▶️", callback_data=f"adm:mail:{flt}:{page + 1}"))
        kb.append(nav)
    if unread:
        kb.append([B("✅ Đánh dấu đã đọc hết", callback_data="adm:mra")])
    kb.append([B("⬅️ Bảng admin", callback_data="adm")])
    return text, K(kb)


def mail_view_screen(sid, flt="n", page=0):
    """Chi tiết 1 góp ý (None nếu không còn)."""
    r = db.execute(
        "SELECT s.*, u.name, u.username FROM suggestions s LEFT JOIN users u ON u.id=s.user_id WHERE s.id=?", (sid,)
    ).fetchone()
    if not r:
        return None
    uname = f" (@{esc(r['username'])})" if r["username"] else ""
    text = (
        f"📮 <b>GÓP Ý #{sid}</b>\n{LINE}\n"
        f"👤 <b>{esc(r['name'] or 'Khách')}</b>{uname}\n"
        f"🆔 <code>{r['user_id']}</code>\n"
        f"🕐 {fmt_time(r['at'])}\n{LINE}\n"
        f"{esc(r['text'])}"
    )
    if r["replied_at"]:  # góp ý đã được trả lời -> hiện lại nội dung đã gửi cho khách
        text += f"\n{LINE}\n↩️ <b>Đã trả lời</b> · {fmt_time(r['replied_at'])}\n{esc(r['reply'])}"
    url = f"https://t.me/{r['username']}" if r["username"] else f"tg://user?id={r['user_id']}"
    kb = K(
        [
            [B("✉️ Trả lời lại" if r["replied_at"] else "✉️ Trả lời", callback_data=f"adm:mr:{sid}:{flt}:{page}"), B("💬 Nhắn khách", url=url)],
            [B("🗑 Xóa", callback_data=f"adm:md:{sid}:{flt}:{page}"), B("⬅️ Hòm thư", callback_data=f"adm:mail:{flt}:{page}")],
        ]
    )
    return text, kb


def sg_reply_message(orig, reply):
    """Tin gửi cho khách khi admin trả lời góp ý (kèm nhắc lại góp ý của họ)."""
    return (
        f"📮 <b>ADMIN ĐÃ TRẢ LỜI GÓP Ý CỦA BẠN</b>\n{LINE}\n"
        f"💭 <b>Góp ý của bạn:</b>\n<i>{mail_snip(orig, 200)}</i>\n{LINE}\n"
        f"💬 <b>Phản hồi:</b>\n{esc(reply)}"
    )


def sg_reply_confirm(sid, reply, flt="n", page=0):
    """Màn xem trước + xác nhận trước khi gửi trả lời (None nếu góp ý không còn)."""
    r = db.execute(
        "SELECT s.text, s.user_id, u.name FROM suggestions s LEFT JOIN users u ON u.id=s.user_id WHERE s.id=?", (sid,)
    ).fetchone()
    if not r:
        return None
    text = (
        f"✉️ <b>XEM TRƯỚC TRẢ LỜI GÓP Ý #{sid}</b>\n{LINE}\n"
        f"👤 Gửi riêng cho: <b>{esc(r['name'] or 'Khách')}</b> · <code>{r['user_id']}</code>\n{LINE}\n"
        f"{sg_reply_message(r['text'], reply)}\n{LINE}\n"
        f"<i>Chỉ khách này nhận được tin nhắn. Xác nhận gửi?</i>"
    )
    kb = K(
        [
            [B("✅ Gửi cho khách", callback_data=f"adm:mrs:{sid}:{flt}:{page}")],
            [B("✏️ Soạn lại", callback_data=f"adm:mr:{sid}:{flt}:{page}"), B("❌ Hủy", callback_data=f"adm:mv:{sid}:{flt}:{page}")],
        ]
    )
    return text, kb


async def mail_route(q, ctx, data, uid):
    """adm:mail[:flt:page] · adm:mv:<id>[:flt:page] (mở + đánh dấu đã đọc) · adm:md:<id>[:flt:page] (xóa) · adm:mra (đọc hết)
    · adm:mr:<id>[:flt:page] (soạn trả lời) · adm:mrs:<id>[:flt:page] (xác nhận gửi — chỉ gửi cho khách đã góp ý)."""
    p = data.split(":")

    def flt_page(i):
        f = p[i] if len(p) > i and p[i] in ("n", "a") else "n"
        pg = int(p[i + 1]) if len(p) > i + 1 and p[i + 1].isdigit() else 0
        return f, pg

    if p[1] == "mail":
        await show(q, ctx, *mail_list_screen(*flt_page(2)))
        return
    if p[1] == "mra":
        n = db.execute("UPDATE suggestions SET read_at=?, read_by=? WHERE read_at IS NULL", (int(time.time()), uid)).rowcount
        await show(q, ctx, *mail_list_screen("n", 0))
        return f"~✅ Đã đánh dấu {n} góp ý là đã đọc."
    sid = int(p[2]) if len(p) > 2 and p[2].isdigit() else 0
    flt, page = flt_page(3)
    if p[1] == "md":
        n = db.execute("DELETE FROM suggestions WHERE id=?", (sid,)).rowcount
        await show(q, ctx, *mail_list_screen(flt, page))
        return f"~🗑 Đã xóa góp ý #{sid}." if n else "Góp ý này đã bị xóa trước đó."
    if p[1] == "mr":  # bấm ✉️ Trả lời -> nhập nội dung
        if not db.execute("SELECT 1 FROM suggestions WHERE id=?", (sid,)).fetchone():
            await show(q, ctx, *mail_list_screen(flt, page))
            return "Góp ý này không còn trong hòm thư."
        ctx.user_data.pop("sg_draft", None)
        await start_prompt(q, ctx, "sg_reply", f"adm:mv:{sid}:{flt}:{page}", sid=sid, flt=flt, page=page)
        return
    if p[1] == "mrs":  # xác nhận -> gửi riêng cho ĐÚNG khách đã góp ý (user_id lấy từ chính góp ý đó)
        d = ctx.user_data.pop("sg_draft", None)
        r = db.execute("SELECT * FROM suggestions WHERE id=?", (sid,)).fetchone()
        if not r:
            await show(q, ctx, *mail_list_screen(flt, page))
            return "Góp ý này không còn trong hòm thư."
        if not d or d.get("sid") != sid:
            await show(q, ctx, *mail_view_screen(sid, flt, page))
            return "Nội dung đã hết hạn, hãy bấm Trả lời để soạn lại."
        try:
            await ctx.bot.send_message(
                r["user_id"],
                sg_reply_message(r["text"], d["text"]),
                reply_markup=K([[B("📮 Góp ý thêm", callback_data="sg"), B("🏠 Trang chủ", callback_data="home")]]),
            )
        except Forbidden:  # khách đã chặn bot
            db.execute("UPDATE users SET blocked=1 WHERE id=?", (r["user_id"],))
            await show(q, ctx, *mail_view_screen(sid, flt, page))
            return "⚠️ Khách đã chặn bot nên không gửi được tin trả lời."
        except TelegramError as e:
            ctx.user_data["sg_draft"] = d  # giữ nội dung để admin bấm Xác nhận thử lại
            log.warning("Gửi trả lời góp ý #%s cho khách %s lỗi: %s", sid, r["user_id"], e)
            return "⚠️ Gửi thất bại, bạn bấm Gửi cho khách lần nữa để thử lại."
        now = int(time.time())
        db.execute(
            "UPDATE suggestions SET reply=?, replied_by=?, replied_at=?, read_at=COALESCE(read_at,?), read_by=COALESCE(read_by,?) WHERE id=?",
            (d["text"], uid, now, now, uid, sid),
        )
        await show(q, ctx, *mail_view_screen(sid, flt, page))
        return "~✅ Đã gửi trả lời riêng cho khách."
    db.execute("UPDATE suggestions SET read_at=?, read_by=? WHERE id=? AND read_at IS NULL", (int(time.time()), uid, sid))
    scr = mail_view_screen(sid, flt, page)
    if not scr:
        await show(q, ctx, *mail_list_screen(flt, page))
        return "Góp ý này không còn trong hòm thư."
    await show(q, ctx, *scr)


# ============================== QUẢN LÝ KHÁCH (quyền customers · cộng/trừ tiền + khóa: CHỈ ADMIN CHÍNH) ==============================
# Tìm khách theo ID / @username / tên · xem số dư, key còn hạn, giao dịch gần đây · cộng / trừ tiền (có bước xác nhận,
# ghi vào lịch sử số dư của khách + báo cho khách) · khóa / mở khóa tài khoản (khách bị khóa không dùng được bot, không nhận nhắc hết hạn).
CM_KINDS = {
    "t": ("🏆 NẠP NHIỀU NHẤT", "WHERE total_deposit>0", "total_deposit DESC, id"),
    "n": ("🆕 KHÁCH MỚI", "", "created DESC, id DESC"),
    "b": ("🚫 KHÁCH BỊ KHÓA", "WHERE banned=1", "id DESC"),
}
_cm_tok = {}  # mã xác nhận cộng / trừ tiền dùng 1 lần: mã -> (admin, khách, số tiền ±, hết hạn)


def cm_new_token(admin, tid, delta):
    now = time.time()
    for k in [k for k, v in _cm_tok.items() if v[3] < now]:
        _cm_tok.pop(k, None)
    tok = secrets.token_hex(4)
    _cm_tok[tok] = (admin, tid, delta, now + 600)
    return tok


def cm_search(q):
    """ID chính xác -> @username chính xác -> một phần tên / username (tối đa 8 khách)."""
    q = (q or "").strip()
    if not q:
        return []
    if re.fullmatch(r"-?\d{1,15}", q):
        r = db.execute("SELECT * FROM users WHERE id=?", (int(q),)).fetchall()
        if r:
            return r
    r = db.execute("SELECT * FROM users WHERE LOWER(username)=LOWER(?)", (q.lstrip("@"),)).fetchall()
    if r:
        return r
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    return db.execute(
        "SELECT * FROM users WHERE name LIKE ? ESCAPE '\\' OR username LIKE ? ESCAPE '\\' ORDER BY total_deposit DESC LIMIT 8",
        (like, like),
    ).fetchall()


def cm_home_screen():
    now = int(time.time())
    r = db.execute(
        "SELECT COUNT(*) n, COALESCE(SUM(balance),0) bal, COALESCE(SUM(total_deposit),0) dep, COALESCE(SUM(banned),0) bn FROM users"
    ).fetchone()
    new24 = db.execute("SELECT COUNT(*) FROM users WHERE created>?", (now - 86400,)).fetchone()[0]
    text = (
        f"👥 <b>QUẢN LÝ KHÁCH</b>\n{LINE}\n"
        f"👤 Tổng khách: <b>{r['n']}</b> · mới 24h: <b>{new24}</b>\n"
        f"💲 Tổng số dư khách đang giữ: <b>{money(r['bal'])}</b>\n"
        f"📥 Tổng khách đã nạp: <b>{money(r['dep'])}</b>\n"
        f"🚫 Đang bị khóa: <b>{r['bn']}</b>\n{LINE}\n"
        f"Chọn cách tìm khách 👇"
    )
    kb = K(
        [
            [B("🔎 Tìm khách (ID / @user / tên)", callback_data="adm:cmf")],
            [B("🏆 Nạp nhiều", callback_data="adm:cml:t:0"), B("🆕 Khách mới", callback_data="adm:cml:n:0")],
            [B("🚫 Bị khóa", callback_data="adm:cml:b:0")],
            [B("⬅️ Bảng admin", callback_data="adm")],
        ]
    )
    return text, kb


def cm_user_lines(rows):
    out, btns = [], []
    for u in rows:
        flag = "🚫 " if u["banned"] else ""
        out.append(f"{flag}👤 <b>{esc(u['name'])}</b> · <code>{u['id']}</code>\n      💲 {money(u['balance'])} · 📥 {money(u['total_deposit'])}")
        btns.append([B(f"{flag}{(u['name'] or 'Khách')[:20]} · {u['id']}", callback_data=f"adm:cmv:{u['id']}")])
    return out, btns


def cm_list_screen(kind="t", page=0):
    kind = kind if kind in CM_KINDS else "t"
    title, where, order = CM_KINDS[kind]
    n = db.execute(f"SELECT COUNT(*) FROM users {where}").fetchone()[0]
    pages = max(1, -(-n // CM_PER_PAGE))
    page = min(max(page, 0), pages - 1)
    rows = db.execute(f"SELECT * FROM users {where} ORDER BY {order} LIMIT ? OFFSET ?", (CM_PER_PAGE, page * CM_PER_PAGE)).fetchall()
    out, btns = cm_user_lines(rows)
    body = "\n".join(out) if out else "<i>Không có khách nào.</i>"
    text = f"{title}\n{LINE}\n{body}\n{LINE}\n<i>Trang {page + 1}/{pages} · {n} khách. Bấm tên để mở hồ sơ.</i>"
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(B("◀️ Trước", callback_data=f"adm:cml:{kind}:{page - 1}"))
        nav.append(B(f"{page + 1}/{pages}", callback_data=f"adm:cml:{kind}:{page}"))
        if page < pages - 1:
            nav.append(B("Sau ▶️", callback_data=f"adm:cml:{kind}:{page + 1}"))
        btns.append(nav)
    btns.append([B("⬅️ Quản lý khách", callback_data="adm:cm")])
    return text, K(btns)


def cm_found_screen(found):
    out, btns = cm_user_lines(found)
    btns.append([B("🔎 Tìm lại", callback_data="adm:cmf"), B("⬅️ Quản lý khách", callback_data="adm:cm")])
    return f"🔎 <b>KẾT QUẢ TÌM KHÁCH</b>\n{LINE}\n" + "\n".join(out) + f"\n{LINE}\n<i>Bấm tên để mở hồ sơ.</i>", K(btns)


def _left_txt(it):
    if it["act"] is True:
        return f"còn {fmt_left(it['left'])}"
    return "chưa kích hoạt" if it["act"] is False else f"{dur_lbl(it['days'], it['pkg'])} (tính từ lần dùng đầu)"


def cm_card(tid, edit=False):
    """Hồ sơ 1 khách (None nếu không có). Key còn hạn đọc từ cache — gọi refresh_keys trước để có hạn mới nhất.
    edit=True (chỉ admin chính) mới có nút cộng / trừ tiền + khóa tài khoản; admin phụ có quyền customers chỉ xem."""
    u = reload_user(tid)
    if not u:
        return None
    n_keys = db.execute("SELECT COUNT(*) FROM logs WHERE user_id=? AND kind='key'", (tid,)).fetchone()[0]
    its = sorted(key_view(tid), key=lambda x: x["left"])
    games = {g["code"]: g["name"] for g in games_all()}
    flags = ("🚫 <b>TÀI KHOẢN ĐANG BỊ KHÓA</b>\n" if u["banned"] else "") + ("📵 Khách đã chặn bot (không nhận được tin nhắn)\n" if u["blocked"] else "")
    keys_txt = "\n".join(
        f"   • {esc(games.get(it['game'], it['game']))} · {pkg_label(it['pkg'])} · {_left_txt(it)}" for it in its[:6]
    ) or "   <i>Không có key còn hạn</i>"
    logs = db.execute("SELECT * FROM logs WHERE user_id=? ORDER BY id DESC LIMIT 5", (tid,)).fetchall()
    recent = "\n".join(hist_line("log", r) for r in logs) or "<i>Chưa có giao dịch.</i>"
    uname = f" (@{esc(u['username'])})" if u["username"] else ""
    text = (
        f"👤 <b>HỒ SƠ KHÁCH</b>\n{LINE}\n{flags}"
        f"👤 <b>{esc(u['name'])}</b>{uname}\n"
        f"🆔 <code>{tid}</code>\n"
        f"📅 Tham gia: <b>{fmt_dt(u['created']) if u['created'] else '—'}</b>\n"
        f"💲 Số dư: <b>{money(u['balance'])}</b>\n"
        f"📥 Tổng nạp: <b>{money(u['total_deposit'])}</b>\n"
        f"🔑 Key đã mua: <b>{n_keys}</b> · còn hạn: <b>{len(its)}</b>\n{keys_txt}\n{LINE}\n"
        f"🧾 <b>Giao dịch gần đây</b>\n{recent}"
    )
    url = f"https://t.me/{u['username']}" if u["username"] else f"tg://user?id={tid}"
    row2 = []
    if edit and not is_admin(tid):  # không khóa admin
        row2.append(B("✅ Mở khóa" if u["banned"] else "🚫 Khóa tài khoản", callback_data=f"adm:cmb:{tid}"))
    row2.append(B("💬 Mở chat", url=url))
    rows = []
    if edit:
        rows.append([B("➕ Cộng tiền", callback_data=f"adm:cma:{tid}"), B("➖ Trừ tiền", callback_data=f"adm:cms:{tid}")])
    rows += [row2, [B("⬅️ Quản lý khách", callback_data="adm:cm")]]
    return text, K(rows)


async def cm_route(q, ctx, data, uid):
    """adm:cm · adm:cml:<t|n|b>:<trang> · adm:cmf (tìm) · adm:cmv:<id> (hồ sơ) · adm:cma|cms:<id> (nhập số tiền cộng | trừ)
    · adm:cmy:<mã> (xác nhận) · adm:cmb:<id> (khóa / mở khóa). Quyền customers đã kiểm tra ở admin_route;
    cộng / trừ tiền + khóa tài khoản (cma · cms · cmy · cmb) CHỈ admin chính."""
    p = data.split(":")
    cmd = p[1]
    if cmd in ("cma", "cms", "cmy", "cmb") and not is_main(uid):
        return "⛔ Cộng / trừ tiền và khóa tài khoản chỉ dành cho admin chính."
    if cmd == "cm":
        await show(q, ctx, *cm_home_screen())
        return
    if cmd == "cml":
        kind = p[2] if len(p) > 2 else "t"
        page = int(p[3]) if len(p) > 3 and p[3].isdigit() else 0
        await show(q, ctx, *cm_list_screen(kind, page))
        return
    if cmd == "cmf":
        await start_prompt(q, ctx, "cm_find", "adm:cm")
        return
    if cmd == "cmy":  # xác nhận cộng / trừ tiền (mã dùng 1 lần)
        v = _cm_tok.pop(p[2] if len(p) > 2 else "", None)
        if not v or v[3] < time.time() or v[0] != uid:
            await show(q, ctx, *cm_home_screen())
            return "Yêu cầu đã hết hạn hoặc đã được xử lý rồi."
        _, tid, delta, _ = v
        with tx() as c:
            ok = (
                c.execute("UPDATE users SET balance=balance+? WHERE id=?", (delta, tid)).rowcount
                if delta > 0
                else c.execute("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?", (-delta, tid, -delta)).rowcount
            )
            if ok:
                add_log(c, tid, "adj", "Admin cộng tiền" if delta > 0 else "Admin trừ tiền", str(uid), delta)
        if not ok:
            scr = cm_card(tid, True)
            await show(q, ctx, *(scr or cm_home_screen()))
            return "⚠️ Không thực hiện được (số dư khách đã thay đổi hoặc không còn khách này)."
        tu = reload_user(tid)
        try:
            await ctx.bot.send_message(
                tid,
                f"🛠 <b>SỐ DƯ ĐƯỢC ĐIỀU CHỈNH</b>\n{LINE}\n"
                f"Admin vừa {'cộng' if delta > 0 else 'trừ'} <b>{money(abs(delta))}</b> {'vào' if delta > 0 else 'khỏi'} số dư của bạn.\n"
                f"💲 Số dư hiện tại: <b>{money(tu['balance'])}</b>",
                reply_markup=back_home_kb(),
            )
        except TelegramError:
            pass  # khách đã chặn bot -> không nhắn được, tiền vẫn đã điều chỉnh
        await show(q, ctx, *cm_card(tid, True))
        return f"~✅ Đã {'cộng' if delta > 0 else 'trừ'} {money(abs(delta))}."
    tid = int(p[2]) if len(p) > 2 and re.fullmatch(r"-?\d+", p[2]) else 0
    if cmd == "cmv":
        await refresh_keys(tid, timeout=4)
        scr = cm_card(tid, is_main(uid))
        if not scr:
            await show(q, ctx, *cm_home_screen())
            return "Không tìm thấy khách này."
        await show(q, ctx, *scr)
        return
    if cmd in ("cma", "cms"):
        if not reload_user(tid):
            return "Không tìm thấy khách này."
        await start_prompt(q, ctx, "cm_add" if cmd == "cma" else "cm_sub", f"adm:cmv:{tid}", target=tid)
        return
    if cmd == "cmb":
        t = reload_user(tid)
        if not t:
            return "Không tìm thấy khách này."
        if is_admin(tid):
            return "⛔ Không thể khóa tài khoản admin."
        new = 0 if t["banned"] else 1
        db.execute("UPDATE users SET banned=? WHERE id=?", (new, tid))
        await show(q, ctx, *cm_card(tid, True))
        return "~🚫 Đã khóa tài khoản này." if new else "~✅ Đã mở khóa tài khoản này."


# ============================== XÓA TIN NHẮN THÔNG BÁO ĐÃ GỬI (quyền bcdel) ==============================
# Mỗi thông báo gửi đi, bot lưu (chat_id, message_id) của TỪNG tin vào bảng bc_msgs (+ báo lên sunviw để panel hiện nút "Xóa tin").
# Xóa được từ 2 nơi, cùng 1 kết quả (deleteMessage từng tin ở mọi khung chat khách):
#   · Trong bot : /admin → 🗑 Xóa Thông Báo (hoặc nút 🗑 hiện ngay dưới kết quả gửi) → xác nhận.
#   · Ở panel   : bấm "Xóa tin" -> sunviw đặt lệnh -> bot thấy trong catalog.bcdel -> bc_delclaim -> xóa -> bc_deldone.
BC_LIST = 6  # số thông báo hiện ở màn Xóa Thông Báo
BC_KEEP_LOCAL = 15  # bot nhớ mã tin của N thông báo gần nhất (cũ hơn bị dọn cho DB khỏi phình; panel vẫn xóa được nếu sunviw còn giữ mã tin)
BC_MSG_CHUNK = 4000  # số cặp (chat_id, message_id) báo lên sunviw mỗi lần (sunviw nhận tối đa 5000)
BC_MSG_MAX = 30000  # sunviw chỉ lưu tối đa chừng này tin / thông báo (bot vẫn lưu đủ ở DB của mình)
BC_DEL_GAP = 0.05  # giây nghỉ giữa 2 lần xóa (≈20 tin/giây, tôn trọng giới hạn Telegram)
BC_STATUS = {"sending": "📤 đang gửi", "done": "✅ đã gửi", "deleting": "⏳ đang xóa", "deleted": "🚫 đã xóa"}
_bcdel_lock = None
_bcdel_busy = set()  # id thông báo (panel) đang được bot xóa


def bc_new(text, by_name, panel_id=None):
    """Mở 1 dòng nhật ký thông báo (trạng thái 'sending') -> id."""
    return db.execute(
        "INSERT INTO broadcasts(panel_id,text,by_name,at,status) VALUES(?,?,?,?,'sending')",
        (panel_id, (text or "(chỉ có ảnh)")[:500], str(by_name or "")[:40], int(time.time())),
    ).lastrowid


def bc_store(bid, pairs):
    if bid and pairs:
        with tx() as c:
            c.executemany("INSERT OR IGNORE INTO bc_msgs(bc_id,chat_id,msg_id) VALUES(?,?,?)", [(bid, c_, m) for c_, m in pairs])


def bc_pairs(bid):
    return [(r[0], r[1]) for r in db.execute("SELECT chat_id,msg_id FROM bc_msgs WHERE bc_id=? ORDER BY chat_id, msg_id", (bid,))]


def bc_finish(bid, sent, failed):
    """Chốt thông báo (kể cả gửi dở) + dọn bớt thông báo cũ."""
    db.execute("UPDATE broadcasts SET sent=?, failed=?, status='done' WHERE id=? AND status='sending'", (sent, failed, bid))
    old = [r[0] for r in db.execute("SELECT id FROM broadcasts WHERE status IN ('done','deleted') ORDER BY id DESC LIMIT -1 OFFSET ?", (BC_KEEP_LOCAL,))]
    if old:
        with tx() as c:
            for i in old:
                c.execute("DELETE FROM bc_msgs WHERE bc_id=?", (i,))
                c.execute("DELETE FROM broadcasts WHERE id=?", (i,))


def bc_mark_deleted(bid, deleted, failed, by=None):
    db.execute(
        "UPDATE broadcasts SET status='deleted', deleted=?, del_failed=?, del_by=COALESCE(?,del_by), del_at=? WHERE id=?",
        (deleted, failed, by, int(time.time()), bid),
    )
    db.execute("DELETE FROM bc_msgs WHERE bc_id=?", (bid,))  # đã xóa xong -> giải phóng chỗ


async def bc_report_msgs(panel_id, pairs, skip=0):
    """Báo mã tin lên sunviw theo lô (op bc_msgs) để panel hiện nút 'Xóa tin'. skip = số cặp đầu đã gửi kèm lệnh khác."""
    pairs = pairs[skip:BC_MSG_MAX]
    for i in range(0, len(pairs), BC_MSG_CHUNK):
        await report_broadcast("bc_msgs", {"id": panel_id, "msgs": [[c, m] for c, m in pairs[i : i + BC_MSG_CHUNK]]})


async def bc_delete_msgs(bot, pairs, progress=None):
    """Xóa lần lượt các tin (chat_id, message_id) -> (đã xóa, lỗi). Tin đã biến mất sẵn (khách tự xóa) tính là đã xóa."""
    deleted = failed = 0
    for i, (chat, mid) in enumerate(pairs):
        for attempt in (1, 2, 3):
            try:
                await bot.delete_message(chat, mid)
                deleted += 1
            except RetryAfter as e:
                if attempt < 3:
                    await asyncio.sleep(_retry_secs(e) + 1)
                    continue
                failed += 1
            except BadRequest as e:
                if "not found" in str(e).lower():
                    deleted += 1  # tin đã không còn -> mục tiêu đã đạt
                else:
                    failed += 1  # vd quá cũ không xóa được
            except TelegramError:
                failed += 1  # vd khách đã chặn bot
            break
        await asyncio.sleep(BC_DEL_GAP)
        if progress and (i + 1) % 50 == 0:
            await progress(i + 1, len(pairs))
    return deleted, failed


async def panel_delete(app, it):
    """Lệnh XÓA từ panel sunviw: nhận việc (claim 1 lần) -> xóa -> báo kết quả. Dùng mã tin sunviw giữ + mã tin bot tự lưu."""
    global _bcdel_lock
    bid = it["id"]
    if bid in _bcdel_busy:
        return
    _bcdel_busy.add(bid)
    try:
        try:
            r = await api.call("bc_delclaim", {"id": bid})
        except ApiDown:
            return  # lần đồng bộ sau thử lại
        if not r.get("ok"):
            return  # đã có người nhận / bị hủy
        pairs = set()
        for x in r.get("msgs") or []:
            try:
                pairs.add((int(x[0]), int(x[1])))
            except (TypeError, ValueError, IndexError):
                continue
        loc = db.execute("SELECT id FROM broadcasts WHERE panel_id=?", (bid,)).fetchone()
        if loc:
            db.execute("UPDATE broadcasts SET status='deleting', del_at=? WHERE id=?", (int(time.time()), loc["id"]))
            pairs |= set(bc_pairs(loc["id"]))
        if _bcdel_lock is None:
            _bcdel_lock = asyncio.Lock()
        async with _bcdel_lock:
            deleted, failed = await bc_delete_msgs(app.bot, sorted(pairs))
        if loc:
            bc_mark_deleted(loc["id"], deleted, failed)
        await report_broadcast("bc_deldone", {"id": bid, "deleted": deleted, "failed": failed})
        for aid in ADMIN_IDS[:1]:
            try:
                await app.bot.send_message(aid, f"🗑 Đã xóa thông báo theo lệnh từ panel: <b>{deleted}</b> tin (lỗi {failed}).")
            except TelegramError:
                pass
    finally:
        _bcdel_busy.discard(bid)


def bc_list_screen():
    rows = db.execute(
        "SELECT b.*, (SELECT COUNT(*) FROM bc_msgs m WHERE m.bc_id=b.id) nm FROM broadcasts b ORDER BY b.id DESC LIMIT ?", (BC_LIST,)
    ).fetchall()
    out, btns = [], []
    for b in rows:
        tail = f"🗑 đã xóa <b>{b['deleted']}</b> tin" + (f" · ⚠️ lỗi {b['del_failed']}" if b["del_failed"] else "") if b["status"] == "deleted" else f"💬 <b>{b['nm']}</b> tin"
        out.append(
            f"{BC_STATUS.get(b['status'], b['status'])} <code>#{b['id']}</code> · {fmt_time(b['at'])} · {esc(b['by_name'] or '?')}\n"
            f"      {mail_snip(b['text'], 50)}\n      📨 {b['sent']} khách · {tail}"
        )
        if b["status"] == "done" and b["nm"]:
            btns.append(B(f"🗑 Xóa #{b['id']}", callback_data=f"adm:bcv:{b['id']}"))
    body = "\n".join(out) if out else "<i>Chưa có thông báo nào được gửi từ bot (thông báo gửi trước khi cập nhật không có mã tin để xóa).</i>"
    text = (
        f"🗑 <b>XÓA THÔNG BÁO ĐÃ GỬI</b>\n{LINE}\n{body}\n{LINE}\n"
        f"<i>Hiện {BC_LIST} thông báo gần nhất. Xóa = bot thu hồi tin khỏi chat của từng khách, không hoàn tác được.</i>"
    )
    kb = [btns[i : i + 2] for i in range(0, len(btns), 2)]
    kb.append([B("⬅️ Bảng admin", callback_data="adm")])
    return text, K(kb)


def bc_confirm_del_screen(bid):
    b = db.execute("SELECT * FROM broadcasts WHERE id=?", (bid,)).fetchone()
    if not b:
        return None
    nm = db.execute("SELECT COUNT(*) FROM bc_msgs WHERE bc_id=?", (bid,)).fetchone()[0]
    if b["status"] != "done" or not nm:
        return None
    text = (
        f"🗑 <b>XÓA THÔNG BÁO #{bid}</b>\n{LINE}\n"
        f"🕒 {fmt_time(b['at'])} · {esc(b['by_name'] or '?')}\n{mail_snip(b['text'], 120)}\n{LINE}\n"
        f"Bot sẽ xóa <b>{nm}</b> tin nhắn này khỏi chat của khách (đã gửi tới <b>{b['sent']}</b> khách).\n"
        f"⚠️ <b>Không hoàn tác được.</b> Xác nhận?"
    )
    return text, K([[B("✅ Xóa hết", callback_data=f"adm:bcd:{bid}")], [B("⬅️ Quay lại", callback_data="adm:bcl")]])


async def run_bot_delete(bot, chat, mid, bid, uid):
    """Xóa 1 thông báo do admin bấm trong bot (nền) -> báo tiến độ -> báo sunviw (nếu thông báo có trên panel)."""
    global _bcdel_lock
    pairs = bc_pairs(bid)

    async def progress(done, total):
        await edit_or_send(bot, chat, mid, f"🗑 <b>Đang xóa...</b> {done}/{total}", None)

    if _bcdel_lock is None:
        _bcdel_lock = asyncio.Lock()
    try:
        async with _bcdel_lock:
            deleted, failed = await bc_delete_msgs(bot, pairs, progress)
    except BaseException:
        db.execute("UPDATE broadcasts SET status='done' WHERE id=? AND status='deleting'", (bid,))  # bị ngắt -> cho phép bấm xóa lại
        raise
    bc_mark_deleted(bid, deleted, failed, uid)
    await edit_or_send(
        bot, chat, mid,
        f"✅ <b>ĐÃ XÓA THÔNG BÁO #{bid}</b>\n{LINE}\n🗑 Đã xóa: <b>{deleted}</b> tin\n⚠️ Không xóa được: <b>{failed}</b>"
        + ("\n<i>(khách đã chặn bot hoặc tin quá cũ Telegram không cho xóa)</i>" if failed else ""),
        K([[B("🗑 Xóa thông báo khác", callback_data="adm:bcl")], [B("🛠 Bảng admin", callback_data="adm")]]),
    )
    b = db.execute("SELECT panel_id FROM broadcasts WHERE id=?", (bid,)).fetchone()
    if b and b["panel_id"]:  # panel đang hiện thông báo này -> đổi sang "Đã xóa"
        await report_broadcast("bc_deldone", {"id": b["panel_id"], "deleted": deleted, "failed": failed, "by": f"bot · {uid}"})


async def bcdel_route(q, ctx, data, uid):
    """adm:bcl (danh sách) · adm:bcv:<id> (xác nhận) · adm:bcd:<id> (xóa). Quyền bcdel đã kiểm tra ở admin_route."""
    p = data.split(":")
    if p[1] == "bcl":
        await show(q, ctx, *bc_list_screen())
        return
    bid = int(p[2]) if len(p) > 2 and p[2].isdigit() else 0
    if p[1] == "bcv":
        scr = bc_confirm_del_screen(bid)
        if not scr:
            await show(q, ctx, *bc_list_screen())
            return "Thông báo này không còn xóa được (đã xóa, đang xóa hoặc không có mã tin)."
        await show(q, ctx, *scr)
        return
    if p[1] == "bcd":
        n = db.execute("UPDATE broadcasts SET status='deleting', del_by=?, del_at=? WHERE id=? AND status='done'", (uid, int(time.time()), bid)).rowcount
        if not n:
            await show(q, ctx, *bc_list_screen())
            return "Thông báo này đang được xóa hoặc đã xóa rồi."
        await show(q, ctx, f"🗑 <b>Đang xóa thông báo #{bid}...</b>\n{LINE}\nBạn có thể làm việc khác, bot sẽ báo khi xong.")
        bg(run_bot_delete(ctx.bot, q.message.chat_id, q.message.message_id, bid, uid))


# ============================== LỊCH SỬ GIAO DỊCH TOÀN BOT (quyền txhistory) ==============================
# Hiện lịch sử NẠP TIỀN + MUA KEY của TẤT CẢ khách (đọc từ bảng logs), mới nhất lên đầu. Lọc theo loại / khoảng thời gian, phân trang.
# Callback: adm:txh:<loại a|d|k>:<ngày 1|7|30|0>:<trang>   (1 = hôm nay · 0 = toàn bộ thời gian)
TH_PER_PAGE = 8
TH_FLT = {
    "a": ("📋 Tất cả", "l.kind IN ('deposit','key')"),
    "d": ("💰 Nạp tiền", "l.kind='deposit'"),
    "k": ("🔑 Mua key", "l.kind='key'"),
}
TH_RANGE = {1: "Hôm nay", 7: "7 ngày", 30: "30 ngày", 0: "Toàn bộ"}


def th_since(rng):
    """Mốc thời gian bắt đầu (giây). 1 = 00:00 hôm nay theo giờ VN · 7 / 30 = N ngày gần nhất · 0 = từ đầu."""
    if rng == 0:
        return 0
    if rng == 1:
        return int(datetime.now(VN).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    return int(time.time()) - rng * 86400


def th_line(r):
    name = (r["name"] or "Khách")[:30]
    who = f"<b>{esc(name)}</b>" + (f" @{esc(r['username'])}" if r["username"] else "") + f" · <code>{r['user_id']}</code>"
    t = fmt_time(r["at"] or 0)
    if r["kind"] == "deposit":
        bonus = int(r["extra"]) if (r["extra"] or "").isdigit() else 0
        note = f" <i>(gồm {money(bonus)} ưu đãi)</i>" if bonus else ""
        return f"💰 <b>{t}</b> · {who}\n      Nạp tiền <b>+{money(r['amount'])}</b>{note} · <i>{esc(r['detail'])}</i>"
    if r["amount"] < 0:
        head = f"Mua key <b>{esc(r['detail'])}</b> <b>-{money(-r['amount'])}</b>"
    else:
        head = f"Nhận key <b>{esc(r['detail'])}</b> <b>0đ</b>"
    return f"🔑 <b>{t}</b> · {who}\n      {head}\n      <code>{esc(r['extra'])}</code>"


def th_screen(flt="a", rng=1, page=0):
    flt = flt if flt in TH_FLT else "a"
    rng = rng if rng in TH_RANGE else 1
    label, cond = TH_FLT[flt]
    since = th_since(rng)
    st = db.execute(
        "SELECT COUNT(*) n, "
        "COALESCE(SUM(CASE WHEN l.kind='deposit' THEN 1 END),0) n_dep, "
        "COALESCE(SUM(CASE WHEN l.kind='deposit' THEN l.amount END),0) s_dep, "
        "COALESCE(SUM(CASE WHEN l.kind='key' THEN 1 END),0) n_key, "
        "COALESCE(SUM(CASE WHEN l.kind='key' THEN -l.amount END),0) s_key "
        f"FROM logs l WHERE {cond} AND l.at>=?",
        (since,),
    ).fetchone()
    n = st["n"]
    pages = max(1, -(-n // TH_PER_PAGE))
    page = min(max(page, 0), pages - 1)
    rows = db.execute(
        "SELECT l.*, u.name, u.username FROM logs l LEFT JOIN users u ON u.id=l.user_id "
        f"WHERE {cond} AND l.at>=? ORDER BY l.at DESC, l.id DESC LIMIT ? OFFSET ?",
        (since, TH_PER_PAGE, page * TH_PER_PAGE),
    ).fetchall()
    body = "\n".join(th_line(r) for r in rows) if rows else "<i>Chưa có giao dịch nào trong khoảng này.</i>"
    stats = []
    if flt in ("a", "d"):
        stats.append(f"💰 Nạp: <b>{st['n_dep']}</b> lần · <b>+{money(st['s_dep'])}</b>")
    if flt in ("a", "k"):
        stats.append(f"🔑 Key: <b>{st['n_key']}</b> lượt · <b>{money(st['s_key'])}</b>")
    text = (
        f"📜 <b>LỊCH SỬ GIAO DỊCH TOÀN BOT</b>\n{LINE}\n"
        f"🔎 Đang xem: <b>{label}</b> · <b>{TH_RANGE[rng]}</b>\n"
        + "\n".join(stats)
        + f"\n{LINE}\n{body}\n{LINE}\n"
        f"<i>Trang {page + 1}/{pages} · {n} giao dịch. Tiền nạp đã gồm ưu đãi tặng thêm (nếu có).</i>"
    )
    kb = [
        [B(("• " if flt == f else "") + TH_FLT[f][0], callback_data=f"adm:txh:{f}:{rng}:0") for f in TH_FLT],
        [B(("• " if rng == d else "") + TH_RANGE[d], callback_data=f"adm:txh:{flt}:{d}:0") for d in TH_RANGE],
    ]
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(B("◀️ Mới hơn", callback_data=f"adm:txh:{flt}:{rng}:{page - 1}"))
        nav.append(B(f"{page + 1}/{pages}", callback_data=f"adm:txh:{flt}:{rng}:{page}"))
        if page < pages - 1:
            nav.append(B("Cũ hơn ▶️", callback_data=f"adm:txh:{flt}:{rng}:{page + 1}"))
        kb.append(nav)
    kb.append([B("⬅️ Bảng admin", callback_data="adm")])
    return text, K(kb)


async def th_route(q, ctx, data, uid):
    """adm:txh:<loại>:<ngày>:<trang>. Quyền txhistory đã kiểm tra ở admin_route."""
    p = data.split(":")
    flt = p[2] if len(p) > 2 else "a"
    rng = int(p[3]) if len(p) > 3 and p[3].isdigit() else 1
    page = int(p[4]) if len(p) > 4 and p[4].isdigit() else 0
    await show(q, ctx, *th_screen(flt, rng, page))


async def admin_route(q, ctx, data, uid):
    chat = q.message.chat_id
    if data == "adm":
        ctx.user_data.pop("wiz", None)
        await bc_drop(ctx)  # hủy thông báo đang soạn + xóa ảnh xem trước (nếu có)
        await show(q, ctx, *admin_panel(uid))
        return
    back = K([[B("⬅️ Bảng admin", callback_data="adm")]])
    if data == "adm:pending":
        if not (has_perm(uid, "deposit") or has_perm(uid, "feedback")):
            return "⛔ Bạn chưa được cấp quyền duyệt đơn / feedback."
        await send_pending(ctx.bot, chat, uid)
        return
    if data == "adm:stock":
        await show(q, ctx, stock_text(is_main(uid)), back)
        return
    if data == "adm:help":
        await show(q, ctx, admin_help(uid), back)
        return
    if data.startswith("adm:sh"):  # Share Tool: chỉ admin chính
        if not is_main(uid):
            return "⛔ Chỉ admin chính được quản lý Share Tool."
        return await tool_admin_route(q, ctx, data, uid)
    if data.startswith(("adm:mail", "adm:mv:", "adm:md:", "adm:mra", "adm:mr:", "adm:mrs:")):  # hòm thư góp ý: quyền "mail"
        if not has_perm(uid, "mail"):
            return "⛔ Bạn chưa được cấp quyền Hòm thư góp ý."
        return await mail_route(q, ctx, data, uid)
    if data.startswith("adm:cm"):  # quản lý khách: quyền "customers" (cộng / trừ tiền + khóa vẫn chỉ admin chính, chặn trong cm_route)
        if not has_perm(uid, "customers"):
            return "⛔ Bạn chưa được cấp quyền Quản lý khách."
        return await cm_route(q, ctx, data, uid)
    if data.startswith("adm:txh"):  # lịch sử giao dịch toàn bot: quyền "txhistory"
        if not has_perm(uid, "txhistory"):
            return "⛔ Bạn chưa được cấp quyền xem lịch sử giao dịch."
        return await th_route(q, ctx, data, uid)
    if data.startswith(("adm:bcl", "adm:bcv:", "adm:bcd:")):  # xóa tin nhắn thông báo đã gửi: quyền "bcdel"
        if not has_perm(uid, "bcdel"):
            return "⛔ Bạn chưa được cấp quyền xóa tin nhắn thông báo."
        return await bcdel_route(q, ctx, data, uid)
    if data.startswith("aw:"):  # wizard: quyền kiểm tra theo loại (promo / gift) trong wiz_route
        return await wiz_route(q, ctx, data, uid)
    if data in ("adm:promos",) or data.startswith(("adm:pt:", "adm:pd:")):
        if not has_perm(uid, "promo"):
            return "⛔ Bạn chưa được cấp quyền tạo / sửa ưu đãi."
        if data.startswith(("adm:pt:", "adm:pd:")):
            pid = int(data.split(":")[2])
            if data.startswith("adm:pd:"):
                db.execute("DELETE FROM promos WHERE id=?", (pid,))
            else:
                db.execute("UPDATE promos SET active=1-active WHERE id=?", (pid,))
        await show(q, ctx, *promo_list_screen())
        return
    if data == "adm:gifts" or data.startswith("adm:gd:"):
        if not has_perm(uid, "gift"):
            return "⛔ Bạn chưa được cấp quyền tạo / xóa gifcode."
        if data.startswith("adm:gd:"):
            code = data[7:]
            db.execute("DELETE FROM giftcodes WHERE code=?", (code,))
            db.execute("DELETE FROM giftcode_uses WHERE code=?", (code,))
            _gift_dirty.add(code)  # mã đã đăng lên box thì sửa lại tin cho khớp
        await show(q, ctx, *gift_list_screen())
        return
    if data.startswith(("adm:gbx:", "adm:gbd:", "adm:gbp:", "adm:gbq:")):  # lô gifcode hàng loạt: xem mã còn lượt / đăng lên box / xóa cả lô
        if not has_perm(uid, "gift"):
            return "⛔ Bạn chưa được cấp quyền tạo / xóa gifcode."
        batch = data[8:]
        if not re.fullmatch(r"[0-9A-F]{6}", batch):
            return
        if data.startswith("adm:gbd:"):
            codes = [r["code"] for r in db.execute("SELECT code FROM giftcodes WHERE batch=?", (batch,))]
            with tx() as c:
                for code in codes:
                    c.execute("DELETE FROM giftcode_uses WHERE code=?", (code,))
                c.execute("DELETE FROM giftcodes WHERE batch=?", (batch,))
            _gift_dirty.update(codes)  # lô đã đăng lên box thì sửa lại tin cho khớp
            await show(q, ctx, *gift_list_screen())
            return f"~🗑 Đã xóa lô #{batch} ({len(codes)} mã)"
        rows = db.execute("SELECT * FROM giftcodes WHERE batch=? AND used_count<max_uses ORDER BY created, rowid", (batch,)).fetchall()
        if not rows:
            return "Lô này không còn mã nào còn lượt."
        codes, gft, uses = [r["code"] for r in rows], rows[0], rows[0]["max_uses"]
        if data.startswith(("adm:gbp:", "adm:gbq:")):  # đăng CẢ LÔ (chỉ các mã còn lượt) lên box
            ok, total = await post_gift_box(ctx.bot, codes, gft, uses, await bot_username(ctx.bot))  # tin trên box tự cập nhật khi có người nhập
            if ok and ok == total:
                if data.startswith("adm:gbq:"):  # bấm từ tin vừa tạo lô: bỏ nút đăng để khỏi bấm nhầm đăng lần 2
                    try:
                        await q.edit_message_reply_markup(gift_batch_kb(batch, posted=True))
                    except TelegramError:
                        pass
                return f"~📢 Đã đăng cả lô ({len(codes)} mã) lên box"
            return gift_box_note(ok, total)
        await send_gift_batch(ctx.bot, chat, batch, codes, gft, uses)
        return f"~📋 Đã gửi {len(codes)} mã còn lượt"


# ============================== LỆNH ==============================


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.pop("await", None)
    tool_drop(ctx, update.effective_user.id)
    u = get_user(update.effective_user)
    await safe_delete(update.message)
    if u["banned"] and not is_admin(u["id"]):  # tài khoản bị admin chính khóa
        url = cskh_url()
        await ctx.bot.send_message(
            update.effective_chat.id,
            f"⛔ <b>Tài khoản của bạn đã bị khóa.</b>\nVui lòng liên hệ CSKH để được hỗ trợ.",
            reply_markup=K([[B("🎧 CSKH", url=url)]]) if url else None,
        )
        return
    await refresh_keys(u["id"], timeout=3)
    text, kb = home_screen(u)
    await ctx.bot.send_message(update.effective_chat.id, text, reply_markup=kb)


def admin_help(uid):
    perms = perms_of(uid)
    out = [f"🛠 <b>LỆNH ADMIN</b> · {role_text(uid)}\n{LINE}\n<i>Phần lớn thao tác đã có nút trong /admin. Lệnh gõ tay dành cho thao tác nhanh:</i>\n"]
    out.append("<code>/admin</code>  mở bảng admin (nút bấm)")
    if "gift" in perms:
        out.append(
            "<code>/gifcode dep 10 [lượt] [MÃ]</code>\n   nạp tặng thêm 10% giá trị đơn\n"
            "<code>/gifcode keypct 20 [lượt] [MÃ]</code>\n   giảm 20% giá key\n"
            "<code>/gifcode keyflat 5000 [lượt] [MÃ]</code>\n   giảm 5.000đ giá key\n"
            "<code>/gifcode money 50000 [lượt] [MÃ]</code>\n   tặng tiền vào số dư\n"
            "<code>/gifcode key lc79 30d [lượt] [MÃ]</code>\n   tặng 1 key (game · gói: 1d 3d 7d 30d 60d 90d) — key do sunviw sinh\n"
            "<code>/gifcode key lc79 6h [lượt] [MÃ]</code>\n   tặng 1 key theo GIỜ (1h – 720h)\n"
            "<code>/gifcode key lc79 6h 1 x50</code>\n   tạo HÀNG LOẠT 50 mã ngẫu nhiên (xN, tối đa 500) — thêm box cuối lệnh để đăng cả lô lên box\n"
            "<i>Thêm <code>box</code> ở CUỐI lệnh để đăng gifcode (hoặc cả lô) lên box, vd: <code>/gifcode money 50000 10 box</code></i>"
        )
    out.append("<code>/game</code> | <code>/stock</code>  xem trạng thái từng game (online / OFF bàn nào) &amp; giá gói")
    if "promo" in perms:
        out.append(
            "<code>/promo</code>  xem danh sách ưu đãi\n"
            "<code>/promo keypct 20 [game=lc79] [goi=30d] [han=2d]</code>\n   giảm 20% giá key\n"
            "<code>/promo keyflat 5000 [game=sun] [goi=7d] [han=2d]</code>\n   giảm 5.000đ mỗi key\n"
            "<code>/promo dep 10 [min=50k] [han=7d]</code>\n   nạp tặng thêm 10% giá trị nạp\n"
            "<code>/promo off 3</code> | <code>/promo on 3</code> | <code>/promo del 3</code>\n   tắt / bật / xóa ưu đãi số 3"
        )
    else:
        out.append("<code>/promo</code>  xem danh sách ưu đãi")
    if perms & {"deposit", "feedback"}:
        out.append("<code>/pending</code>  xem đơn nạp &amp; feedback đang chờ duyệt")
    extra = [
        (p, t) for p, t in (
            ("customers", "👥 <b>Quản lý khách</b> (tìm · xem hồ sơ" + (" · cộng / trừ tiền · khóa" if is_main(uid) else "") + ")"),
            ("mail", "📮 <b>Hòm thư góp ý</b> (đọc &amp; ✉️ trả lời riêng từng khách)"),
            ("txhistory", "📜 <b>Lịch sử giao dịch</b> (nạp tiền + mua key của toàn bộ khách)"),
            ("bcdel", "🗑 <b>Xóa thông báo</b> đã gửi khỏi chat của mọi khách"),
        ) if p in perms
    ]
    if extra:
        out.append("\n".join(t for _, t in extra) + "\n<i>Mở bằng <code>/admin</code> → nút tương ứng.</i>")
    if "broadcast" in perms:
        out.append(
            "<code>/broadcast Nội dung</code>  gửi thông báo tới TẤT CẢ khách (có xem trước + xác nhận; chọn <b>✅📢</b> để vừa gửi toàn bot vừa đăng lên box)\n"
            f"   📸 Muốn kèm ảnh (tối đa {FB_PHOTOS_MAX}): bấm nút <b>Thông Báo Toàn Bot</b> hoặc gõ <code>/broadcast</code> rồi gửi ảnh"
        )
    if is_main(uid):
        out.append("📤 <b>Share Tool</b> (gửi file .html + đặt tên, bot chạy tool cho khách dùng ngay trong bot)\n<i>Mở bằng <code>/admin</code> → 📤 Share Tool.</i>")
    out.append("<code>/id</code>  xem ID của bạn / ID của chat (gõ trong box để lấy ID box)")
    out.append(
        f"{LINE}\n<i>Game, giá gói, link game, CSKH, box... chỉnh ở <b>panel sunviw → tab Bot Tele</b>. "
        "Quyền của admin phụ do admin chính tích trong chi tiết key admin phụ.</i>"
    )
    return "\n".join(out)


def admin_only(fn):
    async def wrapper(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not update.effective_user or not is_admin(update.effective_user.id):
            return
        await fn(update, ctx)

    return wrapper


def perm_only(perm, fn):
    """Lệnh chỉ dành cho admin CÓ QUYỀN `perm` (người không có quyền: im lặng nếu không phải admin, báo rõ nếu là admin thiếu quyền)."""

    async def wrapper(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        uid = update.effective_user.id if update.effective_user else 0
        if not is_admin(uid):
            return
        if not has_perm(uid, perm):
            await update.message.reply_text(f"⛔ Bạn chưa được cấp quyền <b>{PERM_NAME[perm]}</b>. Nhờ admin chính tích thêm ở panel.")
            return
        await fn(update, ctx)

    return wrapper


@admin_only
async def cmd_admin(update, ctx):
    ctx.user_data.pop("wiz", None)
    ctx.user_data.pop("await", None)
    tool_drop(ctx, update.effective_user.id)
    text, kb = admin_panel(update.effective_user.id)
    await update.message.reply_text(text, reply_markup=kb)


async def cmd_gifcode(update, ctx):
    uid = update.effective_user.id
    a = list(ctx.args or [])
    to_box = bool(a) and a[-1].lower() == "box"  # từ khóa "box" ở cuối lệnh = đăng gifcode lên box (mã gifcode tối thiểu 4 ký tự nên không trùng)
    if to_box:
        a = a[:-1]
    cnt = 1  # xN ở bất kỳ vị trí sau tham số đầu = tạo HÀNG LOẠT N mã ngẫu nhiên
    for i, t in enumerate(a[1:], 1):
        mx = re.fullmatch(r"[xX]([0-9]{1,4})", t)
        if mx:
            cnt = int(mx.group(1))
            a = a[:i] + a[i + 1 :]
            break
    try:
        if not 1 <= cnt <= GIFT_BULK_MAX:
            raise ValueError
        kind = GIFT_KINDS[a[0].lower()]
        game = pkg = None
        value = 0
        if kind == "key":
            game, pkg, rest = a[1].lower(), a[2].lower(), a[3:]
            hrs = pkg_hours(pkg)
            if hrs:  # key tặng theo GIỜ (vd 6h)
                if hrs > GIFT_HOURS_MAX:
                    await update.message.reply_text(f"❌ Tối đa {GIFT_HOURS_MAX} giờ / key. Muốn dài hơn dùng gói ngày (vd 30d).")
                    return
                ok_pkg = db.execute("SELECT 1 FROM games WHERE code=? AND api=1", (game,)).fetchone()
            else:
                ok_pkg = db.execute(
                    "SELECT 1 FROM packages p JOIN games g ON g.code=p.game AND g.api=1 WHERE p.game=? AND p.code=?", (game, pkg)
                ).fetchone()
            if not ok_pkg:
                await update.message.reply_text("❌ Game / gói không tồn tại. Xem /game")
                return
        else:
            value = parse_value(kind, a[1])
            if value is None:
                raise ValueError
            rest = a[2:]
        uses = int(rest[0]) if rest else 1
        code = rest[1].upper() if len(rest) > 1 else gen_code()
        if uses < 1 or not re.fullmatch(r"[A-Z0-9_-]{4,20}", code) or (cnt > 1 and len(rest) > 1):
            raise ValueError
    except (KeyError, IndexError, ValueError):
        await update.message.reply_text(GIFT_USAGE)
        return
    if cnt > 1:  # hàng loạt: mã ngẫu nhiên, gửi danh sách mã; có "box" cuối lệnh = đăng luôn cả lô, không thì kèm nút đăng
        batch, codes = create_gift_batch(uid, kind, value, game, pkg, uses, cnt)
        gft = {"kind": kind, "amount": value, "game": game, "pkg_code": pkg}
        await send_gift_batch(ctx.bot, update.effective_chat.id, batch, codes, gft, uses, gift_batch_kb(batch, posted=to_box))
        if to_box:
            ok, total = await post_gift_box(ctx.bot, codes, gft, uses, await bot_username(ctx.bot))  # tin trên box tự cập nhật khi có người nhập
            await update.message.reply_text(gift_box_note(ok, total))
        return
    g = create_gift(uid, kind, value, game, pkg, uses, code)
    if not g:
        await update.message.reply_text("❌ Mã này đã tồn tại, chọn mã khác.")
        return
    if to_box:
        ok, total = await post_gift_box(ctx.bot, [g["code"]], g, g["max_uses"], await bot_username(ctx.bot))
        posted = ok == total
        note = "\n📢 Đã đăng gifcode lên box (tự cập nhật khi có người nhập)." if posted else "\n⚠️ Chưa đăng được lên box (chưa cấu hình FEEDBACK_CHAT_ID / NOTIFY_CHAT_ID, hoặc bot chưa có quyền gửi tin)."
    else:
        note = "\n🔒 Không đăng lên box (thêm <code>box</code> cuối lệnh nếu muốn đăng)."
    await update.message.reply_text(
        f"🎁 <b>ĐÃ TẠO GIFCODE</b>\n{LINE}\nMã: <code>{esc(code)}</code>\n"
        f"Phần thưởng: {gift_reward_text(g)}\nSố lượng nhập: <b>{uses}</b> lượt{note}"
    )


@admin_only
async def cmd_moved(update, ctx):
    await update.message.reply_text(
        "ℹ️ Key, giá gói, game và link game giờ do <b>sunviw</b> quản lý.\n"
        "Admin chính chỉnh ở <b>panel sunviw → tab Bot Tele</b> (giá gốc, link game, bật/tắt bán).\n"
        "Xem trạng thái game: /game"
    )


def stock_text(detail=False):
    rows = games_all()
    out = []
    for g in rows:
        pk = db.execute("SELECT * FROM packages WHERE game=? ORDER BY price", (g["code"],)).fetchall()
        if not g["sell"]:
            st = "⚪ tắt bán (panel)"
        elif g["offt"]:
            st = "🔴 OFF — ẩn khỏi Mua Key"
        elif not pk:
            st = "⚪ chưa có giá gói"
        else:
            st = "🟢 Online"
        out.append(f"\n<b>{esc(g['name'])}</b> (<code>{g['code']}</code>) — {st}")
        if g["offt"]:
            out.append(f"   ⛔ Bàn đang OFF: {esc(g['offt'])}")
        if pk:
            out.append("   " + " · ".join(f"{pkg_label(p['code'])} {money(p['price'])}" for p in pk))
        if detail and g["link"]:
            out.append(f"   🔗 {esc(g['link'])}")
    n_pur = db.execute("SELECT COUNT(*) FROM purchases WHERE status='pending'").fetchone()[0]
    tail = f"\n\n🔌 Kết nối sunviw: " + ("✅ ổn" if api_fresh() else f"❌ mất liên lạc ({esc(SYNC['err'] or 'chưa đồng bộ')})")
    if n_pur:
        tail += f"\n⏳ Đơn key đang chờ: <b>{n_pur}</b>"
    return f"🎮 <b>TRẠNG THÁI GAME</b>\n{LINE}" + ("".join("\n" + x for x in out) if out else "\nChưa lấy được danh mục từ sunviw.") + tail


@admin_only
async def cmd_stock(update, ctx):
    await update.message.reply_text(stock_text(is_main(update.effective_user.id)))


async def send_pending(bot, chat_id, uid):
    rows = db.execute("SELECT * FROM orders WHERE status='pending' ORDER BY id").fetchall() if has_perm(uid, "deposit") else []
    fbs = db.execute("SELECT * FROM feedback WHERE status='pending' ORDER BY id").fetchall() if has_perm(uid, "feedback") else []
    if not rows and not fbs:
        await bot.send_message(chat_id, "✅ Không có đơn nạp / feedback nào đang chờ.")
        return
    for o in rows:
        m = await bot.send_message(chat_id, order_card(o), reply_markup=order_kb(o["id"]))
        db.execute("INSERT OR IGNORE INTO order_msgs(order_id,chat_id,msg_id) VALUES(?,?,?)", (o["id"], chat_id, m.message_id))
    for fb in fbs:
        await send_fb_media(bot, chat_id, fb, fb_card(fb), fb_kb(fb["id"]))


@admin_only
async def cmd_pending(update, ctx):
    uid = update.effective_user.id
    if not (has_perm(uid, "deposit") or has_perm(uid, "feedback")):
        await update.message.reply_text("⛔ Bạn chưa được cấp quyền duyệt đơn nạp / feedback.")
        return
    await send_pending(ctx.bot, update.effective_chat.id, uid)


async def cmd_broadcast(update, ctx):
    uid = update.effective_user.id
    text = (update.message.text or "").partition(" ")[2].strip()
    if not text:
        await bc_drop(ctx)
        msg = await update.message.reply_text(PROMPTS["bc"], reply_markup=K([[B("⬅️ Quay lại", callback_data="adm")]]))
        ctx.user_data["await"] = {"type": "bc", "chat": msg.chat_id, "msg": msg.message_id, "back": None}
        return
    if len(text) > BC_MAX:
        await update.message.reply_text(f"⚠️ Quá dài ({len(text)}/{BC_MAX} ký tự). Hãy rút gọn.")
        return
    await bc_drop(ctx)
    d = {"text": text, "photos": [], "msgs": [], "chat": update.effective_chat.id}
    ctx.user_data["bc_draft"] = d
    t, kb = bc_confirm(d)
    await update.message.reply_text(t, reply_markup=kb)


PROMO_USAGE = (
    "<b>Cú pháp</b> (phần trong [ ] là tùy chọn, bỏ trống = áp dụng tất cả / không hết hạn):\n"
    "<code>/promo keypct 20 [game=lc79] [goi=30d] [han=2d]</code>  giảm 20% giá key\n"
    "<code>/promo keyflat 5000 [game=sun] [goi=7d] [han=2d]</code>  giảm 5.000đ mỗi key\n"
    "<code>/promo dep 10 [min=50k] [han=7d]</code>  nạp tặng thêm 10%\n"
    "<code>/promo off 3</code> | <code>on 3</code> | <code>del 3</code>\n"
    "<i>han = 30m / 12h / 7d.  Nhiều ưu đãi trùng nhau: khách được mức có lợi nhất (không cộng dồn).\n"
    "Tạo xong bot tự đăng thông báo (kèm số ngày áp dụng) lên box.</i>"
)


def parse_promo_args(a):
    """['keypct','20','game=g1','han=2d'] -> (kind, value, game, pkg, min_amount, secs). Sai cú pháp -> ValueError."""
    kind = PROMO_KINDS.get(a[0].lower())
    if kind is None or len(a) < 2:
        raise ValueError
    if kind == "key_flat":
        value = parse_amount(a[1])
        if value is None or value < 1:
            raise ValueError
    else:
        if not a[1].isdigit():
            raise ValueError
        value = int(a[1])
        if not 1 <= value <= (200 if kind == "dep_pct" else 99):
            raise ValueError
    opts = {}
    for t in a[2:]:
        k, _, v = t.partition("=")
        if not v:
            raise ValueError
        opts[k.lower()] = v
    game, pkg = opts.pop("game", None), opts.pop("goi", None)
    game, pkg = (game or "").lower() or None, (pkg or "").lower() or None
    min_amount = parse_amount(opts.pop("min", "0"))
    secs = parse_duration(opts.pop("han", "0"))
    if opts or min_amount is None or secs is None:  # còn tham số lạ / giá trị sai
        raise ValueError
    if kind == "dep_pct" and (game or pkg):
        raise ValueError
    if kind != "dep_pct" and min_amount:
        raise ValueError
    return kind, value, game, pkg, min_amount, secs


@admin_only
async def cmd_promo(update, ctx):
    a = ctx.args
    uid = update.effective_user.id
    reply = update.message.reply_text
    if not a:  # xem danh sách: admin nào cũng xem được
        rows = db.execute("SELECT * FROM promos ORDER BY id DESC LIMIT 20").fetchall()
        now = int(time.time())
        out = []
        for p in rows:
            st = "⏰" if (p["ends"] and p["ends"] <= now) else ("🟢" if p["active"] else "⚪")
            out.append(f"{st} <code>#{p['id']}</code> {promo_line(p)}")
        body = "\n".join(out) if out else "Chưa có ưu đãi nào."
        await reply(f"🔥 <b>DANH SÁCH ƯU ĐÃI</b>\n{LINE}\n{body}\n{LINE}\n🟢 đang chạy · ⚪ đã tắt · ⏰ hết hạn\n\n{PROMO_USAGE}")
        return
    if not has_perm(uid, "promo"):
        await reply("⛔ Bạn chưa được cấp quyền <b>Tạo / sửa ưu đãi</b>. Nhờ admin chính tích thêm ở panel.")
        return
    sub = a[0].lower()
    if sub in ("on", "off", "del"):
        if len(a) != 2 or not a[1].isdigit():
            await reply(f"Cú pháp: <code>/promo {sub} 3</code>")
            return
        pid = int(a[1])
        if sub == "del":
            n = db.execute("DELETE FROM promos WHERE id=?", (pid,)).rowcount
        else:
            n = db.execute("UPDATE promos SET active=? WHERE id=?", (1 if sub == "on" else 0, pid)).rowcount
        label = {"on": "🟢 Đã bật", "off": "⚪ Đã tắt", "del": "🗑 Đã xóa"}[sub]
        await reply(f"{label} ưu đãi #{pid}." if n else "❌ Không có ưu đãi này.")
        return
    try:
        kind, value, game, pkg, min_amount, secs = parse_promo_args(a)
    except ValueError:
        await reply(f"⚠️ Sai cú pháp.\n\n{PROMO_USAGE}")
        return
    if game and not db.execute("SELECT 1 FROM games WHERE code=? AND api=1", (game,)).fetchone():
        await reply("❌ Game không tồn tại. Xem /game")
        return
    if pkg and not db.execute(
        "SELECT 1 FROM packages p JOIN games g ON g.code=p.game AND g.api=1 WHERE p.code=?" + (" AND p.game=?" if game else ""),
        (pkg, game) if game else (pkg,),
    ).fetchone():
        await reply("❌ Gói không tồn tại. Xem /game")
        return
    p = create_promo(kind, value, game, pkg, min_amount, secs)
    pid = p["id"]
    posted = await post_box(ctx.bot, promo_box_text(p))  # báo ưu đãi mới lên box (kèm thời gian áp dụng)
    box_note = (
        "📢 Đã đăng thông báo lên box."
        if posted
        else "⚠️ Chưa đăng được lên box (chưa cấu hình FEEDBACK_CHAT_ID / NOTIFY_CHAT_ID, hoặc bot chưa có quyền gửi tin)."
    )
    await reply(
        f"🔥 <b>ĐÃ TẠO ƯU ĐÃI #{pid}</b>\n{LINE}\n{promo_line(p)}\n\n{box_note}\nTắt: <code>/promo off {pid}</code>"
    )


async def cmd_id(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Hiện ID của bạn và ID của chat hiện tại. Gõ trong box (nhóm) để lấy FEEDBACK_CHAT_ID."""
    msg, u, c = update.effective_message, update.effective_user, update.effective_chat
    await msg.reply_text(f"🆔 ID của bạn: <code>{u.id}</code>\n💬 ID chat này: <code>{c.id}</code>")


async def on_error(update, ctx):
    log.error("Lỗi không xử lý được", exc_info=ctx.error)


# ============================== KHỞI CHẠY ==============================


def register(app: Application):
    pv = filters.ChatType.PRIVATE
    app.add_handler(CommandHandler("start", cmd_start, filters=pv))
    app.add_handler(CommandHandler("admin", cmd_admin, filters=pv))
    app.add_handler(CommandHandler("gifcode", perm_only("gift", cmd_gifcode), filters=pv))
    app.add_handler(CommandHandler(["addkey", "addgame", "setprice"], cmd_moved, filters=pv))  # đã chuyển sang panel sunviw
    app.add_handler(CommandHandler(["game", "stock"], cmd_stock, filters=pv))
    app.add_handler(CommandHandler("promo", cmd_promo, filters=pv))
    app.add_handler(CommandHandler("pending", cmd_pending, filters=pv))
    app.add_handler(CommandHandler("bank", cmd_bank, filters=pv))
    app.add_handler(CommandHandler("broadcast", perm_only("broadcast", cmd_broadcast), filters=pv))
    app.add_handler(CommandHandler(["id", "chatid"], cmd_id))  # dùng được cả trong nhóm (sub-admin dùng để lấy Chat ID khi nhập key)
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & pv, on_text))
    app.add_handler(MessageHandler((filters.PHOTO | filters.Document.ALL) & pv, on_photo))  # ảnh thường + ảnh gửi dạng file
    app.add_error_handler(on_error)


def main():
    if not TOKEN:
        raise SystemExit("Chưa có BOT_TOKEN. Mở file config.env và điền token từ @BotFather.")
    app = (
        ApplicationBuilder().token(TOKEN).defaults(Defaults(parse_mode=ParseMode.HTML))
        .post_init(post_init).post_shutdown(post_shutdown).build()
    )
    register(app)
    if not ADMIN_IDS:
        log.warning("Chưa cấu hình ADMIN_CHAT_IDS: đơn nạp sẽ được lưu ở trạng thái chờ, dùng /pending khi đã có admin.")
    log.info("Bot đang chạy...")
    # Python 3.14+ không còn tự tạo event loop -> tự tạo để không bị lỗi
    # "There is no current event loop in thread 'MainThread'".
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
