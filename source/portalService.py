# Copyright (C) 2026 vanphat111 <phathovan14122006@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
# portalService.py

import base64
from datetime import datetime, timedelta
import json
import math
import time

from redis.exceptions import RedisError

import portalAuth
import database as db
import utils
import redisManager

SCHEDULE_URL = "https://portal.ut.edu.vn/api/v1/lichhoc/lichTuan"


def verifyUthCredentials(user, password):
    token, message = _login(user, password)
    return bool(token), message


def _schedule_request(token, date):
    return utils.safeRequest(
        "GET",
        f"{SCHEDULE_URL}?date={date}",
        headers={
            "authorization": f"Bearer {token}",
            "Referer": "https://portal.ut.edu.vn/calendar",
        },
        allow_redirects=False,
    )


def _login(user, password, on_rate_limit=None):
    if not user or not password:
        return None, "Bạn chưa đăng ký tài khoản Portal."
    login_response = portalAuth.request_login(user, password)
    token, message = portalAuth.read_login(login_response)
    if message == portalAuth.LIMITED and on_rate_limit:
        on_rate_limit(login_response.get("retry_after"))
    if not token:
        utils.log("WARN", f"Xác thực Portal chưa thành công: {message}")
        return None, message
    if not _token_ttl(token):
        utils.log("WARN", "Portal trả token thiếu hạn dùng hợp lệ.")
        return None, portalAuth.UNEXPECTED

    return token, message


def _parse_jwt_payload(token):
    parts = token.split(".")
    if len(parts) != 3 or not all(parts):
        raise ValueError("Invalid JWT structure")

    payload_b64 = parts[1]
    padding = "=" * (-len(payload_b64) % 4)
    decoded = base64.urlsafe_b64decode(payload_b64 + padding)
    payload = json.loads(decoded.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Invalid JWT payload")
    return payload


def _token_ttl(token):
    try:
        exp = _parse_jwt_payload(token).get("exp")
        if type(exp) not in (int, float) or not math.isfinite(exp):
            return 0
        return max(0, min(7200, int(exp - time.time())))
    except (TypeError, ValueError, OverflowError):
        return 0


def _cached_token(chat_id):
    entry = redisManager.getSession(chat_id, "portal")
    if isinstance(entry, str):
        return entry or None
    if not isinstance(entry, dict) or not entry.get("encrypted_token"):
        return None
    try:
        token = utils.decryptData(entry["encrypted_token"])
        return token if _token_ttl(token) else None
    except Exception:
        utils.log("WARN", "Không đọc được phiên Portal đã lưu.")
        return None


def _save_token(chat_id, token):
    ttl = _token_ttl(token)
    if ttl:
        redisManager.saveSession(chat_id, "portal", {"encrypted_token": utils.encryptData(token)}, expire=ttl)


def hasPortalToken(chatId):
    return bool(_cached_token(chatId))


def _session(chat_id, user, password, rejected=None):
    try:
        token = _cached_token(chat_id)
        if token and token != rejected:
            return token, None
        lock = redisManager.redisClient.lock(f"portal:login:{chat_id}", timeout=85, blocking_timeout=1)
        with lock:
            token = _cached_token(chat_id)
            if token and token != rejected:
                return token, None
            if rejected:
                redisManager.deleteSession(chat_id, "portal")
            blocked = redisManager.redisClient.get(f"portal:login-status:{chat_id}")
            if blocked in (portalAuth.CHALLENGE, portalAuth.INVALID, portalAuth.LIMITED):
                return None, blocked
            token, message = _login(
                user, password, lambda header: _record_rate_limit(chat_id, header)
            )
            if token:
                _save_token(chat_id, token)
            elif message in (portalAuth.CHALLENGE, portalAuth.INVALID):
                redisManager.redisClient.set(f"portal:login-status:{chat_id}", message)
            return token, message
    except RedisError:
        return None, "Phiên Portal đang được cập nhật hoặc Redis chưa sẵn sàng. Vui lòng thử lại sau."


def _record_rate_limit(chat_id, header):
    redisManager.redisClient.set(
        f"portal:login-status:{chat_id}", portalAuth.LIMITED, ex=portalAuth.retry_delay(header)
    )


def _invalidate_token(chat_id, rejected):
    try:
        lock = redisManager.redisClient.lock(f"portal:login:{chat_id}", timeout=85, blocking_timeout=1)
        with lock:
            if _cached_token(chat_id) == rejected:
                redisManager.deleteSession(chat_id, "portal")
    except RedisError:
        utils.log("WARN", "Không thể xóa phiên Portal bị từ chối.")


def get_classes_by_week(chat_id, user, password, targetDate):
    try:
        date = datetime.strptime(targetDate, "%d/%m/%Y").date().isoformat()
        token, message = _session(chat_id, user, password)
        if not token:
            return False, message

        response = _schedule_request(token, date)
        if response is not None and response.status_code == 401:
            token, message = _session(chat_id, user, password, rejected=token)
            if not token:
                return False, message
            response = _schedule_request(token, date)
            if response is None:
                return False, "Không thể kết nối đến máy chủ trường sau khi làm mới phiên."

        if response is None:
            return False, "Không thể kết nối đến máy chủ trường (Hết thời gian chờ). Vui lòng thử lại sau."
        if response.status_code == 401:
            _invalidate_token(chat_id, token)
            return False, portalAuth.UNEXPECTED
        if response.status_code == 429:
            return False, portalAuth.LIMITED
        if response.status_code == 500:
            return False, "Máy chủ cổng trường đang gặp sự cố kết nối nội bộ (Mã lỗi 500). Vui lòng thử lại sau ít phút."
        if response.status_code in (502, 503, 504):
            return False, f"Cổng đào tạo trường đang bảo trì hoặc quá tải (Mã HTTP: {response.status_code})."
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, dict) and data.get("success") is not False:
                classes = data.get("body", [])
                if isinstance(classes, list):
                    return classes, None
        return False, f"Portal chưa trả được lịch học (HTTP {response.status_code})."
    except (ValueError, TypeError):
        return False, "Dữ liệu lịch học Portal không hợp lệ."


