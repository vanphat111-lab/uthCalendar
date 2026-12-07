# Copyright (C) 2026 vanphat111 <phathovan14122006@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
# portalService.py

import base64
from datetime import datetime, timedelta
import json
import time
import database as db
import utils
import redisManager

# session = requests.Session(impersonate="chrome110")

def verifyUthCredentials(user, password):
    try:
        fakeCaptcha = utils.generateFakeCaptcha()
        url = f"https://portal.ut.edu.vn/api/v1/user/login?g-recaptcha-response={fakeCaptcha}" 

        r = utils.safeRequest("POST", url, json={"username": user, "password": password})
        if r is None:
            return False, "Không thể kết nối đến máy chủ trường (Hết thời gian chờ). Vui lòng thử lại sau."

        if r.status_code == 500:
            utils.log("ERROR", "Máy chủ Portal trường trả mã 500 (Mất kết nối backend/API)")
            return False, "Máy chủ cổng trường đang gặp sự cố kết nối nội bộ (Mã lỗi 500). Vui lòng thử lại sau ít phút."

        if r.status_code in (502, 503, 504):
            utils.log("WARN", f"Máy chủ Portal trường bảo trì/quá tải ({r.status_code})")
            return False, f"Cổng đào tạo trường đang bảo trì hoặc quá tải (Mã HTTP: {r.status_code})."

        try:
            data = r.json()
        except Exception:
            utils.log("ERROR", f"Server không trả về JSON. Mã lỗi HTTP: {r.status_code}. Nội dung: {r.text[:500]}")
            return False, f"Phản hồi từ cổng trường không hợp lệ (Mã HTTP: {r.status_code})."

        utils.log("INFO", f"Portal trả về: {data.get('message')}")
        
        if r.status_code == 200 and data.get("token"): 
            return True, "Thành công"

        school_msg = data.get("message") or "Sai thông tin đăng nhập"
        return False, school_msg
    except Exception as e: 
        utils.log("ERROR", f"Lỗi verifyUthCredentials: {e}", exc_info=True)
        return False, "Lỗi kết nối máy chủ trường."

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


def hasPortalToken(chatId):
    return bool(redisManager.getSession(chatId, 'portal'))


def setPortalToken(chatId, rawToken, default_expire=7200):
    if not rawToken:
        return False, "❌ Token không được để trống."

    token = str(rawToken).strip().strip('"').strip("'")
    if token.lower().startswith("bearer "):
        token = token[7:].strip()

    try:
        payload = _parse_jwt_payload(token)
    except Exception:
        return False, "❌ Token không đúng định dạng JWT."

    exp = payload.get("exp")
    ttl = default_expire
    if isinstance(exp, (int, float)):
        remaining = int(exp) - int(time.time())
        if remaining <= 0:
            return False, "❌ Token đã hết hạn. Vui lòng lấy token mới."
        ttl = max(60, min(remaining, default_expire))

    try:
        redisManager.saveSession(chatId, 'portal', token, expire=ttl)
        return True, "✅ Đã lưu token Portal thành công. Bạn có thể xem lịch học ngay bây giờ."
    except Exception as exc:
        utils.log("ERROR", f"Lỗi lưu token thủ công cho {chatId}: {exc}")
        return False, "❌ Không thể lưu token vào Redis. Vui lòng thử lại."


