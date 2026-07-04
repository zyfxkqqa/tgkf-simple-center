import logging
import os
import sqlite3
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatType
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    filters,
)


PROJECT_DIR = Path(__file__).resolve().parent
load_dotenv(PROJECT_DIR / ".env")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WELCOME_TEXT = os.getenv("WELCOME_TEXT", "欢迎使用客服机器人")
DB_PATH = Path(os.getenv("DB_PATH", "tgkf.db"))
if not DB_PATH.is_absolute():
    DB_PATH = PROJECT_DIR / DB_PATH

RECENT_USER_PAGE_SIZE = max(1, min(8, int(os.getenv("RECENT_USER_PAGE_SIZE", "6"))))
ADMIN_IDS = {
    int(part.strip())
    for part in os.getenv("ADMIN_IDS", "").split(",")
    if part.strip()
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sanitize_text(value: str) -> str:
    return " ".join((value or "").split())


def is_start_message(message: Message) -> bool:
    return bool(message.text and message.text.strip().lower() == "/start")


def is_command_message(message: Message) -> bool:
    return bool(message.text and message.text.strip().startswith("/"))


def build_user_display_name(user) -> str:
    full_name = sanitize_text(user.full_name or "")
    if full_name:
        return full_name
    if user.username:
        return f"@{user.username}"
    return str(user.id)


def build_user_label(user_id: int, display_name: str) -> str:
    clean_name = sanitize_text(display_name) or str(user_id)
    return f"{clean_name} ({user_id})"


def message_kind_label(message: Message) -> str:
    if message.text:
        return "文本"
    if message.photo:
        return "图片"
    if message.voice:
        return "语音"
    if message.video:
        return "视频"
    if message.document:
        return "文件"
    if message.audio:
        return "音频"
    if message.animation:
        return "动图"
    if message.sticker:
        return "贴纸"
    if message.video_note:
        return "圆视频"
    return "消息"


def build_message_preview(message: Message) -> str:
    if message.text:
        preview = message.text
    elif message.caption:
        preview = message.caption
    else:
        preview = f"[{message_kind_label(message)}]"

    preview = sanitize_text(preview)
    if len(preview) > 48:
        preview = f"{preview[:45]}..."
    return preview


class Storage:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            try:
                self._conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.OperationalError:
                self._conn.execute("PRAGMA journal_mode=DELETE")
            self._conn.execute("PRAGMA foreign_keys=ON")

    def init(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    tg_user_id INTEGER PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    username TEXT,
                    last_seen_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS message_links (
                    admin_chat_id INTEGER NOT NULL,
                    admin_message_id INTEGER NOT NULL,
                    user_tg_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (admin_chat_id, admin_message_id)
                );

                CREATE TABLE IF NOT EXISTS pending_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    admin_chat_id INTEGER NOT NULL,
                    admin_message_id INTEGER NOT NULL,
                    preview_text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    completed_at TEXT
                );
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def upsert_user(self, tg_user_id: int, display_name: str, username: str | None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO users (tg_user_id, display_name, username, last_seen_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(tg_user_id) DO UPDATE SET
                    display_name = excluded.display_name,
                    username = excluded.username,
                    last_seen_at = excluded.last_seen_at
                """,
                (tg_user_id, display_name, username, utc_now()),
            )

    def get_user(self, tg_user_id: int):
        with self._lock:
            return self._conn.execute(
                """
                SELECT tg_user_id, display_name, username, last_seen_at
                FROM users
                WHERE tg_user_id = ?
                """,
                (tg_user_id,),
            ).fetchone()

    def list_recent_users(self, limit: int, offset: int):
        with self._lock:
            return self._conn.execute(
                """
                SELECT tg_user_id, display_name, username, last_seen_at
                FROM users
                ORDER BY last_seen_at DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()

    def count_users(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS total FROM users").fetchone()
        return int(row["total"])

    def save_message_link(self, admin_chat_id: int, admin_message_id: int, user_tg_id: int) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO message_links (
                    admin_chat_id,
                    admin_message_id,
                    user_tg_id,
                    created_at
                ) VALUES (?, ?, ?, ?)
                """,
                (admin_chat_id, admin_message_id, user_tg_id, utc_now()),
            )

    def get_linked_user_id(self, admin_chat_id: int, admin_message_id: int) -> int | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT user_tg_id
                FROM message_links
                WHERE admin_chat_id = ? AND admin_message_id = ?
                """,
                (admin_chat_id, admin_message_id),
            ).fetchone()
        return int(row["user_tg_id"]) if row else None

    def create_pending_message(
        self,
        admin_chat_id: int,
        admin_message_id: int,
        preview_text: str,
    ) -> int:
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO pending_messages (
                    admin_chat_id,
                    admin_message_id,
                    preview_text,
                    created_at,
                    completed_at
                ) VALUES (?, ?, ?, ?, NULL)
                """,
                (admin_chat_id, admin_message_id, preview_text, utc_now()),
            )
        return int(cursor.lastrowid)

    def get_pending_message(self, pending_id: int):
        with self._lock:
            return self._conn.execute(
                """
                SELECT id, admin_chat_id, admin_message_id, preview_text, created_at, completed_at
                FROM pending_messages
                WHERE id = ?
                """,
                (pending_id,),
            ).fetchone()

    def mark_pending_complete(self, pending_id: int) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE pending_messages
                SET completed_at = ?
                WHERE id = ? AND completed_at IS NULL
                """,
                (utc_now(), pending_id),
            )


storage = Storage(DB_PATH)


def build_customer_header(message: Message) -> str:
    display_name = build_user_display_name(message.from_user)
    user_label = build_user_label(message.from_user.id, display_name)
    return f"客户：{user_label}"


def build_customer_text(message: Message) -> str:
    header = build_customer_header(message)
    return f"{header}\n\n{message.text}"


def build_picker_prompt(preview_text: str) -> str:
    return f"请选择要发送的客户\n待发送内容: {preview_text}"


def build_picker_markup(pending_id: int, offset: int) -> InlineKeyboardMarkup:
    total_users = storage.count_users()
    users = storage.list_recent_users(RECENT_USER_PAGE_SIZE, offset)
    rows = []

    for user in users:
        label = build_user_label(user["tg_user_id"], user["display_name"])
        rows.append(
            [
                InlineKeyboardButton(
                    label[:60],
                    callback_data=f"pick:{pending_id}:{user['tg_user_id']}",
                )
            ]
        )

    nav_buttons = []
    if offset > 0:
        nav_buttons.append(
            InlineKeyboardButton(
                "上一页",
                callback_data=f"page:{pending_id}:{max(offset - RECENT_USER_PAGE_SIZE, 0)}",
            )
        )
    if offset + RECENT_USER_PAGE_SIZE < total_users:
        nav_buttons.append(
            InlineKeyboardButton(
                "下一页",
                callback_data=f"page:{pending_id}:{offset + RECENT_USER_PAGE_SIZE}",
            )
        )
    if nav_buttons:
        rows.append(nav_buttons)

    rows.append([InlineKeyboardButton("取消", callback_data=f"cancel:{pending_id}")])
    return InlineKeyboardMarkup(rows)


async def notify_admin_success(
    context: ContextTypes.DEFAULT_TYPE,
    admin_chat_id: int,
    user_id: int,
) -> None:
    user = storage.get_user(user_id)
    display_name = user["display_name"] if user else str(user_id)
    await context.bot.send_message(
        chat_id=admin_chat_id,
        text=f"已发送给 {build_user_label(user_id, display_name)}",
    )


async def notify_admin_failure(
    context: ContextTypes.DEFAULT_TYPE,
    admin_chat_id: int,
    error: TelegramError,
) -> None:
    error_text = getattr(error, "message", None) or str(error)
    await context.bot.send_message(
        chat_id=admin_chat_id,
        text=f"发送失败: {error_text}",
    )


async def forward_customer_message_to_admin(
    context: ContextTypes.DEFAULT_TYPE,
    admin_id: int,
    message: Message,
) -> None:
    try:
        if message.text:
            sent = await context.bot.send_message(
                chat_id=admin_id,
                text=build_customer_text(message),
            )
            storage.save_message_link(admin_id, sent.message_id, message.from_user.id)
            return

        header = await context.bot.send_message(
            chat_id=admin_id,
            text=build_customer_header(message),
        )
        storage.save_message_link(admin_id, header.message_id, message.from_user.id)

        copied = await context.bot.copy_message(
            chat_id=admin_id,
            from_chat_id=message.chat_id,
            message_id=message.message_id,
        )
        storage.save_message_link(admin_id, copied.message_id, message.from_user.id)
    except TelegramError as error:
        logging.exception("Forward to admin %s failed: %s", admin_id, error)


async def deliver_admin_message(
    context: ContextTypes.DEFAULT_TYPE,
    message: Message,
    user_id: int,
) -> None:
    if message.text:
        await context.bot.send_message(chat_id=user_id, text=message.text)
        return

    await context.bot.copy_message(
        chat_id=user_id,
        from_chat_id=message.chat_id,
        message_id=message.message_id,
    )


async def handle_customer_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    message = update.effective_message
    if not message or not message.from_user:
        return

    storage.upsert_user(
        tg_user_id=message.from_user.id,
        display_name=build_user_display_name(message.from_user),
        username=message.from_user.username,
    )

    if is_start_message(message):
        await message.reply_text(WELCOME_TEXT)
        return

    for admin_id in ADMIN_IDS:
        await forward_customer_message_to_admin(context, admin_id, message)


async def handle_admin_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    message = update.effective_message
    if not message:
        return

    if is_start_message(message):
        await message.reply_text("管理员模式已启用，直接回复客户消息或直接发送内容即可。")
        return

    if message.reply_to_message:
        user_id = storage.get_linked_user_id(message.chat_id, message.reply_to_message.message_id)
        if user_id:
            try:
                await deliver_admin_message(context, message, user_id)
                await notify_admin_success(context, message.chat_id, user_id)
            except TelegramError as error:
                await notify_admin_failure(context, message.chat_id, error)
            return

    if is_command_message(message):
        return

    if storage.count_users() == 0:
        await message.reply_text("当前还没有可选客户。")
        return

    preview_text = build_message_preview(message)
    pending_id = storage.create_pending_message(
        admin_chat_id=message.chat_id,
        admin_message_id=message.message_id,
        preview_text=preview_text,
    )

    await context.bot.send_message(
        chat_id=message.chat_id,
        text=build_picker_prompt(preview_text),
        reply_markup=build_picker_markup(pending_id, 0),
    )


async def handle_picker_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    query = update.callback_query
    if not query or not query.data or not query.message:
        return

    parts = query.data.split(":")
    action = parts[0]

    if action == "cancel":
        pending_id = int(parts[1])
        pending = storage.get_pending_message(pending_id)
        if not pending or pending["admin_chat_id"] != query.message.chat_id:
            await query.answer()
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="这条选择记录已经失效，请重新发送。",
            )
            return
        storage.mark_pending_complete(pending_id)
        await query.answer()
        await query.edit_message_text("已取消这次发送。")
        return

    if action == "page":
        pending_id = int(parts[1])
        offset = int(parts[2])
        pending = storage.get_pending_message(pending_id)
        if not pending or pending["completed_at"] or pending["admin_chat_id"] != query.message.chat_id:
            await query.answer()
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="这条选择记录已经失效，请重新发送。",
            )
            return
        await query.answer()
        await query.edit_message_text(
            text=build_picker_prompt(pending["preview_text"]),
            reply_markup=build_picker_markup(pending_id, offset),
        )
        return

    if action != "pick":
        await query.answer()
        return

    pending_id = int(parts[1])
    user_id = int(parts[2])
    pending = storage.get_pending_message(pending_id)
    if not pending or pending["completed_at"] or pending["admin_chat_id"] != query.message.chat_id:
        await query.answer()
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text="这条选择记录已经失效，请重新发送。",
        )
        return

    user = storage.get_user(user_id)
    display_name = user["display_name"] if user else str(user_id)
    label = build_user_label(user_id, display_name)

    try:
        await context.bot.copy_message(
            chat_id=user_id,
            from_chat_id=pending["admin_chat_id"],
            message_id=pending["admin_message_id"],
        )
    except TelegramError as error:
        await query.answer()
        await notify_admin_failure(context, query.message.chat_id, error)
        return

    storage.mark_pending_complete(pending_id)
    await query.answer()
    await query.edit_message_text(f"已发送给 {label}")


async def route_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat or not message.from_user or message.from_user.is_bot:
        return

    if chat.type != ChatType.PRIVATE:
        return

    if message.from_user.id in ADMIN_IDS:
        await handle_admin_message(update, context)
        return

    await handle_customer_message(update, context)


def build_application() -> Application:
    global storage

    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN 未设置。")
    if not ADMIN_IDS:
        raise RuntimeError("ADMIN_IDS 未设置。")

    try:
        storage.init()
    except sqlite3.OperationalError:
        logging.warning("SQLite init failed at %s, falling back to temp directory.", DB_PATH)
        storage.close()
        fallback_db_path = Path(tempfile.gettempdir()) / "tgkf_simple_center" / "tgkf.db"
        storage = Storage(fallback_db_path)
        storage.init()

    return (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .concurrent_updates(False)
        .build()
    )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    application = build_application()
    application.add_handler(CallbackQueryHandler(handle_picker_callback, pattern=r"^(pick|page|cancel):"))
    application.add_handler(MessageHandler(filters.ALL, route_message))
    application.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