def getClassesByDate(chatId, user, password, targetDate):
    try:
        week_data, error = get_classes_by_week(chatId, user, password, targetDate)

        if week_data is False:
            return False, error

        classes = [c for c in week_data if c.get("ngayBatDauHoc") == targetDate]

        return classes, None

    except Exception as e:
        utils.log("ERROR", f"Lỗi getClassesByDate: {e}")
        return False, "Lỗi hệ thống không xác định. Vui lòng thử lại sau ít phút."
    
def verifyAndSaveUser(chatId, mssv, password):
    try:
        lock = redisManager.redisClient.lock(f"portal:login:{chatId}", timeout=85, blocking_timeout=1)
        with lock:
            if redisManager.redisClient.get(f"portal:login-status:{chatId}") == portalAuth.LIMITED:
                return False, portalAuth.LIMITED
            token, message = _login(mssv, password, lambda header: _record_rate_limit(chatId, header))
            if not token:
                return False, message
            if not db.upsertUserCredentials(chatId, utils.encryptData(mssv), utils.encryptData(password)):
                return False, "Lỗi cơ sở dữ liệu: Không thể lưu tài khoản."
            redisManager.deleteSession(chatId, "portal")
            redisManager.redisClient.delete(f"portal:login-status:{chatId}")
            _save_token(chatId, token)
            return True, "🎉 <b>Đăng ký thành công!</b> Mình sẽ tự động nhắc lịch cho bạn."
    except RedisError:
        return False, "Phiên Portal đang được cập nhật hoặc Redis chưa sẵn sàng. Vui lòng thử lại sau."


def getValidPortalToken(chatId, rawUser=None, rawPass=None):
    token, _ = _session(chatId, rawUser, rawPass)
    return token


