import hashlib
import json
import re
from uuid import UUID, uuid4

from telebot import types
from telebot.apihelper import ApiTelegramException

import database as db
from . import repository
from .client import Client
from redisManager import redisClient
from utils import APP_TZ, decryptData, encryptData, log

from . import config, source_scan, sync
from .errors import ICSError, ProtocolError


BUTTON = "📅 Đồng bộ lịch"
APPLE_PROMPT = (
    "Trả lời tin nhắn này trong 3 phút bằng email Apple và mật khẩu dành riêng cho ứng dụng, "
    "cách nhau bằng dấu cách. Ví dụ: ten@icloud.com xxxx-xxxx-xxxx-xxxx. "
    "Bạn có thể tạo mật khẩu ứng dụng tại account.apple.com. Chỉ dùng mật khẩu dành riêng cho ứng dụng."
)
WARNINGS = {
    "enable_portal": "Gửi lịch học Portal tới Caldera để cập nhật các lịch đích bạn chọn?",
    "enable_deadline": "Gửi các mốc Moodle hiển thị trong danh sách Deadline tới Caldera để cập nhật các lịch đích bạn chọn?",
    "delete": "Xóa các sự kiện UTH đã đồng bộ và ngắt kết nối các tài khoản lịch?",
}
ACTIONS = {
    "panel", "close", "google", "microsoft", "destinations", "refresh", "cleanup_status", "delete",
    "enable_portal", "enable_deadline", "disable_portal", "disable_deadline",
}
MESSAGES = {
    "registration_required": "Bạn cần đăng ký tài khoản trước khi bật đồng bộ lịch.",
    "source_disabled": "Bạn cần bật Portal hoặc Deadline để đồng bộ.",
    "ics_unconfigured": "Dịch vụ đồng bộ lịch chưa được cấu hình.",
    "revocation_pending": "Lịch đang chờ thu hồi.",
    "apple_expired": "Yêu cầu kết nối iCloud đã hết hạn. Hãy kết nối lại.",
    "apple_auth_failed": "Kết nối iCloud bị từ chối. Hãy kiểm tra email và mật khẩu ứng dụng.",
    "calendar_required": "Lịch chưa sẵn sàng.",
}


def _button(label, action):
    return types.InlineKeyboardButton(label, callback_data=f"ics:{action}")


def register_handlers(bot, action_task):
    @bot.message_handler(func=lambda message: message.text in (BUTTON, "📅 ICS"))
    def open_panel(message):
        if message.chat.type == "private" and message.from_user and message.from_user.id == message.chat.id:
            _show_panel(bot, message.chat.id)

    @bot.message_handler(func=lambda msg: msg.chat.type == "private" and msg.from_user
                         and msg.chat.id == msg.from_user.id and msg.reply_to_message
                         and msg.reply_to_message.from_user and msg.reply_to_message.from_user.id == bot.bot_id
                         and msg.reply_to_message.text == APPLE_PROMPT)
    def receive_apple(message):
        _receive_apple(bot, action_task, message)

    @bot.callback_query_handler(func=lambda call: bool(call.data) and call.data.startswith("ics:"))
    def handle_action(call):
        message = call.message
        if (not message or getattr(message, "date", 0) == 0 or message.chat.type != "private"
                or call.from_user.id != message.chat.id):
            bot.answer_callback_query(call.id, "Chỉ quản lý lịch trong chat riêng với bot.", show_alert=True)
            return
        chat_id = message.chat.id
        action = call.data.removeprefix("ics:")
        bot.answer_callback_query(call.id)
        if action == "panel":
            _show_panel(bot, chat_id, message.message_id)
        elif action == "close":
            bot.delete_message(chat_id, message.message_id)
        elif action == "apple":
            row = sync.settings(chat_id)
            if not row or not row["caldera_enabled"] or row["delete_pending"]:
                _show_panel(bot, chat_id, message.message_id)
                return
            prompt = bot.send_message(chat_id, APPLE_PROMPT, reply_markup=types.ForceReply(), protect_content=True)
            redisClient.set(f"ics:apple:prompt:{chat_id}:{prompt.message_id}",
                            json.dumps([str(row["external_id"]), message.message_id]), ex=180)
        elif action in WARNINGS:
            markup = types.InlineKeyboardMarkup()
            markup.add(_button("Xác nhận", f"confirm:{action}"), _button("Quay lại", "panel"))
            bot.edit_message_text(WARNINGS[action], chat_id, message.message_id, reply_markup=markup)
        else:
            confirmed = action.startswith("confirm:")
            action = action.removeprefix("confirm:")
            if (action in ACTIONS or action.startswith(("account:", "pick:"))) and (action not in WARNINGS or confirmed):
                try:
                    action_task.apply_async(args=(chat_id, message.message_id, action), retry=False)
                except Exception:
                    log("WARN", "Không thể đưa thao tác ICS vào hàng đợi.")
                    bot.send_message(chat_id, "Chưa thể xử lý thao tác ICS. Bạn thử lại sau.")


