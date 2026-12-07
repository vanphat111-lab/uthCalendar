# Copyright (C) 2026 vanphat111 <phathovan14122006@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
# teleBot.py

import os
import html

from telebot import types
import portalService
import payosService
import utils
import teleFunc
# import courseService
from datetime import datetime, timedelta
import database as db
import cronService
import task
import rate_limit
import retention_service
import admin_handlers
import admin_security
import redisManager
# from zoneinfo import ZoneInfo

adminId = admin_security.get_primary_admin_id()

def mainMenu(chatId):
    markup = types.ReplyKeyboardMarkup(row_width=2, resize_keyboard=True)
    if utils.PORTAL_ENABLED:
        markup.add("🏛️ Portal Menu", "📚 Course Menu")
        markup.add("🔑 Đăng ký", "📩 Góp ý/Báo lỗi")
    elif portalService.hasPortalToken(chatId):
        markup.add("🏛️ Portal Menu", "📚 Course Menu")
        markup.add("📩 Góp ý/Báo lỗi")
    else:
        markup.add("📚 Course Menu", "📩 Góp ý/Báo lỗi")

    if payosService.payos:
        markup.add("🛠️ Kiểm tra hệ thống", "💰 Donate")
    else:
        markup.add("🛠️ Kiểm tra hệ thống")

    if admin_security.is_admin(chatId):
        btn_admin = types.KeyboardButton("⚙️ Admin Panel")
        markup.add(btn_admin)
    return markup

def portalSubMenu():
    markup = types.ReplyKeyboardMarkup(row_width=3, resize_keyboard=True)
    markup.add("🔔 Bật tắt thông báo lịch")
    markup.add("📅 Lịch hôm nay", "⏭️ Lịch ngày mai", "📆 Lịch ngày tùy chọn")
    markup.add("📅 Lịch cả tuần", "🗓️ Lịch tuần sau")
    markup.row("🏛️ Portal Menu", "🏠 Menu chính", "📚 Course Menu")
    return markup

def courseSubMenu():
    markup = types.ReplyKeyboardMarkup(row_width=3, resize_keyboard=True)
    markup.add("📢 Bật tắt thông báo hằng tuần")
    markup.add("📑 Quét deadline", "🔍 Quét tùy chỉnh")
    if utils.PORTAL_ENABLED:
        markup.row("🏛️ Portal Menu", "🏠 Menu chính", "📚 Course Menu")
    else:
        markup.row("🏠 Menu chính")
    return markup


def setBotCommands(bot):
    try:
        commands = [
            types.BotCommand("start", "🏠 Menu chính"),
            types.BotCommand("login", "🔑 Đăng ký tài khoản"),
            types.BotCommand("settoken", "🪪 Nhập token Portal thủ công"),
            types.BotCommand("feedback", "📩 Góp ý/Báo lỗi"),
            types.BotCommand("help", "❓ Hướng dẫn sử dụng")
        ]
        bot.set_my_commands(commands)
    except: pass

def dispatchWithStatus(bot, chatId, celeryTask, *args):
    msgWait = bot.send_message(chatId, "⏳ Đang chờ xử lý...", disable_notification=True)

    try:
        celeryTask.apply_async(
            args=(chatId, *args),
            kwargs={"statusMessageId": msgWait.message_id}
        )
    except Exception as e:
        utils.log("ERROR", f"Lỗi đẩy task cho {chatId}: {e}")
        try:
            bot.edit_message_text("❌ Không thể đưa yêu cầu vào hàng đợi. Bạn thử lại nhé.", chatId, msgWait.message_id)
        except Exception as e:
            utils.log("ERROR", f"Lỗi báo trạng thái cho {chatId}: {e}")

