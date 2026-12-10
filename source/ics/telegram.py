from telebot import types

from utils import APP_TZ, log

from . import config, source_scan, sync
from .errors import ICSError


BUTTON = "📅 ICS"
WARNINGS = {
    "enable_portal": "Ai có link đăng ký đều có thể đọc lịch đã chia sẻ. Bật đồng bộ Portal?",
    "enable_deadline": "Ai có link đăng ký đều có thể đọc lịch đã chia sẻ. Bật đồng bộ Deadline?",
    "rotate": "Link cũ sẽ mất hiệu lực. Sau khi đổi, bạn cần cập nhật đăng ký trong ứng dụng lịch.",
    "delete": "Xóa toàn bộ lịch ICS và thu hồi link đăng ký?",
}
ACTIONS = {
    "panel", "close", "link", "refresh", "rotate", "delete",
    "enable_portal", "enable_deadline", "disable_portal", "disable_deadline",
}
MESSAGES = {
    "registration_required": "Bạn cần đăng ký tài khoản trước khi bật đồng bộ ICS.",
    "source_disabled": "Bạn cần bật Portal hoặc Deadline để đồng bộ.",
    "ics_unconfigured": "Dịch vụ ICS chưa được cấu hình.",
    "revocation_pending": "Lịch đang chờ thu hồi.",
    "calendar_required": "Lịch chưa sẵn sàng.",
}


def _button(label, action):
    return types.InlineKeyboardButton(label, callback_data=f"ics:{action}")


def register_handlers(bot, action_task):
    @bot.message_handler(func=lambda message: message.text == BUTTON)
    def open_panel(message):
        if message.chat.type == "private" and message.from_user and message.from_user.id == message.chat.id:
            _show_panel(bot, message.chat.id)

    @bot.callback_query_handler(func=lambda call: bool(call.data) and call.data.startswith("ics:"))
    def handle_action(call):
        message = call.message
        if (not message or getattr(message, "date", 0) == 0 or message.chat.type != "private"
                or call.from_user.id != message.chat.id):
            bot.answer_callback_query(call.id, "Chỉ dùng ICS trong chat riêng với bot.", show_alert=True)
            return
        chat_id = message.chat.id
        action = call.data.removeprefix("ics:")
        bot.answer_callback_query(call.id)
        if action == "panel":
            _show_panel(bot, chat_id, message.message_id)
        elif action == "close":
            bot.delete_message(chat_id, message.message_id)
        elif action in WARNINGS:
            markup = types.InlineKeyboardMarkup()
            markup.add(_button("Xác nhận", f"confirm:{action}"), _button("Quay lại", "panel"))
            bot.edit_message_text(WARNINGS[action], chat_id, message.message_id, reply_markup=markup)
        else:
            confirmed = action.startswith("confirm:")
            action = action.removeprefix("confirm:")
            if action in ACTIONS and (action not in WARNINGS or confirmed):
                try:
                    action_task.apply_async(args=(chat_id, message.message_id, action), retry=False)
                except Exception:
                    log("WARN", "Không thể đưa thao tác ICS vào hàng đợi.")
                    bot.send_message(chat_id, "Chưa thể xử lý thao tác ICS. Bạn thử lại sau.")


def _show_panel(bot, chat_id, message_id=None, *, note=None):
    try:
        row = sync.settings(chat_id)
        text = ["Đăng ký lịch ICS"]
        markup = types.InlineKeyboardMarkup(row_width=1)
        available = bool(config.api_url())
        if not available:
            text.append("Dịch vụ ICS chưa được cấu hình.")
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
                text.append(f"Lần cập nhật gần nhất · {last_sync.astimezone(APP_TZ):%d/%m/%Y %H:%M}")
            if row["delete_pending"]:
                text.append("Đang chờ thu hồi lịch.")
            else:
                if row["last_error"] and row["last_error"] != "manual_sync":
                    text.append("Đồng bộ gặp lỗi. Bạn có thể thử lại.")
                elif not row["calendar_id"] or row["rotate_revision"] is not None:
                    text.append("Đang chuẩn bị link đăng ký.")
                elif last_sync is None:
                    text.append("Chưa có lần đồng bộ thành công.")
                if row["has_feed"] and row["rotate_revision"] is None:
                    markup.add(_button("Xem/copy link", "link"), _button("Đổi link", "rotate"))
                if available and any(row[f"{source}_since"] for source in sync.SOURCES):
                    markup.add(_button("Đồng bộ lại", "refresh"))
                markup.add(_button("Xóa lịch và thu hồi link", "delete"))

        if note:
            text.append(note)
        markup.add(_button("Tải lại trạng thái", "panel"), _button("Đóng", "close"))
        if message_id is None:
            bot.send_message(chat_id, "\n".join(text), reply_markup=markup)
        else:
            bot.edit_message_text("\n".join(text), chat_id, message_id, reply_markup=markup)
    except Exception:
        log("WARN", "Không thể hiển thị bảng ICS.")


def run_action(bot, chat_id, message_id, action):
    note = None
    try:
        if action == "link":
            url = sync.feed_url(chat_id)
            if url is None:
                note = "Link chưa sẵn sàng."
            else:
                markup = None
                if len(url) <= 256:
                    markup = types.InlineKeyboardMarkup()
                    markup.add(types.InlineKeyboardButton("Copy link", copy_text=types.CopyTextButton(url)))
                bot.send_message(
                    chat_id, f"Ai có link này đều có thể đọc lịch của bạn.\n\n{url}",
                    disable_web_page_preview=True, reply_markup=markup, protect_content=True,
                )
                return
        elif action == "rotate":
            sync.request_rotation(chat_id)
            sync.process_subscription(chat_id)
            note = "Sau khi link đổi, hãy cập nhật đăng ký trong ứng dụng lịch."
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