def _receive_apple(bot, action_task, message):
    chat_id = message.chat.id
    try:
        bot.delete_message(chat_id, message.message_id)
    except Exception:
        bot.send_message(chat_id, "Hãy xóa tin nhắn chứa mật khẩu rồi chọn Kết nối iCloud để thử lại.")
        return
    try:
        prompt = redisClient.getdel(f"ics:apple:prompt:{chat_id}:{message.reply_to_message.message_id}")
        if not prompt:
            bot.send_message(chat_id, "Yêu cầu đã hết hạn. Hãy chọn Kết nối iCloud để bắt đầu lại.")
            return
        external_id, panel_id = json.loads(prompt)
        parts = (message.text or "").split()
        if (len(parts) != 2 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", parts[0])
                or not re.fullmatch(r"[A-Za-z0-9]{4}(?:-[A-Za-z0-9]{4}){3}", parts[1])):
            _show_panel(bot, chat_id, panel_id, note="Sai định dạng email hoặc mật khẩu ứng dụng. Hãy kết nối lại.")
            return
        token = uuid4().hex
        key = f"ics:apple:connect:{chat_id}:{token}"
        redisClient.set(key, encryptData(json.dumps([external_id, *parts])), ex=180)
        # Only a one-time reference is visible in Celery arguments and task logs.
        action_task.apply_async(args=(chat_id, panel_id, "apple_submit:" + token), retry=False, expires=180)
    except Exception:
        bot.send_message(chat_id, "Chưa thể kết nối iCloud. Hãy chọn Kết nối iCloud để thử lại.")


def _show_panel(bot, chat_id, message_id=None, *, note=None):
    try:
        row = sync.settings(chat_id)
        text = ["Đồng bộ lịch UTH"]
        markup = types.InlineKeyboardMarkup(row_width=1)
        available = bool(config.api_url())
        if not available:
            text.append("Dịch vụ đồng bộ lịch chưa được cấu hình.")
        for source, label in sync.SOURCES.items():
            active = bool(row and row[f"{source}_since"])
            state = "Bật" if active else "Tắt"
            text.append(f"{label} · {state}")
            if (not row or not row["delete_pending"]) and (available or active):
                verb = "Tắt" if active else "Bật"
                action = "disable" if active else "enable"
                markup.add(_button(f"{verb} {label}", f"{action}_{source}"))

        if row:
            last_sync = row["last_synced_at"]
            if last_sync is not None:
                text.append(f"Caldera nhận dữ liệu lần cuối · {last_sync.astimezone(APP_TZ):%d/%m/%Y %H:%M}")
            if row["delete_pending"]:
                text.append("Đang chờ thu hồi lịch.")
            else:
                if row["last_error"] and row["last_error"] != "manual_sync":
                    text.append("Đồng bộ gặp lỗi. Bạn có thể thử lại.")
                if available and row["caldera_enabled"]:
                    markup.add(_button("Kết nối Google", "google"), _button("Kết nối Outlook", "microsoft"),
                               _button("Kết nối iCloud (CalDAV)", "apple"), _button("Chọn lịch đích", "destinations"))
                if available and any(row[f"{source}_since"] for source in sync.SOURCES):
                    markup.add(_button("Đồng bộ lại", "refresh"))
                markup.add(_button("Xóa sự kiện và ngắt kết nối", "delete"))

        if note:
            text.append(note)
        refresh = "cleanup_status" if row and row["delete_pending"] else "panel"
        markup.add(_button("Tải lại trạng thái", refresh), _button("Đóng", "close"))
        if message_id is None:
            bot.send_message(chat_id, "\n".join(text), reply_markup=markup)
        else:
            bot.edit_message_text("\n".join(text), chat_id, message_id, reply_markup=markup)
    except ApiTelegramException as exc:
        if (message_id is not None and exc.error_code == 400
                and "message is not modified" in exc.description.lower()):
            return
        log("WARN", f"Không thể hiển thị bảng ICS ({exc.function_name}, Telegram {exc.error_code}).")
    except Exception as exc:
        log("WARN", f"Không thể hiển thị bảng ICS ({type(exc).__name__}).")