def registerHandlers(bot):
    # Rate limit handler
    limit = rate_limit.ratelimit_handler(bot)
    
    @bot.message_handler(commands=['start', 'help'])
    @limit
    def welcome(message):
        features = "Mình sẽ đồng hành cùng bạn trong việc theo dõi lịch học Portal và các deadline từ hệ thống Courses một cách tự động.\n\n"
        if not utils.PORTAL_ENABLED:
            features = "Mình giúp bạn theo dõi deadline từ Courses và THNN.\n\n"
        welcomeText = (
            "👋 <b>Chào bạn! Mình là Bot nhắc lịch UTH.</b>\n\n"
            f"{features}"
            "📢 <b>Tham gia nhóm hỗ trợ và nhận cập nhật mới nhất tại:</b>\n"
            "👉 https://t.me/uth_notifier_group\n\n"
            "Bạn hãy chọn các chức năng ở menu bên dưới để bắt đầu trải nghiệm nhé! 😊"
        )
        bot.send_message(message.chat.id, welcomeText, parse_mode="HTML", reply_markup=mainMenu(message.chat.id))


    @bot.message_handler(
        func=lambda m: not utils.PORTAL_ENABLED
        and not portalService.hasPortalToken(m.chat.id)
        and m.text in (
            "🏛️ Portal Menu", "🔔 Bật tắt thông báo lịch", "📅 Lịch hôm nay",
            "⏭️ Lịch ngày mai", "📆 Lịch ngày tùy chọn", "📅 Lịch cả tuần", "🗓️ Lịch tuần sau",
        )
    )
    @limit
    def portalPaused(message):
        bot.send_message(
            message.chat.id,
            f"{utils.PORTAL_PAUSED_MESSAGE}\nBạn có thể chạy tools/get_token.py trên máy cá nhân rồi gửi /settoken <jwt> để xem lịch.",
            reply_markup=mainMenu(message.chat.id),
        )

    @bot.message_handler(commands=['settoken'])
    @limit
    def handleSetToken(message):
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) < 2 or not parts[1].strip():
            bot.reply_to(
                message,
                "⚠️ Thiếu token.\nCú pháp: <code>/settoken &lt;jwt&gt;</code>",
                parse_mode="HTML",
            )
            return

        ok, res_msg = portalService.setPortalToken(message.chat.id, parts[1])
        reply_markup = mainMenu(message.chat.id) if ok else None
        bot.send_message(message.chat.id, res_msg, reply_markup=reply_markup)

    @bot.message_handler(func=lambda m: m.text == "🏛️ Portal Menu")
    def openPortal(message):
        bot.send_message(message.chat.id, "🏛️ <b>HỆ THỐNG PORTAL</b>", parse_mode="HTML", reply_markup=portalSubMenu())

    @bot.message_handler(func=lambda m: m.text == "📚 Course Menu")
    def openCourse(message):
        bot.send_message(message.chat.id, "📚 <b>HỆ THỐNG COURSES</b>", parse_mode="HTML", reply_markup=courseSubMenu())

    @bot.message_handler(func=lambda m: m.text == "🏠 Menu chính")
    def backToMain(message):
        bot.send_message(message.chat.id, "🏠 <b>Đã quay lại Menu chính.</b>", parse_mode="HTML", reply_markup=mainMenu(message.chat.id))

    @bot.message_handler(func=lambda m: m.text == "📅 Lịch hôm nay")
    @limit
    def handleToday(message):
        today = datetime.now().strftime("%d/%m/%Y")
        dispatchWithStatus(bot, message.chat.id, task.portalTask, today)

    @bot.message_handler(func=lambda m: m.text == "⏭️ Lịch ngày mai")
    @limit
    def handleTomorrow(message):
        tomorrow = (datetime.now() + timedelta(days=1)).strftime("%d/%m/%Y")
        dispatchWithStatus(bot, message.chat.id, task.portalTask, tomorrow)

    @bot.message_handler(func=lambda m: m.text == "📆 Lịch ngày tùy chọn")
    @limit
    def handleCustomDateRequest(message):
        msg = bot.send_message(message.chat.id, "📅 Bạn vui lòng nhập ngày muốn xem (Định dạng: <code>DD/MM/YYYY</code>):", parse_mode="HTML")
        utils.startStepTimeout(bot, message.chat.id) 
        bot.register_next_step_handler(msg, processCustomDate, bot)

    @bot.message_handler(func=lambda m: m.text == "🔔 Bật tắt thông báo lịch")
    @limit
    def handleTogglePortal(message):
        _, resMsg = teleFunc.handleToggleNotify(message.chat.id)
        bot.send_message(message.chat.id, resMsg, parse_mode="HTML")

    @bot.message_handler(func=lambda m: m.text == "📅 Lịch cả tuần")
    @limit
    def handleWeekSchedule(message):
        chatId = message.chat.id
        today = datetime.now().strftime("%d/%m/%Y")
        dispatchWithStatus(bot, chatId, task.portalWeekTask, today)

    @bot.message_handler(func=lambda m: m.text == "🗓️ Lịch tuần sau")
    @limit
    def handleNextWeek(message):
        chatId = message.chat.id
        next_week_dt = datetime.now() + timedelta(days=7)
        next_week_str = next_week_dt.strftime("%d/%m/%Y")
        dispatchWithStatus(bot, chatId, task.portalWeekTask, next_week_str)

    @bot.message_handler(func=lambda m: m.text == "📑 Quét deadline")
    @limit
    def handleDeadlineScan(message):
        dispatchWithStatus(bot, message.chat.id, task.deadlineTask)

    @bot.message_handler(func=lambda message: message.text == "🔍 Quét tùy chỉnh")
    @limit
    def handleCustomScan(message):
        msg = bot.send_message(message.chat.id, "📅 Nhập ngày bắt đầu quét (Định dạng: DD/MM/YYYY\nVD: 01/04/2026):")
        bot.register_next_step_handler(msg, processDateStep, bot)

    @bot.message_handler(func=lambda m: m.text == "📢 Bật tắt thông báo hằng tuần")
    @limit
    def handleToggleCourse(message):
        chatId = message.chat.id
        _, resMsg = teleFunc.handleToggleDeadlineNotify(chatId)
        bot.send_message(chatId, resMsg, parse_mode="HTML")

    @bot.message_handler(commands=['login'])
    @bot.message_handler(func=lambda m: m.text == "🔑 Đăng ký")
    @limit
    def handleRegister(message):
        if not utils.PORTAL_ENABLED:
            bot.send_message(message.chat.id, utils.PORTAL_PAUSED_MESSAGE, reply_markup=mainMenu(message.chat.id))
            return
        msg = bot.send_message(message.chat.id, "🔑 <b>Bắt đầu đăng ký:</b>\n\nBạn vui lòng nhập <b>MSSV</b> của mình nhé:", parse_mode="HTML")
        bot.register_next_step_handler(msg, processMssvStep, bot)

    @bot.message_handler(func=lambda m: m.text == "📩 Góp ý/Báo lỗi")
    def handleFeedbackRequest(message):
        msg = bot.send_message(message.chat.id, "😊 Bạn có thể nhập nội dung góp ý tại đây (Bạn có 60 giây để nhập):")
        utils.startStepTimeout(bot, message.chat.id)
        bot.register_next_step_handler(msg, processFeedback, bot)

    @bot.message_handler(func=lambda m: m.text == "🛠️ Kiểm tra hệ thống")
    @limit
    def handleStatus(message):
        msgWait = bot.send_message(message.chat.id, "⏳ Đang chờ xử lý...", disable_notification=True)
        try:
            task.systemStatusTask.delay(message.chat.id, msgWait.message_id)
        except Exception as e:
            utils.log("ERROR", f"Lỗi đẩy task kiểm tra hệ thống: {e}")
            try:
                bot.edit_message_text(
                    "❌ Không thể đưa yêu cầu vào hàng đợi. Bạn thử lại nhé.",
                    message.chat.id,
                    msgWait.message_id
                )
            except Exception as e:
                utils.log("ERROR", f"Lỗi báo trạng thái kiểm tra hệ thống: {e}")


    @bot.message_handler(func=lambda m: m.text == "💰 Donate")
    @limit
    def handleDonateMenu(message):
        markup = types.InlineKeyboardMarkup(row_width=2)
        markup.add(
            types.InlineKeyboardButton("20k VNĐ", callback_data="donate_20000"),
            types.InlineKeyboardButton("50k VNĐ", callback_data="donate_50000"),
            types.InlineKeyboardButton("100k VNĐ", callback_data="donate_100000"),
            types.InlineKeyboardButton("200k VNĐ", callback_data="donate_200000"),
            types.InlineKeyboardButton("✏️ Số tiền tùy chọn", callback_data="donate_custom")
        )
        bot.send_message(
            message.chat.id, 
            "☕ <b>ỦNG HỘ PHÁT TRIỂN BOT</b>\n\nSự ủng hộ của bạn giúp mình có thêm chi phí duy trì server và phát triển các tính năng mới cho Bot UTH.\nVui lòng chọn số tiền bạn muốn donate dưới đây:", 
            parse_mode="HTML", 
            reply_markup=markup
        )

    @bot.callback_query_handler(
        func=lambda call: call.data.startswith("retention_keep_")
    )
    def handle_retention_keep(call):
        retention_service.confirm_retention(bot, call)

    @bot.callback_query_handler(
        func=lambda call: call.data.startswith("retention_delete_")
    )
    def handle_retention_delete(call):
        retention_service.delete_user_by_request(bot, call)

    @bot.callback_query_handler(func=lambda call: call.data.startswith('done_'))
    def onMarkDone(call):
        handleMarkDone(bot, call)

    @bot.callback_query_handler(func=lambda call: call.data.startswith('undone_'))
    def onMarkUndone(call):
        handleMarkUndone(bot, call)


    admin_handlers.register_admin_handlers(bot)

    @bot.callback_query_handler(func=lambda call: call.data.startswith('donate_'))
    def onDonateCallback(call):
        chatId = call.message.chat.id
        action = call.data.split('_')[1]
        
        if action == "custom":
            bot.answer_callback_query(call.id)
            msg = bot.send_message(chatId, "💰 Nhập số tiền muốn donate (Ví dụ: 30000):")
            utils.startStepTimeout(bot, chatId)
            bot.register_next_step_handler(msg, processCustomDonateAmount, bot)
        else:
            try:
                amount = int(action)
                bot.answer_callback_query(call.id)
                dispatchWithStatus(bot, chatId, task.donateTask, call.from_user.username, amount)
                bot.edit_message_reply_markup(chatId, call.message.message_id, reply_markup=None)
            except Exception as e:
                utils.log("ERROR", f"Lỗi xử lý callback donate: {e}")

    @bot.callback_query_handler(
        func=lambda call: bool(call.data) and call.data.startswith("mute_portal_date_")
    )
    def onMutePortalDate(call):
        if not utils.PORTAL_ENABLED and not portalService.hasPortalToken(call.from_user.id):
            bot.answer_callback_query(call.id, utils.PORTAL_PAUSED_MESSAGE)
            return
        handleMutePortalDate(call, bot)

    @bot.message_handler(func=lambda m: True)
    @limit
    def handleUnknown(message):
        bot.reply_to(message, "⚠️ Lệnh này mình chưa hiểu, bạn vui lòng sử dụng các nút ở menu nhé!", reply_markup=mainMenu(message.chat.id))

