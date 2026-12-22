from datetime import date, datetime, time, timedelta, timezone
from dataclasses import dataclass
from html import unescape
import re
from unicodedata import category
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo


PORTAL_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
MOODLE_HOSTS = {"course": "courses.ut.edu.vn", "thnn": "thnn.ut.edu.vn"}
URL_FIELDS = {
    "/course/view.php": {"id": r"[1-9][0-9]{0,18}", "idnumber": r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}"},
    "/mod/assign/view.php": {"id": r"[1-9][0-9]{0,18}"},
    "/mod/quiz/view.php": {"id": r"[1-9][0-9]{0,18}"},
}

PRIVATE_TEXT = re.compile(r"https?://\S+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", re.IGNORECASE)


def clean_text(value, limit=240):
    if not isinstance(value, str):
        return ""
    text = re.sub(r"<[^>]*>", " ", unescape(value))
    text = PRIVATE_TEXT.sub(" ", text)
    text = "".join(
        char if char.isprintable() and category(char) != "So" and char not in "\ufe0e\ufe0f\u20e3" else " "
        for char in text
    )
    return " ".join(text.split())[:limit]


def clean_url(value, *, hosts, paths, section=None):
    if not isinstance(value, str) or len(value) > 4096:
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or parsed.netloc not in hosts
                or parsed.path not in paths):
            return None
        fields = parse_qs(parsed.query, max_num_fields=30, keep_blank_values=True)
    except ValueError:
        return None
    pairs = []
    for key, pattern in URL_FIELDS[parsed.path].items():
        values = fields.get(key)
        if values is not None:
            if len(values) != 1 or not re.fullmatch(pattern, values[0]):
                return None
            pairs.append((key, values[0]))
    if len(pairs) != 1:
        return None
    key, identifier = pairs[0]
    if key == "idnumber" and (not section or not identifier.casefold().endswith(section.casefold())):
        return None
    return urlunsplit(("https", parsed.netloc, parsed.path, urlencode(pairs), ""))


def _calendar_time(name, value):
    if isinstance(value, datetime):
        return [name, {}, "date-time", value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")]
    return [name, {}, "date", value.isoformat()]


def _clock(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{2}:[0-9]{2}(?::[0-9]{2})?", value):
        raise ValueError
    return time.fromisoformat(value)


def _id(value):
    if type(value) is int and value > 0:
        return str(value)
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value):
        return value
    return None


def _event(external_id, identity, title, start, *, color, categories, end=None, location=None,
           description=None, url=None, transparent=False):
    uid = str(uuid5(UUID(external_id), identity))
    properties = [
        ["uid", {}, "text", uid],
        ["summary", {}, "text", title],
        _calendar_time("dtstart", start),
        ["categories", {}, "text", *categories],
        ["color", {}, "text", color],
    ]
    if end is not None:
        properties.append(_calendar_time("dtend", end))
    for name, kind, value in (
        ("location", "text", location), ("description", "text", description), ("url", "uri", url),
        ("transp", "text", "TRANSPARENT" if transparent else None),
    ):
        if value:
            properties.append([name, {}, kind, value])
    return uid, {"component": ["vevent", properties, []]}


@dataclass(frozen=True)
class PortalEvent:
    id_uid: str | None
    slot_uid: str | None
    event: dict


def portal_observation(external_id, item, *, expected_day=None):
    try:
        raw_day = item.get("ngayBatDauHoc")
        day = datetime.strptime(raw_day, "%d/%m/%Y").date() if raw_day else expected_day
        if not isinstance(day, date) or (expected_day is not None and day != expected_day):
            return None
        start = datetime.combine(day, _clock(item.get("tuGio")), PORTAL_TZ)
        end = datetime.combine(day, _clock(item.get("denGio")), PORTAL_TZ)
        title = clean_text(item.get("tenMonHoc"))
        if end <= start or not title:
            return None
    except (TypeError, ValueError):
        return None
    record_id = _id(item.get("id"))
    section = clean_text(item.get("maLopHocPhan"))
    first, last = item.get("tuTiet"), item.get("denTiet")
    identity = f"portal:id:{record_id}" if record_id else None
    slot = None
    if section and type(first) is int and type(last) is int and 0 < first <= last:
        slot = f"portal:period:{section}:{day.isoformat()}:{first}:{last}"
    if identity is None and slot is None:
        return None
    room = clean_text(item.get("tenPhong"))
    campus = clean_text(item.get("coSoToDisplay"))
    location = room or campus
    if room and campus and campus.casefold() not in room.casefold():
        location = f"{room}, {campus}"
    suspended = item.get("isTamNgung") is True
    url = clean_url(item.get("link"), hosts=MOODLE_HOSTS.values(), paths=("/course/view.php",), section=section)
    uid, event = _event(
        external_id, identity or slot, f"[Tạm ngưng] {title}" if suspended else title, start,
        end=end, location=location, url=url, transparent=suspended,
        color="crimson" if suspended else "royalblue",
        categories=["Lịch học", "Tạm ngưng"] if suspended else ["Lịch học"],
        description="Buổi học này đã được Portal đánh dấu tạm ngưng." if suspended else None,
    )
    return PortalEvent(uid if identity else None, str(uuid5(UUID(external_id), slot)) if slot else None, event)


def moodle_display_time(stamp):
    # The Telegram deadline list displays Moodle timestamps 30 minutes earlier.
    return datetime.fromtimestamp(stamp, PORTAL_TZ) - timedelta(minutes=30)


def deadline_event(external_id, item, system):
    module = item.get("modulename")
    record_id = _id(item.get("id"))
    title = clean_text(item.get("name")) or clean_text(item.get("activityname")) or "Sự kiện Moodle"
    stamp = item.get("timesort")
    if system not in MOODLE_HOSTS or not record_id or type(stamp) is not int or stamp <= 0:
        return None
    try:
        local = datetime.fromtimestamp(stamp, PORTAL_TZ)
        day = local.date()
        end = day + timedelta(days=1)
    except (ValueError, OverflowError, OSError):
        return None
    course = item.get("course")
    name = clean_text(course.get("fullname")) if isinstance(course, dict) else ""
    path = f"/mod/{module}/view.php"
    url = clean_url(item.get("url"), hosts=(MOODLE_HOSTS[system],), paths=(path,)) if path in URL_FIELDS else None
    categories = ["Deadline"]
    if module == "quiz":
        categories.append("Quiz")
    elif module == "assign":
        categories.append("Bài tập")
    title = re.sub(r"^(?:\[(?:[01]\d|2[0-3]):[0-5]\d\]\s*)+", "", title) or "Sự kiện Moodle"
    uid, event = _event(
        external_id, f"moodle:{system}:{record_id}", f"[{local:%H:%M}] {title}", day, end=end,
        color="darkorange", categories=categories, transparent=True,
        description=f"Học phần: {name}" if name else None, url=url,
    )
    # Keep the exact LMS instant locally alongside the date-only calendar projection.
    event["timesort"] = stamp
    return uid, event