def run_action(bot, chat_id, message_id, action):
    note = None
    try:
        if action in ("google", "microsoft", "destinations") or action.startswith(("account:", "pick:", "apple_submit:")):
            _destination_action(bot, chat_id, message_id, action)
            return
        elif action == "cleanup_status":
            row = sync.settings(chat_id)
            if row and row["delete_pending"]:
                sync.process_revocations(external_id=row["external_id"])
        elif action == "delete":
            external_id = sync.request_delete(chat_id)
            if external_id:
                sync.process_revocations(external_id=external_id)
        elif action == "refresh":
            sync.request_sync(chat_id)
            source_scan.enqueue_due(str(chat_id))
            sync.process_subscription(chat_id)
            note = "Đã xếp lượt làm mới nguồn đang bật."
        elif action.startswith(("enable_", "disable_")):
            prefix, source = action.split("_", 1)
            sync.set_source(chat_id, source, prefix == "enable")
            if prefix == "enable":
                source_scan.enqueue_due(str(chat_id))
                sync.process_subscription(chat_id)
                note = "Đã xếp lượt lấy dữ liệu nguồn."
    except ICSError as exc:
        note = MESSAGES.get(exc.code, "Chưa thể thực hiện thao tác ICS. Bạn thử lại sau.")
        log("WARN", f"Thao tác ICS gặp lỗi ({exc.code}).")
    except Exception:
        # Telegram exceptions can include the message text or its markup.
        note = "Chưa thể thực hiện thao tác ICS. Bạn thử lại sau."
        log("WARN", "Thao tác ICS gặp lỗi.")
    _show_panel(bot, chat_id, message_id, note=note)

def _destination_action(bot, chat_id, message_id, action):
    markup = types.InlineKeyboardMarkup(row_width=1)
    with db.transaction(dictCursor=True) as (_, cursor):
        row = repository.lock_subscription(cursor, chat_id)
        if not row or not row["caldera_enabled"] or row["delete_pending"]:
            raise ProtocolError("calendar_required")
        client = Client(row["external_id"])
        if action in ("google", "microsoft"):
            redirect = f"https://t.me/{bot.get_me().username}"
            data = client.request("GET", f"/v1/auth/{action}/url", params={"redirect_uri": redirect})
            markup.add(types.InlineKeyboardButton("Mở trang cấp quyền", url=data["url"]))
            markup.add(_button("Chọn lịch sau khi cấp quyền", "destinations"))
            text = "Mở trang cấp quyền, rồi quay lại đây để chọn lịch đích."
        elif action.startswith("apple_submit:"):
            token = action.split(":", 1)[1]
            encrypted = redisClient.getdel(f"ics:apple:connect:{chat_id}:{token}")
            if not encrypted:
                raise ProtocolError("apple_expired")
            external_id, email, password = json.loads(decryptData(encrypted))
            if str(row["external_id"]) != external_id:
                raise ProtocolError("apple_expired")
            try:
                data = client.request("POST", "/v1/auth/apple/connect",
                                      body={"email": email, "appSpecificPassword": password})
            except ICSError as exc:
                if exc.code == "caldera_http_401":
                    raise ProtocolError("apple_auth_failed") from None
                raise
            markup.add(_button("Chọn lịch iCloud", f"account:{UUID(data['account_id'])}"))
            text = "Đã kết nối iCloud. Hãy chọn lịch nhận sự kiện UTH."
        elif action == "destinations":
            accounts = client.request("GET", "/v1/accounts")["accounts"]
            text = "Chọn tài khoản lịch." if accounts else "Hãy kết nối tài khoản lịch trước."
            for account in accounts:
                label = account["email"] or account["displayName"] or account["provider"]
                markup.add(_button(label, f"account:{UUID(account['id'])}"))
        else:
            fields = action.split(":")
            account_id = str(UUID(fields[1]))
            calendars = client.request("GET", "/v1/calendars", params={"account_id": account_id})["calendars"]
            text = "Chọn lịch cho phép ghi sự kiện UTH."
            destinations = client.request("GET", "/v1/sync/destinations") if fields[0] == "account" else {}
            enabled = {d["calendarId"] for d in destinations.get("destinations", [])
                       if d["enabled"] and d["accountId"] == account_id}
            for calendar in calendars:
                if calendar["readOnly"] or calendar.get("writeAccess") in ("denied", "unknown"):
                    continue
                calendar_id = calendar["providerCalendarId"]
                # Provider IDs can exceed Telegram's 64-byte callback limit.
                key = hashlib.sha256(calendar_id.encode()).hexdigest()[:16]
                if fields[0] == "account":
                    label = ("✓ " if calendar_id in enabled else "") + calendar["name"]
                    markup.add(_button(label, f"pick:{account_id}:{key}"))
                elif len(fields) == 3 and fields[2] == key:
                    client.request("PUT", f"/v1/sync/destinations/{account_id}", body={"calendar_id": calendar_id})
                    text = f"Đã chọn lịch {calendar['name']}."
                    break
            else:
                if fields[0] == "pick":
                    text = "Lịch này đã thay đổi hoặc bạn không còn quyền ghi."
    markup.add(_button("Quay lại", "panel"))
    bot.edit_message_text(text, chat_id, message_id, reply_markup=markup)
