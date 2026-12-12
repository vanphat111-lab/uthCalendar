# 📅 UTH Calendar Bot

[![Docker Image](https://img.shields.io/badge/Docker-Enabled-blue?logo=docker)](https://hub.docker.com/r/vanphat111/uth-calendar)
[![Python Version](https://img.shields.io/badge/Python-3.11+-yellow?logo=python)](https://www.python.org/)
[![Celery](https://img.shields.io/badge/Worker-Celery-green?logo=celery)](https://docs.celeryq.dev/)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0.html)

Một trợ lý Telegram tự động dành cho sinh viên **Đại học Giao thông Vận tải TP.HCM (UTH)** quản lý lịch học và deadline tự động. Docker Compose chạy Telegram Bot, Celery Worker, Celery Beat, PostgreSQL, Redis và Cloudflare WARP.

## 🚀 Tính năng nổi bật

* 🔔 **Nhắc lịch Portal:** Tự động gửi lịch trong ngày lúc 05:00, 12:00 và 17:00; đồng thời gửi trước lịch ngày mai lúc 19:00.
* 📚 **Quét deadline đa hệ thống:** Lấy deadline đồng thời từ Courses và THNN
* 📑 **Quét Deadline định kỳ:** Tự động thông báo bài tập mới vào 19:00 thứ Hai hàng tuần.
* 🔍 **Quét Deadline tùy chỉnh:** Chủ động chọn ngày bắt đầu và số ngày muốn quét thông qua giao diện nút bấm.
* 💰 **Ủng hộ (Donate) tự động:** Hỗ trợ tạo mã VietQR động theo định mức hoặc số tiền tùy chọn qua cổng PayOS.
* 🛡️ **Kiểm tra cấu hình khi khởi động:** Tự động kiểm tra các biến môi trường bắt buộc và dừng hệ thống nếu cấu hình chưa đầy đủ.
* 🛑 **Cảnh báo Tạm ngưng:** Tự động nhận diện và hiển thị trạng thái môn học bị tạm nghỉ từ hệ thống Portal.
* 🔐 **Tự làm mới phiên** giúp bot lấy token Portal mới và làm mới phiên Courses khi hết hạn.
* 🔒 **Bảo mật dữ liệu:** Mã hóa xác thực thông tin đăng nhập bằng Fernet trước khi lưu vào PostgreSQL.
* ⚡ **Xử lý bất đồng bộ:** Sử dụng Celery và Redis để phân tách các tác vụ quét dữ liệu nặng, giúp Bot phản hồi nhanh.
* 🧹 **Tự động dọn tài khoản không còn sử dụng:** Định kỳ yêu cầu người dùng xác nhận tiếp tục sử dụng; dữ liệu tài khoản không phản hồi trong thời hạn quy định sẽ được xóa.

## 🛠 Tech Stack

* **Language:** Python 3.11+
* **Library:** `pyTelegramBotAPI` (Telebot), `payos`
* **Task Queue:** Celery (Distributed Task Queue)
* **Broker & Cache:** Redis
* **Database:** PostgreSQL
* **Đăng nhập và lấy lịch** qua API Android UTH
* **Security:** `cryptography` — Fernet authenticated encryption
* **Deployment:** Docker & Docker Compose

---

## 🔑 Đăng nhập và lấy lịch Portal

1. Gửi `/login` trong chat riêng với bot, rồi nhập MSSV và mật khẩu Portal.
2. Celery đăng nhập qua API Android UTH bằng hồ sơ thiết bị có sẵn trong mã nguồn. JWT được mã hóa bằng Fernet và lưu trong Redis đến hạn của token.
3. Lịch ngày và nhắc lịch dùng `lichhoc/ngay`. Lịch tuần dùng `lichhoc/tuan`. Celery đăng nhập lại khi token hết hạn hoặc API trả HTTP `401`.

### Cấu hình API Android UTH

Địa chỉ API, User-Agent và hồ sơ thiết bị được khai báo trong mã nguồn. Bot tự tạo `deviceId` cố định cho mỗi tài khoản liên kết. Các request đăng nhập và lấy lịch dùng proxy do `safeRequest` chọn từ cấu hình WARP.

Dùng tài khoản SV thử nghiệm để kiểm tra `/login`, lịch hôm nay, lịch tuần và nội dung nhắc lịch. Nếu UTH yêu cầu OTP hoặc trả về trang xác minh, bot sẽ báo cần xác thực qua UTH. [Tài liệu API Android](docs/API_UTH_ANDROID.md)

---

## ⚙️ Cấu hình hệ thống

Tạo file `.env` cạnh [docker-compose.yml](docker-compose.yml).

### 1. Cấu hình cốt lõi (Bắt buộc)

| Biến | Mô tả |
| :--- | :--- |
| `TELE_TOKEN` | API Token của Bot lấy từ @BotFather |
| `ADMIN_ID` | ID Telegram của admin chính, dùng để nhận báo lỗi và góp ý |
| `DB_HOST` | Dùng `uth_db` với PostgreSQL đi kèm Compose |
| `DB_NAME` | Tên cơ sở dữ liệu hệ thống |
| `DB_USER` | Tên người dùng quyền cấu hình Database |
| `DB_PASS` | Mật khẩu truy cập Database |
| `ENCRYPTION_KEY` | Khóa Fernet dùng chung cho bot và Celery để mã hóa thông tin đăng nhập và token |

### 2. Cấu hình tính năng mở rộng (Tùy chọn)

| Biến | Mô tả | Chức năng ảnh hưởng |
| :--- | :--- | :--- |
| `WEATHER_API_KEY` | API Key lấy từ nền tảng [weatherapi](https://www.weatherapi.com/) | Hiển thị thời tiết theo ca học tại các cơ sở |
| `PAYOS_CLIENT_ID` | Client ID được cấp từ ứng dụng PayOS cá nhân | Khởi tạo cổng nhận Donate tự động |
| `PAYOS_API_KEY` | API Key kết nối cổng thanh toán của PayOS | Khởi tạo cổng nhận Donate tự động |
| `PAYOS_CHECKSUM_KEY` | Checksum Key dùng để xác thực gói tin bảo mật PayOS | Khởi tạo cổng nhận Donate tự động |
| `CELERY_VIP_CONCURRENCY` | Số tiến trình của worker VIP, mặc định `1` | Tác vụ ưu tiên cao |
| `CELERY_LOW_CONCURRENCY` | Số tiến trình của worker Low, mặc định `1` | Tác vụ nền và đăng ký |

Compose cấu hình Redis broker tại `redis://uth_redis:6379/0`.

---

## 📦 Hướng dẫn triển khai (Docker)

Bot gửi lịch học và deadline tới lịch cá nhân qua caldera-lite. Xem [cấu hình, chuyển từ ICSD và kiểm thử](docs/CALDERA.md).

Máy chủ cần Docker Compose và thiết bị `/dev/net/tun` cho Cloudflare WARP.
Trên máy chủ 1 CPU, dùng cấu hình mặc định một tiến trình mỗi worker.

1. **Tải mã nguồn.**
    ```bash
    git clone https://github.com/vanphat111-lab/uthCalendar.git
    cd uthCalendar
    ```
2. **Thiết lập môi trường.** Tạo file `.env` và điền các biến theo bảng trên.
3. **Khởi chạy hệ thống bằng các image đã phát hành.**
    ```bash
    docker compose pull
    docker compose up -d --no-build
    docker compose ps
    ```

| Image | Dịch vụ |
| :--- | :--- |
| `vanphat111/uth-calendar:latest` | Telegram bot, `worker_vip`, `worker_low` và Celery Beat |

Sau khi CD phát hành bản mới, cập nhật cấu hình Compose và tải image ứng dụng. Khi nâng cấp từ bản dùng Chromium, `--remove-orphans` dọn container dịch vụ cũ của dự án Compose.

```bash
git pull --ff-only
docker compose pull uth_bot
docker compose up -d --no-build --remove-orphans
```

Xem log khi kiểm tra yêu cầu `/login`.

```bash
docker compose logs -f uth_bot worker_low
```

---

## ⚙️ CI/CD

- CI kiểm tra cú pháp Python, chạy unit test API UTH, kiểm tra Compose và build image ứng dụng. [Workflow CI](.github/workflows/ci.yml)
- CD chạy khi có push lên `main`. Image bot và Celery có tag `latest` và `sha-<sha>`. [Workflow CD](.github/workflows/cd.yml)

---

## 🤝 Đóng góp (Contribution)

Dự án được phát triển bởi [**vanphat111**](https://github.com/vanphat111) (sinh viên UTH) với mục đích hỗ trợ cộng đồng. Mọi Pull Request hoặc báo lỗi đều được trân trọng.

1. Fork dự án.
2. Tạo branch mới: `git checkout -b feature/AmazingFeature`
3. Commit thay đổi: `git commit -m 'feat: add some AmazingFeature'`
4. Gửi Pull Request.

### Lời cảm ơn

Cảm ơn qivarnq3g đã đóng góp vào luồng đăng nhập Portal của các phiên bản trước. [GitHub](https://github.com/qivarnq3g)

**Link dự án:** [https://github.com/vanphat111-lab/uthCalendar](https://github.com/vanphat111-lab/uthCalendar)