def processMssvStep(message, bot):
    if not utils.PORTAL_ENABLED:
        bot.send_message(message.chat.id, utils.PORTAL_PAUSED_MESSAGE, reply_markup=mainMenu(message.chat.id))
        return
    mssv = message.text
    if not mssv or len(mssv) < 5:
        bot.reply_to(message, "Mã số sinh viên có vẻ chưa đúng, bạn vui lòng nhập lại nhé.")
        return
    msg = bot.send_message(message.chat.id, f"✅ Đã nhận MSSV: <code>{mssv}</code>\n\nTiếp theo, bạn hãy nhập <b>Mật khẩu Portal</b> nha:", parse_mode="HTML")
    bot.register_next_step_handler(msg, processPasswordStep, bot, mssv)

def processPasswordStep(message, bot, mssv):
    if not utils.PORTAL_ENABLED:
        bot.send_message(message.chat.id, utils.PORTAL_PAUSED_MESSAGE, reply_markup=mainMenu(message.chat.id))
        return
    pwd = message.text
    dispatchWithStatus(bot, message.chat.id, task.registrationTask, mssv, pwd)

def processCustomDate(message, bot):
    utils.cancelStepTimeout(message.chat.id)
    if not utils.PORTAL_ENABLED and not portalService.hasPortalToken(message.chat.id):
        bot.send_message(message.chat.id, utils.PORTAL_PAUSED_MESSAGE, reply_markup=mainMenu(message.chat.id))
        return
    try:
        dateStr = message.text
        datetime.strptime(dateStr, "%d/%m/%Y")
        dispatchWithStatus(bot, message.chat.id, task.portalTask, dateStr)
    except ValueError:
        bot.send_message(message.chat.id, "❌ Định dạng ngày chưa đúng!\nHãy nhập theo kiểu: <b>DD/MM/YYYY</b> (ví dụ: 20/03/2026).", parse_mode="HTML")
    except Exception as e:
        utils.log("ERROR", f"Lỗi processCustomDate: {e}")

