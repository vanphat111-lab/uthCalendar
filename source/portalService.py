# Copyright (C) 2026 vanphat111 <phathovan14122006@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
# portalService.py

import base64
from collections import defaultdict
from datetime import datetime, time as clock_time, timedelta, timezone
from html import escape
import json
import math
import time

from redis.exceptions import RedisError

import database as db
import utils
import redisManager
import uthMobile
from ics import config as ics_config

SESSION_SERVICE = "portal-mobile"


def _login(chat_id, user, password):
    if not user or not password:
        return None, "Bạn chưa đăng ký tài khoản Portal."
    token, message, retry_after = uthMobile.login(chat_id, user, password)
    if message == uthMobile.LIMITED:
        _record_rate_limit(chat_id, retry_after)
    if not token:
        utils.log("WARN", f"Xác thực Portal chưa thành công: {message}")
        return None, message
    if not _token_ttl(token):
        utils.log("WARN", "Portal trả token thiếu hạn dùng hợp lệ.")
        return None, uthMobile.UNEXPECTED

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
        return max(0, int(exp - time.time()))
    except (TypeError, ValueError, OverflowError):
        return 0


def _cached_token(chat_id):
    entry = redisManager.getSession(chat_id, SESSION_SERVICE)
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
        redisManager.saveSession(
            chat_id, SESSION_SERVICE, {"encrypted_token": utils.encryptData(token)}, expire=ttl,
        )


def hasPortalToken(chatId):
    return bool(_cached_token(chatId))


def _login_status_key(chat_id):
    return f"{SESSION_SERVICE}:login-status:{chat_id}"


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
                redisManager.deleteSession(chat_id, SESSION_SERVICE)
            blocked = redisManager.redisClient.get(_login_status_key(chat_id))
            if blocked in (uthMobile.CHALLENGE, uthMobile.INVALID, uthMobile.LIMITED, uthMobile.OTP_REQUIRED):
                return None, blocked
            token, message = _login(chat_id, user, password)
            if token:
                _save_token(chat_id, token)
            elif message == uthMobile.CHALLENGE:
                redisManager.redisClient.set(_login_status_key(chat_id), message, ex=300)
            elif message in (uthMobile.INVALID, uthMobile.OTP_REQUIRED):
                redisManager.redisClient.set(_login_status_key(chat_id), message)
            return token, message
    except RedisError:
        return None, "Phiên Portal đang được cập nhật hoặc Redis chưa sẵn sàng. Vui lòng thử lại sau."


def _record_rate_limit(chat_id, header):
    redisManager.redisClient.set(
        _login_status_key(chat_id), uthMobile.LIMITED, ex=uthMobile.retry_delay(header)
    )


def _invalidate_token(chat_id, rejected):
    try:
        lock = redisManager.redisClient.lock(f"portal:login:{chat_id}", timeout=85, blocking_timeout=1)
        with lock:
            if _cached_token(chat_id) == rejected:
                redisManager.deleteSession(chat_id, SESSION_SERVICE)
    except RedisError:
        utils.log("WARN", "Không thể xóa phiên Portal bị từ chối.")


def _get_classes(chat_id, user, password, target_date, *, daily, monthly=False):
    observed_at = datetime.now(timezone.utc) if daily and ics_config.api_url() else None
    try:
        date = datetime.strptime(target_date, "%d/%m/%Y").date()
        if monthly:
            date = date.replace(day=1)
        elif not daily:
            date -= timedelta(days=date.weekday())
        if redisManager.redisClient.get(_login_status_key(chat_id)) == uthMobile.LIMITED:
            return False, uthMobile.LIMITED
        token, message = _session(chat_id, user, password)
        if not token:
            return False, message

        def fetch(token):
            if monthly:
                return uthMobile.monthly_schedule(token, date.isoformat())
            return uthMobile.schedule(token, date.isoformat(), daily=daily)

        response = fetch(token)
        if response is not None and response.status_code == 401 and not uthMobile.is_challenge(response):
            token, message = _session(chat_id, user, password, rejected=token)
            if not token:
                return False, message
            response = fetch(token)
            if response is None:
                return False, "Không thể kết nối đến máy chủ trường sau khi làm mới phiên."

        if response is None:
            return False, "Không thể kết nối đến máy chủ trường (Hết thời gian chờ). Vui lòng thử lại sau."
        if response.status_code == 403 or uthMobile.is_challenge(response):
            return False, uthMobile.CHALLENGE
        if response.status_code == 401:
            _invalidate_token(chat_id, token)
            return False, uthMobile.UNEXPECTED
        if response.status_code == 429:
            _record_rate_limit(chat_id, response.headers.get("Retry-After"))
            return False, uthMobile.LIMITED
        if response.status_code == 500:
            return False, "Máy chủ cổng trường đang gặp sự cố kết nối nội bộ (Mã lỗi 500). Vui lòng thử lại sau ít phút."
        if response.status_code in (502, 503, 504):
            return False, f"Cổng đào tạo trường đang bảo trì hoặc quá tải (Mã HTTP: {response.status_code})."
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, dict):
                status = data.get("status")
                if status == 429:
                    _record_rate_limit(chat_id, response.headers.get("Retry-After"))
                    return False, uthMobile.LIMITED
                if data.get("success") is not True or status not in (None, 200):
                    return False, "Portal chưa trả được lịch học."
                classes = data.get("body")
                if isinstance(classes, list) and all(isinstance(item, dict) for item in classes):
                    if observed_at is not None:
                        from ics.observations import observe_portal

                        observe_portal(chat_id, classes, observed_at, expected_day=date)
                    return classes, None
        return False, f"Portal chưa trả được lịch học (HTTP {response.status_code})."
    except (ValueError, TypeError):
        return False, "Dữ liệu lịch học Portal không hợp lệ."
    except RedisError:
        return False, "Phiên Portal đang được cập nhật hoặc Redis chưa sẵn sàng. Vui lòng thử lại sau."


