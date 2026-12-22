# Đồng bộ lịch UTH qua caldera-lite

UTH_Calendar lấy lịch học và hạn nộp bài. Caldera lưu sự kiện nguồn, quản lý tài khoản lịch và giao thay đổi tới từng lịch đích. Bản tích hợp dùng [caldera-lite tại commit 5c31440](https://github.com/vanphat111-lab/caldera-lite/tree/5c314405099f557715e063cbd6706d51b4fa8078).

## Phần giữ, thay và bỏ

| Chức năng | Quyết định |
|---|---|
| Thu thập Portal, Courses, THNN | Giữ lịch quét, cache độ phủ, các mốc Moodle hiển thị trên Telegram (gồm mốc mở, đóng và hạn nộp), giờ Việt Nam, UID và cách nhận diện buổi học đổi giờ. Một lần quét thiếu dữ liệu không xóa sự kiện. |
| Dữ liệu đã lưu | Giữ sự kiện và bí danh Portal trong PostgreSQL. Chuyển dữ liệu sự kiện sang JSON của Caldera lúc gửi để đọc được bản ghi cũ. Giữ màu, phòng, mô tả, trạng thái bận/rảnh và URL Moodle đã lọc. |
| Gửi sự kiện | Worker gửi tối đa 100 UID khác nhau tới nguồn `uth`. Mỗi thay đổi có phiên bản tăng dần. Nội dung lô xác định batch ID để có thể gửi lại khi mất phản hồi. Bản trùng Portal được gửi lệnh xóa sau khi Caldera nhận bản giữ lại. |
| Tài khoản và phân phối | Caldera quản lý OAuth, mật khẩu ứng dụng iCloud, lịch đích và thử giao lại theo từng lịch. Bot dùng UUID riêng của đăng ký làm `X-End-User-Id`. |
| Feed ICS | Bỏ máy chủ ICSD, URL đăng ký, xoay token và cơ chế so revision của cả lịch. Người dùng cấp quyền và chọn một lịch ghi được cho mỗi tài khoản. |

Caldera xác nhận HTTP 202 sau khi lưu lô vào SQLite. Bot hiển thị thời điểm nhận dữ liệu. Caldera có thể giao sự kiện sau đó hoặc chờ người dùng chọn lịch. [Giao thức gửi và xóa sự kiện](https://github.com/vanphat111-lab/caldera-lite/blob/5c314405099f557715e063cbd6706d51b4fa8078/docs/concepts/event-delivery.md)

Mỗi mốc Moodle là một sự kiện cả ngày ở trạng thái rảnh. Bot lấy ngày và giờ từ `timesort` theo `Asia/Ho_Chi_Minh`, thêm giờ vào tiêu đề như `[23:59] Nộp báo cáo` và dùng ngày kế tiếp làm mốc kết thúc loại trừ. Telegram vẫn hiển thị giờ sớm hơn 30 phút. Khi gặp lại deadline cũ trong lượt quét thông thường, bot cập nhật sự kiện theo UID cũ và chỉ đánh dấu đã gửi sau khi nhận đúng mã lô từ Caldera.

## Triển khai

1. Dùng image bot và worker được build từ bản tích hợp này. Để chạy Caldera cùng Compose, sao chép `.env.caldera.example` thành `.env.caldera`. Tạo hai khóa riêng bằng hai lần chạy `openssl rand -hex 32`. Đặt `PUBLIC_BASE_URL` thành origin HTTPS của Caldera.
2. Điền client ID và secret của nhà cung cấp cần dùng. Đăng ký redirect URI `<PUBLIC_BASE_URL>/v1/auth/google/callback` hoặc `<PUBLIC_BASE_URL>/v1/auth/microsoft/callback`. Reverse proxy các callback tương ứng tới cổng loopback `CALDERA_PORT` (mặc định 3000).
3. Tải [image Caldera 0.1.0 từ GHCR](https://github.com/vanphat111-lab/caldera-lite/pkgs/container/caldera), khởi động API và tạo application cho UTH_Calendar. Lưu API key được in ra ở lần tạo đầu tiên.

```sh
docker compose --profile calendar up -d --pull always caldera
docker compose exec caldera /nodejs/bin/node dist/db/seed.js UTH_Calendar admin@example.com
```

4. Trong `.env` của UTH_Calendar đặt `CALDERA_API_URL=http://caldera:3000` và `CALDERA_API_KEY` bằng khóa vừa tạo. Nếu dùng Caldera đã triển khai riêng, dùng URL mà worker truy cập được và bỏ qua bước khởi động service Caldera. Khởi động lại bot và worker với cấu hình mới.

```sh
docker compose up -d uth_bot worker_low worker_vip celery_beat
```

5. Trong chat riêng, mở **📅 Đồng bộ lịch**, bật Portal hoặc Deadline, rồi chọn **Kết nối Google** hoặc **Kết nối Outlook**. Sau khi cấp quyền, quay lại **Chọn lịch đích** và chọn lịch. Dấu ✓ đánh dấu lịch đang nhận dữ liệu. Với iCloud, chọn **Kết nối iCloud (CalDAV)**, tạo mật khẩu dành riêng cho ứng dụng trong tài khoản Apple rồi trả lời trực tiếp tin nhắn hướng dẫn trong chat riêng. Bot xóa tin nhắn chứa thông tin đăng nhập trước khi giao worker kết nối. Chọn **Chọn lịch iCloud** để chọn lịch có quyền ghi. Bản 0.1.0 dùng máy chủ CalDAV của iCloud cố định. [Kết nối Apple](https://github.com/vanphat111-lab/caldera-lite/blob/5c314405099f557715e063cbd6706d51b4fa8078/docs/providers/apple.md)

Tắt một nguồn sẽ dừng các lần cập nhật tiếp theo từ nguồn đó. Chuyển lịch đích sẽ giữ bản sao trên lịch cũ. **Xóa sự kiện và ngắt kết nối** yêu cầu Caldera dọn các bản sao UTH đã theo dõi trên các lịch và ngắt kết nối tài khoản. Worker giữ yêu cầu trong PostgreSQL và kiểm tra đến khi Caldera báo hoàn tất. Nếu nhà cung cấp đã thu hồi quyền trước đó, kiểm tra `blocked_accounts` trên `GET /v1/sync/calendars/cleanup` và khôi phục quyền của tài khoản bị chặn.

## Chuyển từ ICSD

Trước khi đổi phiên bản, cho worker cũ xử lý hết hàng đợi `ics_revocations`, sao lưu PostgreSQL và volume ICSD, rồi dừng worker cũ và ngừng phục vụ đường dẫn `/feeds/` ở reverse proxy cùng listener ICSD. Bỏ service khỏi Compose không tự dừng container mồ côi. Link ICS cũ hết hiệu lực khi ngừng endpoint cũ.

Ở lần khởi tạo đầu tiên, bot giữ UID và sự kiện đã thu thập, tắt hai nguồn cho đăng ký cũ và đặt lại trạng thái đã gửi. Người dùng chọn lại nguồn trước khi dữ liệu đã lưu của nguồn đó được gửi tới Caldera. Khóa producer và link feed cũ không dùng được làm thông tin kết nối lịch.

## Phạm vi thu thập

Portal tìm các ngày có lớp trong 30 ngày tới. Moodle làm mới 14 ngày tới hằng ngày và 90 ngày tới theo nhóm người dùng. Lịch quét nền theo giờ Việt Nam là 21:00–23:00 cho Portal, 23:00–00:45 và 13:30–16:00 cho Moodle. Worker trì hoãn quét trong khung bảo trì 01:00–04:00. Chỉ triển khai với nguồn đã có quyền phân phối. Theo tài liệu dự án, UTHCalendar hiện chưa có quyền phân phối dữ liệu UTH. Bộ kiểm thử dùng dữ liệu giả lập.

## Kiểm thử

```sh
python -m unittest discover -s tests -p '*_test.py'
```

Để chạy thêm các bài tích hợp, build checkout Caldera đã ghim bằng `pnpm install --frozen-lockfile` và `pnpm build`. Đưa `node`, `initdb`, `pg_ctl` vào PATH và chạy dưới tài khoản thường.

```sh
CALDERA_TEST_DIR=/path/to/caldera-lite python -m unittest discover -s tests -p '*_test.py'
```

Bộ test mở PostgreSQL và API Caldera trên loopback, tạo SQLite tạm và dùng application key thử nghiệm.