def processDateStep(message, bot):
    try:
        startDateStr = message.text
        datetime.strptime(startDateStr, "%d/%m/%Y")
        msg = bot.send_message(message.chat.id, "⏳ Bạn muốn quét trong bao nhiêu ngày tới? (VD: 14):")
        bot.register_next_step_handler(msg, processDaysStep, startDateStr, bot)
    except ValueError:
        bot.send_message(message.chat.id, "❌ Sai định dạng ngày rồi bạn ơi! Bấm lại nút để làm lại nhé.")

def processDaysStep(message, startDateStr, bot):
    try:
        numDays = int(message.text)
        if numDays <= 0:
            raise ValueError("Số ngày phải lớn hơn 0")
        dispatchWithStatus(bot, message.chat.id, task.customDeadlineTask, startDateStr, numDays)
    except ValueError:
        bot.send_message(message.chat.id, "❌ Số ngày phải là số nguyên dương!")

def processFeedback(message, bot):
    utils.cancelStepTimeout(message.chat.id)
    teleFunc.handleSendFeedback(bot, message, adminId)

def updateCourceStatus(message, status_str):
    url = next((e.url for e in (message.entities or []) if e.type == "text_link"), None)

    lines = (message.text or "").split("\n")
    title = lines[0].replace("🔔", "").strip() if lines else ""
    safe_title = html.escape(title)
    if url:
        title_html = f"<a href='{url}'><b>{safe_title}</b></a>"
    else:
        title_html = f"<b>{safe_title}</b>"

    course = ""
    due = ""
    for line in lines[1:]:
        if line.startswith("📚 Môn:"):
            course = line.replace("📚 Môn:", "").strip()
        elif line.startswith("⏰ Hạn:"):
            due = line.replace("⏰ Hạn:", "").strip()

    return (
        f"🔔 {title_html}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📝 <b>Trạng thái:</b> {status_str}\n"
        f"📚 <b>Môn:</b> {html.escape(course)}\n"
        f"⏰ <b>Hạn:</b> <code>{html.escape(due)}</code>"
    )

