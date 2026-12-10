# Đăng ký lịch ICS

UTHCalendar quản lý một lịch tổng hợp cho mỗi người dùng qua management API của icsd. icsd lưu sự kiện và phát hành feed. Tích hợp bám OpenAPI v1 draft của [icsd tại commit 92fac56](https://github.com/vanphat111-lab/icsd/blob/92fac56/docs/openapi.yaml).

## Kiểm thử tự động

Chạy từ thư mục UTHCalendar trong môi trường Python đã cài `requirements.txt`.

```sh
python -m unittest discover -s tests -p '*_test.py'
```

Để chạy thêm các bài tích hợp, build từ checkout icsd tại commit `92fac56` và đưa `initdb`, `pg_ctl` vào `PATH`.

```sh
go -C /duong/dan/toi/icsd build -o /tmp/uth-icsd ./cmd/icsd
ICS_TEST_BINARY=/tmp/uth-icsd python -m unittest discover -s tests -p '*_test.py'
```

Bộ test tự mở PostgreSQL và icsd trên loopback, dùng database tạm và dữ liệu giả lập. Không cần Telegram token hoặc tài khoản trường.

## Thử menu Telegram bằng Docker Compose

1. Dùng bot Telegram và database riêng trên máy thử nghiệm. Các service hiện có tên container cố định, nên tránh chạy cạnh stack thật trên cùng Docker daemon. Ghép các biến trong `.env.ics.example` với cấu hình bot thử nghiệm trong `.env`.
2. Dùng [YAML mẫu của icsd](https://github.com/vanphat111-lab/icsd/blob/92fac56/deploy/icsd.example.yaml) làm `icsd.yaml`. Tạo producer key riêng với ít nhất 256 bit entropy. Đưa khóa vào `ICS_PRODUCER_KEY` và SHA-256 dạng hex của khóa vào `secret_hash` trong YAML. Giữ các file cấu hình chứa bí mật ngoài Git. Đặt `feed_base_url` thành origin HTTPS dành riêng cho feed.
3. Đặt `ICS_API_URL=http://icsd:8081`. Hai công tắc nguồn bật trong bảng ICS của từng người dùng.
4. Build image từ nhánh đang kiểm thử và bật profile `ics`.

```sh
docker build -t vanphat111/uth-calendar:latest .
docker compose --profile ics config --quiet
docker compose --profile ics up -d uth_bot worker_low icsd
docker compose --profile ics logs -f uth_bot worker_low icsd
```

Sau khi bot báo PostgreSQL đã sẵn sàng, thêm bản ghi test cho Telegram ID của chat riêng. Dùng ID của chính bạn trên bot thử nghiệm. Lệnh này đặt hai công tắc thông báo trường thành `FALSE`.

```sh
read -r ICS_TEST_CHAT_ID
docker compose exec -T uth_db sh -c \
  'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v chat_id="$1"' \
  sh "$ICS_TEST_CHAT_ID" <<'SQL'
INSERT INTO users (chat_id, uth_user, uth_pass, notify_enabled, notify_deadline)
VALUES (:'chat_id', 'synthetic', 'synthetic', FALSE, FALSE)
ON CONFLICT (chat_id) DO NOTHING;
SQL
```

Với bài thử dùng fixture, giữ Celery Beat dừng và bật hai nguồn từ đoạn lệnh bên dưới. Lệnh dùng chat ID đã nhập ở trên và đưa fixture vào cùng điểm nhận dữ liệu với các lượt đọc Portal/Moodle.

```sh
docker compose exec -T worker_low python - "$ICS_TEST_CHAT_ID" <<'PY'
from datetime import datetime, timedelta, timezone
import sys

from ics.mapper import PORTAL_TZ
from ics.observations import observe_deadlines, observe_portal
from ics.sync import process_subscription, set_source

chat_id = sys.argv[1]
set_source(chat_id, "portal", True)
set_source(chat_id, "deadline", True)
process_subscription(chat_id)
now = datetime.now(timezone.utc)
tomorrow = now.astimezone(PORTAL_TZ).date() + timedelta(days=1)
observe_portal(chat_id, [{
    "id": 1, "ngayBatDauHoc": tomorrow.strftime("%d/%m/%Y"),
    "tenMonHoc": "Buổi học mẫu", "tuGio": "07:00", "denGio": "09:15",
}], now)
observe_deadlines(chat_id, [{
    "id": 1, "eventtype": "due", "modulename": "assign", "activityname": "Bài tập mẫu",
    "timesort": int((now + timedelta(days=1)).timestamp()),
}], now, "course")
PY
```

Bấm **Tải lại trạng thái** sau khi worker xử lý batch. Dùng **Xem/copy link** để thêm feed vào ứng dụng lịch. Feed có một buổi học và một hạn nộp từ fixture. **Đổi link** và **Xóa lịch và thu hồi link** cho phép kiểm tra link cũ bị thu hồi.

Profile `ics` chỉ publish feed qua loopback. Cấu hình reverse proxy HTTPS cho đường dẫn `/feeds/` tới listener đó. Tắt access log chứa đường dẫn feed vì URL là bearer credential. Cổng management `8081` nằm trong mạng Docker, chỉ `worker_low` nhận producer key. Nếu image icsd theo commit chưa có sẵn trong registry, build commit đó tại checkout icsd và trỏ `ICSD_IMAGE` tới local image.

Cả hai công tắc mặc định tắt cho từng người dùng. PostgreSQL lưu thời điểm bật riêng cho Portal và Deadline trong bảng `ics_subscriptions`. Giá trị trống nghĩa là tắt. Lịch bắt đầu có sự kiện sau lần lấy dữ liệu thành công kể từ khi bật nguồn. Chỉ triển khai với nguồn đã có quyền phân phối. UTHCalendar hiện chưa có quyền phân phối dữ liệu UTH, nên việc kiểm thử dùng fixture.

## Cập nhật và thu hồi

- ICS dùng lại các lượt đọc Portal/Moodle sẵn có. Sau khi lưu sự kiện mới hoặc có thay đổi, bot giao worker đẩy batch ngay. Beat mỗi phút xử lý việc còn tồn. **Đồng bộ lại** xếp lượt làm mới các nguồn user đang bật. **Xóa lịch và thu hồi link** thử xóa ngay rồi để worker xử lý tiếp nếu chưa thể thu hồi.
- Portal dùng lịch tháng để tìm ngày có lớp trong 30 ngày sau hôm nay, kể cả qua tháng hoặc năm mới. Worker chỉ gọi lịch ngày cho ngày có lớp cần chi tiết, dùng lại dữ liệu gần đây và ưu tiên bảy ngày gần nhất. ICS xuất từ lịch ngày có đủ giờ, giữ UID khi ghép duy nhất theo ID hoặc lớp học phần, ngày và cặp tiết. Các bản trùng từ khóa dự phòng cũ chỉ được dọn sau khi đối chiếu với feed hiện tại.
- Moodle xuất hạn nộp bài và hạn đóng quiz. Cron làm mới khoảng 14 ngày tới hằng ngày và 90 ngày tới theo nhóm user luân phiên mỗi tuần. Mỗi hệ thống nhận một POST chứa các tháng cần làm mới, dùng lại các tháng hợp lệ bot vừa đọc. Các lượt quét nền không lấy lại quá khứ.
- PostgreSQL lưu các ngày/tháng đã đọc hợp lệ và việc lấy nguồn còn chờ. Lượt đọc rỗng, lỗi xác thực, lỗi mạng, tháng thiếu dữ liệu và ngày nằm ngoài phạm vi quét không xóa sự kiện đã phát hành.
- Link trong VEVENT chỉ lấy từ các URL Moodle HTTPS và route đã xác nhận. Chỉ giữ một ID tài nguyên của môn hoặc bài. Tên giảng viên, thời tiết, ghi chú nguồn, ảnh và thông tin xác thực nằm ngoài feed.
- Cron thông báo hiện tại giữ lịch cũ. Cron ICS lấy Portal **21:00–23:00**, lấy Moodle **23:00–00:45** và xử lý phần Moodle còn tồn **13:30–16:00**, giờ Việt Nam. Lượt lấy nguồn ICS chờ qua khung bảo trì **01:00–04:00**. Beat chỉ xếp tối đa bốn lượt lấy nguồn mỗi phút vào `low_priority`, dùng khóa và khoảng nghỉ theo host cho lượt ICS phát sinh. Công việc quá khung được giữ lại cho khung sau.
- Tắt nguồn dừng cập nhật và giữ nội dung đã xuất bản. Xóa lịch thu hồi link. Xóa tài khoản ghi yêu cầu thu hồi bền vững trong transaction xóa cục bộ, kể cả khi ICS đang tắt. Duy trì worker, icsd và cấu hình producer cũ đến khi hàng đợi thu hồi đã xử lý xong. Khách có thể còn thấy dữ liệu đã tải tới lần làm mới tiếp theo.
- Khi log có mã `ics_revocation_needs_review`, calendar vẫn tồn tại sau nhiều lần thử xóa. Kiểm tra producer và trạng thái dịch vụ. Sau khi xử lý nguyên nhân, đặt lại `delete_attempts=0` và `retry_at=NOW()` cho yêu cầu tương ứng trong `ics_revocations` để worker thử tiếp. Các lỗi khi mới đọc trạng thái calendar chỉ làm lùi thời điểm kiểm tra.
- Link đăng ký chỉ hiện khi người dùng bấm **Xem/copy link** trong chat riêng. Bot cảnh báo trước khi kích hoạt hoặc đổi link. Tốc độ cập nhật, màu sự kiện và cách hiển thị tiêu đề tùy ứng dụng lịch.