def formatCalendarMessage(chatId, dateStr, isAuto=False):
    u = db.getUserCredentials(chatId)
    if not u:
        return "❌ Bạn chưa đăng ký tài khoản Portal."

    rawUser = utils.decryptData(u['uth_user']) if u else None
    rawPass = utils.decryptData(u['uth_pass']) if u else None

    classes, error = getClassesByDate(chatId, rawUser, rawPass, dateStr)
    if classes is False:
        return f"❌ {error}"
    
    if classes:
        header = f"🔔 <b>NHẮC LỊCH TỰ ĐỘNG ({dateStr})</b>\n" if isAuto else f"📅 <b>LỊCH HỌC {dateStr}</b>\n"
        msg = header + "━━━━━━━━━━━━━━━━━━\n"
        for c in classes:
            courseLink = c.get('link', 'https://courses.ut.edu.vn/')
            statusLabel = "🛑 Tạm ngưng" if c.get("isTamNgung") else "🟢 Bình thường"

            weatherLabel = ""
            target_cs = detectCampus(c)
            
            if target_cs:
                weatherData = utils.getWeatherByHour(target_cs, c['tuGio'], dateStr)
                if weatherData:
                    weatherLabel = (
                        f"\n🌡️ {target_cs} (<code>{c['tuGio']}</code>): "
                        f"{weatherData['icon']} {weatherData['temp']}°C ({weatherData['desc']})"
                    )

            msg += f"\n📘 <a href='{courseLink}'>{c['tenMonHoc']}</a>"
            msg += f"\n⏰ {c['tuGio']} - {c['denGio']}"
            msg += f"\n📍 {c['tenPhong']}"
            msg += weatherLabel
            msg += f"\n📌 {statusLabel}\n"
        msg += f"\n🔗 <a href='https://portal.ut.edu.vn/'>Portal UTH</a>"
        return msg
    else:
        return f"🎉 Ngày {dateStr} bạn được nghỉ nè!"
    
def format_week_calendar_message(chat_id, startDateStr):
    u = db.getUserCredentials(chat_id)
    if not u:
        return "❌ Bạn chưa đăng ký tài khoản Portal."

    raw_user = utils.decryptData(u['uth_user']) if u else None
    raw_pass = utils.decryptData(u['uth_pass']) if u else None
    
    now = datetime.strptime(startDateStr, "%d/%m/%Y")
    monday = now - timedelta(days=now.weekday())

    data, error = get_classes_by_week(chat_id, raw_user, raw_pass, startDateStr)
    
    if data is False:
        return f"❌ {error}"
    
    if not data:
        return f"🎉 Tuần từ {monday.strftime('%d/%m')} bạn không có lịch học nào cả. Nghỉ ngơi nhé!"

    week_data = { (monday + timedelta(days=i)).strftime("%d/%m/%Y"): [] for i in range(7) }
    
    for item in data:
        date_key = item.get("ngayBatDauHoc")
        if date_key in week_data:
            week_data[date_key].append(item)

    msg = f"📅 <b>LỊCH HỌC CẢ TUẦN</b>\n"
    msg += f"<i>(Từ {monday.strftime('%d/%m')} đến {(monday + timedelta(days=6)).strftime('%d/%m')})</i>\n"
    msg += "━━━━━━━━━━━━━━━━━━\n"

    day_names = ["Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "Chủ Nhật"]
    
    for i, (date_str, classes) in enumerate(week_data.items()):
        msg += f"\n📍 <b>{day_names[i]} ({date_str}):</b>\n"
        
        if not classes:
            msg += "   ╰ 🏝️ <i>Bạn được nghỉ</i>\n"
        else:
            for c in classes:
                status = " (🛑 <b>Tạm ngưng</b>)" if c.get("isTamNgung") else ""
                courseLink = c.get('link') or 'https://courses.ut.edu.vn/'
                
                # --- Logic xác định cơ sở dựa trên code cũ của mày ---
                target_cs = detectCampus(c)
                
                # Nhúng link vào tên môn và thêm cơ sở ở sau
                msg += f"   ╰ 📘 <code>{c['tuGio']}</code>: <a href='{courseLink}'>{c['tenMonHoc']}</a> ({target_cs}){status}\n"

    msg += "\n━━━━━━━━━━━━━━━━━━\n"
    msg += "💡 <i>Dùng 'Lịch hôm nay' để xem chi tiết phòng học và thời tiết bạn nhé!</i>"
    
    return msg

def detectCampus(class_data):
    ten_phong = str(class_data.get("tenPhong") or "")
    co_so_display = str(class_data.get("coSoToDisplay") or "")

    combined = f"{ten_phong} {co_so_display}".lower()

    if "cs1" in combined or "cơ sở 1" in combined:
        return "CS1"
    if "cs2" in combined or "cơ sở 2" in combined:
        return "CS2"
    if "cs3" in combined or "cơ sở 3" in combined:
        return "CS3"

    return "N/A"