def get_classes_by_week(chat_id, user, password, targetDate):
    return _get_classes(chat_id, user, password, targetDate, daily=False)


def getClassesByDate(chatId, user, password, targetDate):
    return _get_classes(chatId, user, password, targetDate, daily=True)


def get_classes_by_month(chat_id, user, password, month_start):
    return _get_classes(chat_id, user, password, month_start.strftime("%d/%m/%Y"), daily=False, monthly=True)


def verifyAndSaveUser(chatId, mssv, password):
    try:
        lock = redisManager.redisClient.lock(f"portal:login:{chatId}", timeout=85, blocking_timeout=1)
        with lock:
            if redisManager.redisClient.get(_login_status_key(chatId)) == uthMobile.LIMITED:
                return False, uthMobile.LIMITED
            token, message = _login(chatId, mssv, password)
            if not token:
                return False, message
            redisManager.deleteSession(chatId, SESSION_SERVICE)
            if not db.upsertUserCredentials(chatId, utils.encryptData(mssv), utils.encryptData(password)):
                return False, "Lỗi cơ sở dữ liệu: Không thể lưu tài khoản."
            redisManager.redisClient.delete(_login_status_key(chatId))
            _save_token(chatId, token)
            return True, "🎉 <b>Đăng ký thành công!</b> Mình sẽ tự động nhắc lịch cho bạn."
    except RedisError:
        return False, "Phiên Portal đang được cập nhật hoặc Redis chưa sẵn sàng. Vui lòng thử lại sau."


def getValidPortalToken(chatId, rawUser=None, rawPass=None):
    token, _ = _session(chatId, rawUser, rawPass)
    return token


def _class_time(item, field):
    value = item.get(field)
    if isinstance(value, str):
        try:
            return clock_time.fromisoformat(value).strftime("%H:%M")
        except ValueError:
            pass
    return None


def _periods(item):
    start = item.get("tuTiet")
    end = item.get("denTiet")
    if type(start) is int and type(end) is int and 0 < start <= end:
        return f"Tiết {start}" if start == end else f"Tiết {start}–{end}"
    return "Chưa có giờ học"


def _course_link(item):
    url = item.get("link")
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        url = "https://courses.ut.edu.vn/"
    name = escape(str(item.get("tenMonHoc") or "Môn học"))
    return f'<a href="{escape(url, quote=True)}">{name}</a>'


def _class_key(item):
    code, start, end = item.get("maLopHocPhan"), item.get("tuTiet"), item.get("denTiet")
    if isinstance(code, str) and code and type(start) is int and type(end) is int:
        return code, start, end
    return None


def _complete_weekly_times(chat_id, user, password, week_data, *, ics_days=()):
    for date_str, classes in week_data.items():
        missing = [item for item in classes if not _class_time(item, "tuGio") and _class_key(item)]
        if not missing and date_str not in ics_days:
            continue

        daily_classes, _ = getClassesByDate(chat_id, user, password, date_str)
        if daily_classes is False:
            if missing:
                # Keep the weekly result usable if the daily endpoint is unavailable.
                break
            ics_days = ()
            continue

        times = defaultdict(set)
        for item in daily_classes:
            key = _class_key(item)
            start = _class_time(item, "tuGio")
            if key and start:
                times[key].add(start)
        for item in missing:
            matches = times[_class_key(item)]
            if len(matches) == 1:
                item["tuGio"] = next(iter(matches))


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
            statusLabel = "🛑 Tạm ngưng" if c.get("isTamNgung") else "🟢 Bình thường"
            start = _class_time(c, "tuGio")
            end = _class_time(c, "denGio")
            time_label = f"{start} - {end}" if start and end else _periods(c)
            weatherLabel = ""
            target_cs = detectCampus(c)
            
            if target_cs != "N/A" and start:
                weatherData = utils.getWeatherByHour(target_cs, start, dateStr)
                if weatherData:
                    weatherLabel = (
                        f"\n🌡️ {target_cs} (<code>{start}</code>): "
                        f"{weatherData['icon']} {weatherData['temp']}°C ({weatherData['desc']})"
                    )

            msg += f"\n📘 {_course_link(c)}"
            msg += f"\n⏰ {time_label}"
            if c.get("tenPhong"):
                msg += f"\n📍 {escape(str(c['tenPhong']))}"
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

    ics_days = ()
    if ics_config.api_url():
        from ics.observations import portal_days_needing_daily

        ics_days = portal_days_needing_daily(chat_id, [
            datetime.strptime(day, "%d/%m/%Y").date() for day, classes in week_data.items() if classes
        ])
    _complete_weekly_times(chat_id, raw_user, raw_pass, week_data, ics_days=ics_days)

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
                time_label = _class_time(c, "tuGio") or _periods(c)
                msg += f"   ╰ 📘 <code>{time_label}</code>: {_course_link(c)} ({detectCampus(c)}){status}\n"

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