def handleMarkDone(bot, call):
    chatId = call.message.chat.id
    taskId = call.data.split('_')[1]
    if db.markTaskCompleted(chatId, taskId):
        new_text = updateCourceStatus(call.message, "✅ Đã xong")
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("❌ Đánh dấu chưa xong", callback_data=f"undone_{taskId}"))
        try:
            bot.edit_message_text(new_text, chatId, call.message.message_id, parse_mode="HTML", reply_markup=markup)
        except: pass
        bot.answer_callback_query(call.id, "✅ Tuyệt vời! Đã ghi nhận bạn hoàn thành bài tập.")

def handleMarkUndone(bot, call):
    chatId = call.message.chat.id
    taskId = call.data.split('_')[1]
    if db.unmarkTaskCompleted(chatId, taskId):
        new_text = updateCourceStatus(call.message, "❌ Chưa xong")
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("✅ Đánh dấu hoàn thành", callback_data=f"done_{taskId}"))
        try:
            bot.edit_message_text(new_text, chatId, call.message.message_id, parse_mode="HTML", reply_markup=markup)
        except: pass
        bot.answer_callback_query(call.id, "❌ Đã chuyển trạng thái về chưa hoàn thành.")

def processCustomDonateAmount(message, bot):
    utils.cancelStepTimeout(message.chat.id)
    try:
        amount = int(message.text.strip())
        if amount < 2000:
            bot.send_message(message.chat.id, "⚠️ Số tiền tối thiểu để tạo mã QR là 2.000 VNĐ.")
            return
        dispatchWithStatus(bot, message.chat.id, task.donateTask, message.from_user.username, amount)
    except ValueError:
        bot.send_message(message.chat.id, "❌ Số tiền phải là số nguyên dương! Vui lòng bấm lại nút Donate để làm lại.")

def handleMutePortalDate(call, bot):
    if (not call.message
        or call.message.chat.type != "private"
        or call.message.chat.id != call.from_user.id):
        bot.answer_callback_query(call.id, "Nút này chỉ dùng trong cuộc trò chuyện riêng của bạn.",)
        return

    try:
        dateStr = call.data.removeprefix("mute_portal_date_")
        targetDate = datetime.strptime(dateStr, "%Y-%m-%d").date()
    except ValueError:
        bot.answer_callback_query(call.id, "Ngày lịch không hợp lệ.")
        return

    today = datetime.now().date()

    if targetDate != today:
        bot.answer_callback_query(call.id, "Nút này chỉ tắt nhắc lịch của ngày hôm nay.")
        return

    try:
        success = redisManager.mutePortalDate(call.from_user.id,targetDate)
    except Exception as exc:
        utils.log("ERROR", f"Không thể mute lịch cho {call.from_user.id}: {exc}")
        success = False

    if not success:
        bot.answer_callback_query(call.id, "Không thể tắt nhắc lịch. Bạn thử lại nhé.")
        return

    bot.answer_callback_query(call.id, "Đã tắt nhắc lịch hôm nay")