def get_classes_by_week(chat_id, user, password, targetDate):
    try:
        date_obj = datetime.strptime(targetDate, "%d/%m/%Y")
        iso_date = date_obj.strftime("%Y-%m-%d")

        tk = getValidPortalToken(chat_id, user, password)
        if not tk:
            if not utils.PORTAL_ENABLED or not user or not password:
                return False, "TOKEN_REQUIRED:Chưa có token Portal hợp lệ. Hãy lấy token bằng tools/get_token.py rồi gửi /settoken <jwt>."
            return False, "TOKEN_REQUIRED:Đăng nhập tự động thất bại. Hãy lấy token thủ công rồi gửi /settoken <jwt>."

        headers = {
            "authorization": f"Bearer {tk}",
            "Referer": "https://portal.ut.edu.vn/calendar",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
            "accept": "application/json, text/plain, */*"
        }

        url = f"https://portal.ut.edu.vn/api/v1/lichhoc/lichTuan?date={iso_date}"
        res = utils.safeRequest("GET", url, headers=headers)

        if res is None:
            return False, "Không thể kết nối đến máy chủ trường (Hết thời gian chờ). Vui lòng thử lại sau."

        if res.status_code == 401:
            if not utils.PORTAL_ENABLED or not user or not password:
                redisManager.deleteSession(chat_id, 'portal')
                return False, "TOKEN_REQUIRED:Token Portal đã hết hạn hoặc bị từ chối. Vui lòng gửi /settoken <jwt> để cập nhật token mới."

            utils.log("WARN", f"Token của {chat_id} bị Invalid khi lấy lịch tuần. Đang login lại...")
            tk = redisManager.loginAndSaveToken(chat_id, user, password)
            if not tk:
                redisManager.deleteSession(chat_id, 'portal')
                return False, "TOKEN_REQUIRED:Làm mới phiên đăng nhập thất bại. Vui lòng gửi /settoken <jwt> để cập nhật token mới."

            headers["authorization"] = f"Bearer {tk}"
            res = utils.safeRequest("GET", url, headers=headers)
            if res is None:
                return False, "Không thể kết nối đến máy chủ trường sau khi làm mới phiên."
            if res.status_code == 401:
                redisManager.deleteSession(chat_id, 'portal')
                return False, "TOKEN_REQUIRED:Token Portal đã hết hạn hoặc bị từ chối. Vui lòng gửi /settoken <jwt> để cập nhật token mới."

        if res.status_code == 500:
            utils.log("ERROR", "Máy chủ Portal trả mã 500 khi lấy lịch tuần")
            return False, "Máy chủ cổng trường đang gặp sự cố kết nối nội bộ (Mã lỗi 500). Vui lòng thử lại sau ít phút."

        if res.status_code in (502, 503, 504):
            return False, f"Cổng đào tạo trường đang bảo trì hoặc quá tải (Mã HTTP: {res.status_code})."

        if res.status_code == 200:
            data = res.json().get("body", [])
            return data, None

        return False, f"Lỗi không xác định từ máy chủ trường (Mã: {res.status_code})"

    except Exception as e:
        utils.log("ERROR", f"Lỗi get_classes_by_week: {e}", exc_info=True)
        return False, "Lỗi hệ thống không xác định khi lấy lịch tuần."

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
    isValid, reason = verifyUthCredentials(mssv, password)

    if not isValid:
        utils.log("WARN", f"User {chatId} đăng ký thất bại: {reason}")
        return False, reason

    encryptedUser = utils.encryptData(mssv)
    encryptedPassword = utils.encryptData(password)

    saved = db.upsertUserCredentials(
        chatId,
        encryptedUser,
        encryptedPassword
    )

    if not saved:
        utils.log("ERROR", f"Không thể lưu tài khoản của user {chatId}")
        return False, "Lỗi cơ sở dữ liệu: Không thể lưu tài khoản."

    utils.log("SUCCESS", f"User {chatId} đã đăng ký thành công")
    return True, "🎉 <b>Đăng ký thành công!</b> Mình sẽ tự động nhắc lịch cho bạn."


def getValidPortalToken(chatId, rawUser=None, rawPass=None):
    cachedToken = redisManager.getSession(chatId, 'portal')
    if cachedToken:
        return cachedToken

    if not utils.PORTAL_ENABLED or not rawUser or not rawPass:
        return None

    try:
        fakeCaptcha = utils.generateFakeCaptcha()
        url = f"https://portal.ut.edu.vn/api/v1/user/login?g-recaptcha-response={fakeCaptcha}"
        r = utils.safeRequest("POST", url, json={"username": rawUser, "password": rawPass})
        if r is None or r.status_code != 200:
            return None

        try:
            res_data = r.json()
        except Exception:
            utils.log("ERROR", f"Server không trả về JSON. Mã lỗi HTTP: {r.status_code}. Nội dung: {r.text[:500]}")
            return None

        token = res_data.get("token")
        utils.log("INFO", f"Portal trả về: {res_data.get('message')}")
        if token:
            redisManager.saveSession(chatId, 'portal', token, expire=7200)
            return token
    except Exception as e:
        utils.log("ERROR", f"Lỗi Server Portal: {e}", exc_info=True)
    return None

def formatCalendarMessage(chatId, dateStr, isAuto=False):
    u = db.getUserCredentials(chatId)
    if not u and not hasPortalToken(chatId):
        return "Bạn chưa đăng ký tài khoản hoặc chưa nạp token (/settoken <jwt>)!"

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
    if not u and not hasPortalToken(chat_id):
        return "⚠️ Bạn chưa đăng ký tài khoản hoặc chưa nạp token (/settoken <jwt>)!"

    raw_user = utils.decryptData(u['uth_user']) if u else None
    raw_pass = utils.decryptData(u['uth_pass']) if u else None
    
    now = datetime.strptime(startDateStr, "%d/%m/%Y")
    monday = now - timedelta(days=now.weekday())

    data, error = get_classes_by_week(chat_id, raw_user, raw_pass, startDateStr)
    
    if data is False:
        return f"❌ <b>Có lỗi xảy ra:</b>\n{error}"
    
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