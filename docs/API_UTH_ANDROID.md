# API ứng dụng Android UTH

Tài liệu mô tả giao diện mạng quan sát được trong APK Android `com.uth.app` phiên bản `2.0.26` (build `56`, `prodRelease`). Phân tích tĩnh xác định những gì client khai báo và xử lý. **Các mục có đánh dấu ✅ đã được xác nhận bằng kiểm thử thực tế trên một tài khoản SV vào ngày 08/12/2026.** API của Portal web và Moodle được ghi tại [API_KNOWLEDGE.md](API_KNOWLEDGE.md).

> ⚠️ **Ghi chú về dữ liệu mẫu:** Tất cả request/response mẫu trong tài liệu này đã được **redact**. Các giá trị như `<MSSV>`, `<password>`, `<email>`, `<phone>`, `<JWT_TOKEN>` là placeholder. Mã sinh viên thật, email, số điện thoại, họ tên, ngày sinh, quê quán, token JWT và các ID nội bộ đã được thay bằng giá trị trung tính để tránh lộ thông tin cá nhân. Cấu trúc JSON và field name giữ nguyên.

## Máy chủ và định dạng

| Phạm vi | Base URL | Bằng chứng |
| --- | --- | --- |
| API mobile chính | `https://portal-publicapp.ut.edu.vn/` | `BuildConfig.BASE_URL`, `AppSetting.getBaseUrl`, `NetworkModule.provideRetrofit` |
| ERP chấm công | `https://erp.ut.edu.vn/uth_api/public/` | `NetworkModule.provideFaceRecognitionRetrofit`, Hilt gắn `WorkspaceService` vào client này |
| Portal web | `https://portal.ut.edu.vn/` | Host của frontend web. Xem [API_KNOWLEDGE.md](API_KNOWLEDGE.md) |

App dùng Retrofit/OkHttp và Gson. `BaseResponse<T>` khai báo `success: boolean?`, `status: int?`, `message: string?`, `body: T?`, `data: T?`, `token: string?` và `timestamp: string?`. Các repository lịch đọc `body`. `data` là trường riêng. HTTP status và `status` trong JSON cần được đọc riêng.

### ⚠️ Ràng buộc bắt buộc khi gọi API từ ngoài app ✅

**Header `User-Agent: okhttp/4.12.0` là BẮT BUỘC.** Không có header này, Cloudflare WAF trả `HTTP 403` với body HTML challenge (`cf-mitigated: challenge`), không phải JSON. Đây là gotcha lớn nhất khi dùng `curl`/`requests` mặc định — default `curl/x.y` bị chặn.

```bash
# SAI — bị Cloudflare chặn 403 HTML
curl "https://portal-publicapp.ut.edu.vn/api/v1/lichhoc/tuan?date=2026-12-07" \
  -H "Authorization: Bearer $MT"

# ĐÚNG — pass 200 JSON
curl "https://portal-publicapp.ut.edu.vn/api/v1/lichhoc/tuan?date=2026-12-07" \
  -H "Authorization: Bearer $MT" \
  -H "User-Agent: okhttp/4.12.0" \
  -H "Accept: application/json"
```

## Danh mục endpoint

12 interface Retrofit có 39 khai báo tương ứng 38 cặp method/path. `registerDevice` có hai khai báo cùng method/path cho hai trạng thái đăng nhập. Path tính từ base mobile, trừ dòng đánh dấu ERP. `q` là query, `p` là biến đường dẫn, `unknown` là `Object` phía client. `NoAuth` mô tả cách app gửi request. Quyền truy cập phía server chưa được kiểm tra đầy đủ cho mọi endpoint.

Ngoài Retrofit, app lấy ảnh đại diện nhị phân qua `GET api/v1/user/imageBinary`. Một số menu mở cổng hỗ trợ hoặc URL động qua WebView, Custom Tabs hoặc trình đọc tệp. Firebase phục vụ push và cấu hình ứng dụng.

### Thời khóa biểu, hồ sơ và dashboard

| Method | Path | Tham số | Body | Kiểu `T` | Interface |
| --- | --- | --- | --- | --- | --- |
| GET | `api/v1/lichhoc/tuan` | q `date: string` | — | `TeachingSchedule[]` | `WeeklyScheduleService` |
| GET | `api/v1/lichhoc/ngay` | q `date: string` | — | `TeachingSchedule[]` | `MonthlyService` |
| GET | `api/v1/lichhoc/thang` | q `date: string` | — | `MonthlyData[]` | `MonthlyService` |
| GET | `api/v1/user/getSummaryProfile` | — | — | `User` | `ApiService` |
| GET | `api/v1/user/getDashboardConfig` | — | — | `DashboardConfig` | `ApiService` |
| GET | `api/v1/user/getCard` | — | — | `CardInfo` | `CardService` |
| PUT | `api/v1/user/updateAvatar` | — | multipart `avatar` là file, MIME phía app `image/*` | `unknown` | `ApiService` |

✅ **Đã verify:** `/api/v1/lichhoc/tuan?date=2026-12-07` trả `200`, body có `TeachingSchedule[]`. `/api/v1/lichhoc/ngay?date=2026-12-08` trả `200`, **có `tuGio`/`denGio`** (khác `/tuan`). `/api/v1/user/getSummaryProfile` trả `200` đầy đủ profile.

⚠️ **Phân biệt `tuan` vs `ngay`:** `/lichhoc/tuan` **không** có `tuGio`/`denGio` — chỉ có `tuTiet`/`denTiet`. `/lichhoc/ngay` có `tuGio`/`denGio` (`HH:mm`). Bot nhắc lịch nên dùng `/ngay`.

### Thông báo, tin tức và cấu hình khách

| Method | Path | Tham số | Body | Kiểu `T` | Interface |
| --- | --- | --- | --- | --- | --- |
| GET | `api/v1/notifications/getAll` | q `page: int`, `pageSize: int`, `type?: string` | — | `NotificationPaginationResponse` | `NotificationService` |
| GET | `api/v1/notifications/getType` | — | — | `NotificationType[]` | `NotificationService` |
| POST | `api/v1/notifications/{id}/read` | p `id: long` | Không khai báo | `unknown` | `NotificationService` |
| POST | `api/v1/notifications/readAll` | — | Không khai báo | `unknown` | `NotificationService` |
| GET | `api/v1/news` | — | — | `NewsResponse` | `NewsService` |
| GET | `api/v1/tuyensinh` | — | — | `NewsResponse` | `AdmissionService` · NoAuth |
| GET | `api/v1/banner` | — | — | `Menu[]` | `ApiService` · NoAuth |
| GET | `api/v1/user/getDashboardConfigNoAuth` | — | — | `DashboardNoAuthResponse` | `ApiService` · NoAuth |

### Xác thực và thiết bị

| Method | Path | Tham số | Body | Kiểu `T` | Interface |
| --- | --- | --- | --- | --- | --- |
| POST | `api/v1/user/login` | q `g-recaptcha-response` (hardcoded) | JSON `LoginRequest` | `string` · app đọc `body` (user type) và `token` (JWT) | `LoginService` |
| POST | `api/v1/user/validateOtpLogin` | — | JSON `OtpLoginRequest` | `BrowserToken` · app đọc `body.browserToken` và `token` | `LoginService` · NoAuth |
| POST | `api/v1/user/resendOTPNoAuth` | — | JSON `ResendOtpRequest` | `unknown` | `LoginService` · NoAuth |
| POST | `api/v1/user/registerDevice` | — | JSON `DeviceRegistrationRequest` | `unknown` | `LoginService` · NoAuth ở biến thể khách |
| GET | `api/v1/user/logout` | — | — | `unknown` | `ApiService` |

#### ✅ Chi tiết `POST /api/v1/user/login` (đã verify)

**Query params:**
- `g-recaptcha-response=<string>` — giá trị **hardcoded** `eweqweqweqweq` từ `Constants.CAPTCHA`. Server **không validate reCAPTCHA thật**.

**Request body (JSON `LoginRequest`):**
```json
{
    "username":"<MSSV>",
    "password":"<password>",
    "deviceId":"redmi-turbo4-pro-onyx",
    "deviceModel":"2412DPC0AG",
    "deviceName":"onyx",
    "deviceVersion":"15",
    "platform":"Android",
    "versionApp":"2.0.26",
    "lang":"vi",
    "lat":0.0,"long":0.0,
    "fcmToken":""
}
```

⚠️ **`platform` phải là `"Android"`** (chữ A hoa) trong `LoginRequest`. Khác với `DeviceRegistrationRequest` dùng `"ANDROID"`.

**Response (200, thành công):**
```json
{
  "success": true,
  "status": 200,
  "message": "Đăng nhập thành công",
  "body": "sv",
  "token": "<JWT_TOKEN>",
  "timestamp": "2026-12-08T01:25:13.315+00:00"
}
```

✅ **QUAN TRỌNG:** Server trả **JWT trực tiếp ở `token` field top-level**, **không** trigger OTP cho tài khoản SV. `body` = user type (`sv` hoặc `gv`). Flow OTP (`validateOtpLogin`) chỉ kích hoạt nếu server trả `success: true` mà **không có `token`** — chưa gặp case này trong test.

#### ✅ Cấu trúc JWT (decoded — đã redact)

```json
{
  "data": {
    "id": 0, "idGV": null, "role": "sv", "isFemale": false,
    "idKhoa": 0, "hoDem": "<ho_dem>", "ten": "<ten>",
    "email": "<email>", "soDienThoai": "<phone>",
    "idKhoaHoc": 0, "idHeDaoTao": 0, "idLoaiDaoTao": 0,
    "idNganh": 0, "idChuyenNganh": 0, "idLopHoc": 0
  },
  "sub": "<MSSV>",
  "iat": 1796693113,
  "exp": 1799285113
}
```

✅ **TTL = 30 ngày** (`exp - iat = 2,592,000s`). Không có cơ chế refresh token. Khi hết hạn → phải login lại.

### Dịch vụ, văn bản, điểm danh và ERP

| Method | Path | Tham số | Body | Kiểu `T` | Interface |
| --- | --- | --- | --- | --- | --- |
| DELETE | `api/v1/dichVu/huy/{id}` | p `id: long` | — | `unknown` | `AppointmentService` |
| GET | `api/v1/dichVu/getAll` | — | — | `Appointment[]` | `AppointmentService` |
| GET | `api/v1/dichVu/loaiDichVu` | — | — | `SelectionItem[]` | `AppointmentService` |
| GET | `api/v1/dichVu/getDetail/{id}` | p `id: long` | — | `Appointment` | `AppointmentService` |
| GET | `api/v1/dichVu/dichVu/{idLoai}` | p `idLoai: long` | — | `SelectionItem[]` | `AppointmentService` |
| GET | `api/v1/dichVu/caPhucVu/{idDichVu}` | p `idDichVu: long`, q `ngay: string (yyyy-MM-dd)` | — | `SelectionItem[]` | `AppointmentService` |
| POST | `api/v1/dichVu/dangKy` | — | JSON `AppointmentRequest` | `AppointmentResponse` | `AppointmentService` |
| POST | `api/v1/xuLyVanBan/assign/{id}` | p `id: long` | multipart `assigneeIds` (JSON string), `instructions` (text), `file` (tùy chọn) | `unknown` | `MailboxService` |
| GET | `api/v1/xuLyVanBan/getAll` | q `page: int`, `pageSize: int`, `status?: string`, `search?: string` | — | `DocumentResponse` | `MailboxService` |
| GET | `api/v1/xuLyVanBan/getDetail/{id}` | p `id: long` | — | `DetailDocument` | `MailboxService` |
| GET | `api/v1/xuLyVanBan/getStatus` | — | — | `FilterStatus[]` | `MailboxService` |
| GET | `api/v1/xuLyVanBan/getNhanSu` | q `search: string` (mặc định `""`) | — | `Personnel[]` | `MailboxService` |
| POST | `api/v1/xuLyVanBan/processReport/{id}` | p `id: long` | multipart `isCompleted` (`true`/`false`), `content` (text), `file` (tùy chọn) | `unknown` | `MailboxService` |
| PUT | `api/v1/xuLyVanBan/resolution/{id}` | p `id: long` | JSON `ResolutionRequest` | `unknown` | `MailboxService` |
| POST | `api/v1/event/attendance` | — | Theo luồng của app | `CheckInResponse` | `CheckInService` |
| POST | `attendance/face_check_in_out` | — | Theo luồng của app | `CheckInOutResponse` | `WorkspaceService` · ERP |
| GET | `attendance/initial_information` | Theo luồng của app | — | `WorkspaceInformation` | `WorkspaceService` · ERP |
| GET | `attendance/reasons` | — | — | `Reason` | `WorkspaceService` · ERP |

## Xác thực và vòng đời phiên

✅ **Đã xác nhận bằng kiểm thử thực tế:**

- **Login SV trả JWT trực tiếp**, **không** yêu cầu OTP. App có code path OTP (`LoginActivity` → `validateOtpLogin`) nhưng server không enforce cho tài khoản SV.
- App lưu access token (`Bearer`) cho các request. **`X-Browser-Token` không bắt buộc** cho hầu hết endpoint — `getSummaryProfile` gọi chỉ với Bearer vẫn trả 200. Field `browserToken` chỉ xuất hiện trong response `validateOtpLogin` nếu flow OTP được kích hoạt.
- App đăng ký thiết bị qua Firebase Messaging cho mục đích nhận push (`registerDevice` với FCM token). **Không bắt buộc** cho login/lịch.
- HTTP `401` → `UnauthorizedInterceptor` xóa access token, đưa app về màn hình khách. HTTP `403` (Cloudflare challenge) nằm ngoài nhánh xử lý này.
- **Không có refresh token hoặc cơ chế tự gia hạn.** Token TTL 30 ngày, hết hạn phải login lại.
- Đăng xuất: UI xóa access token trước, sau đó gọi `GET /api/v1/user/logout` (không đảm bảo server thu hồi phiên — chưa xác nhận).
- **Token mobile KHÔNG dùng được cho API Portal web.** Test: `GET https://portal.ut.edu.vn/api/v1/lichTuan` với `Authorization: Bearer <mobile_token>` → **HTTP 401**. Không token cũng **401 y hệt** (cùng content-length 106) → token không có tác dụng với Portal.

### ✅ Bảng tóm tắt verify

| Test | Kết quả | Ý nghĩa |
| --- | --- | --- |
| `POST /api/v1/user/login` (curl thuần) | `200` + JWT | Login work, không cần OTP |
| `GET /api/v1/user/getSummaryProfile` (Bearer) | `200` + profile | Token sống, Bearer đủ |
| `GET /api/v1/lichhoc/tuan?date=...` | `200` + `TeachingSchedule[]` | Endpoint lịch work |
| `GET /api/v1/lichhoc/ngay?date=...` | `200` + có `tuGio`/`denGio` | Chi tiết giờ |
| `GET /api/v1/...` thiếu `User-Agent: okhttp/4.12.0` | `403` HTML (Cloudflare) | Bắt buộc có UA |
| `GET portal.ut.edu.vn/api/v1/lichTuan` + mobile token | `401` JSON | Token mobile ≠ Portal |
| `GET portal.ut.edu.vn/api/lichTuan` (không `/v1`) | `200` **text/html** | SPA fallback, không phải API |

## Đối chiếu với UTH_Calendar

| Chức năng | Android UTH (API mobile) | Bot và Portal web |
| --- | --- | --- |
| Lịch tuần | `GET /api/v1/lichhoc/tuan?date=<thứ 2>` → `TeachingSchedule[]` (không có `tuGio`/`denGio`) | Portal: `GET /api/v1/lichTuan?date=...` (cần token Portal riêng) |
| Lịch ngày | `GET /api/v1/lichhoc/ngay?date=yyyy-MM-dd` → có `tuGio`/`denGio` | Portal: `/lichhoc/ngay` (hôm nay) và `/lichhoc/lichNgay` (ngày chọn) |
| Lịch tháng | `GET /api/v1/lichhoc/thang?date=<đầu tháng>` → `MonthlyData[]` (chỉ ngày + tổng + tên/màu môn, thiếu giờ) | Portal: route cùng tên |
| Hồ sơ | `GET /api/v1/user/getSummaryProfile` → `User` | Portal: `/user/profile` |
| Thông báo | `GET /api/v1/notifications/getAll?page=1&pageSize=20` | Portal: `/notification/*` |
| Dashboard | `GET /api/v1/user/getDashboardConfig` → GPA, điểm rèn luyện, tiến độ | ? |
| Thẻ SV | `GET /api/v1/user/getCard` → barcode + rows | ? |
| **Lịch thi** | ❌ Không có endpoint | Portal: ? (cần xác nhận) |
| **Bảng điểm chi tiết** | ❌ Không có (chỉ GPA tổng qua dashboard) | Portal: ? (cần xác nhận) |
| **Học phí** | ❌ Không có | Portal: ? (cần xác nhận) |
| **Đăng ký tạm ngưng môn** | ⚠️ Chỉ đọc được `isTamNgung` từ lịch, không đăng ký được | Portal: ? |

✅ **Sửa so với bản trước:** Portal endpoint đúng là **`/api/v1/lichTuan`** (có prefix `v1`), không phải `/lichTuan` hay `/lichhoc/lichTuan`. Path `/api/lichTuan` không có `v1` trả `200 text/html` = SPA fallback, **không phải API thật**.

- App gửi ngày truy vấn theo `yyyy-MM-dd` và đọc `TeachingSchedule.ngayBatDauHoc` theo `dd/MM/yyyy`. Giờ (`tuGio`/`denGio`) format `HH:mm` (có thể có giây ở một số response). `MonthlyData` chỉ có ngày, tổng và tên/màu môn.
- ✅ **`giangVien` có thể `null`** trong response thực tế (data trường chưa nhập đủ). Bot/UI không nên hiển thị `null` — skip field nếu null.
- Dashboard có GPA, điểm rèn luyện và tiến độ tổng hợp. **Chưa có endpoint mobile cho lịch thi hoặc bảng điểm chi tiết.**
- Hộp thông báo đọc `body.items` và `body.meta`. UI dùng trang đầu là 1, kích thước mặc định 20, dừng khi `meta.hasMore` là `false`.

### ✅ Khuyến nghị cho uthCalendar

Với các phát hiện trên, phần auth của `uthCalendar` có thể **đơn giản hoá đáng kể**:

| Thành phần hiện tại | Cần không? | Ghi chú |
| --- | --- | --- |
| Chromium worker `portal_auth` | ❌ Bỏ (nếu chỉ lịch) | Thay bằng 1 curl login mobile |
| Patchright | ❌ Bỏ | Không cần browser |
| Cloudflare WARP | ❌ Bỏ | Mobile API không bị Cloudflare chặn (chỉ cần UA okhttp) |
| `PORTAL_BROWSER_PROXIES` | ❌ Bỏ | Không cần proxy |
| Fernet encryption password | ✅ Giữ | Nếu bot multi-user, cần mã hoá password DB |
| Celery + Redis | ⚠️ Optional | Chỉ cần nếu scale nhiều user |
| PostgreSQL | ⚠️ Optional | Chỉ cần nếu multi-user |

**Nếu chỉ 1 user:** bỏ hết, dùng script Python + cron. Login 1 curl, token 30 ngày, gọi `/api/v1/lichhoc/ngay` hàng ngày.

**Nếu multi-user Telegram bot:** giữ Celery + DB, thay `portal_auth` bằng hàm `login_mobile()` (1 request POST). Không cần Chromium/WARP.

## Schema phía client

Các tên trường bên dưới lấy từ DTO phía client. `int`, `long`, `float` và `double` đều được biểu diễn bằng JSON number. Schema mô tả cách app đọc hoặc gửi dữ liệu trong build đã phân tích.

`BrowserToken` khai báo một trường `browserToken: string`.

### Thời khóa biểu, sinh viên và thông báo

| DTO | Trường JSON |
| --- | --- |
| `TeachingSchedule` | `dateToDisplay: string`, `denGio: string`, `denTiet: int`, `ghiChu: string`, `giangVien: string`, `idnguoiDangKyTamNgung: string`, `image: string`, `isTamNgung: boolean`, `link: string`, `maLopHocPhan: string`, `nameToDisplay: string`, `ngayBatDauHoc: string`, `tenMonHoc: string`, `tenPhong: string`, `thu: int`, `timeToDisplay: string`, `tuGio: string`, `tuTiet: int` |
| `MonthlyData` | `date: string`, `subjects: Subject[]`, `total: int` |
| `Subject` | `color: string`, `name: string` |
| `ConductScore` | `score: float`, `semester: string` |
| `DashboardConfig` | `conductScore: ConductScore`, `gpa: float`, `menus: Menu[]`, `newReminderCount: int`, `studyProgress: StudyProgress`, `todayStudyingSchedule: int`, `todayTeachingSchedule: int`, `weeklyStudyingSchedule: int`, `weeklyTeachingSchedule: int` |
| `StudyProgress` | `current: float`, `total: float` |
| `User` | `chuyenNganh: string`, `email: string`, `gioiTinh: boolean`, `heDaoTao: string`, `hoDem: string`, `hoTen: string`, `isAllowChangeAvatar: boolean`, `khoa: string`, `khoaHoc: string`, `loaiHinhDT: string`, `maNhanSu: string`, `maSinhVien: string`, `nganh: string`, `ngaySinh: string`, `ngaySinh2: string`, `noiSinh: string`, `noiSinhTinh: string`, `soDienThoai: string`, `svNganh2: boolean`, `ten: string`, `tenChucVu: string`, `tenLoaiNhanSu: string`, `tenPhongBan: string` |
| `NotificationAction` | `screenId: string`, `screenName: string` |
| `NotificationItem` | `action: NotificationAction`, `content: string`, `createAtDisplay: string`, `createdAt: string`, `id: long`, `imageUrl: string`, `isRead: boolean`, `title: string`, `type: string`, `typeDisplay: string`, `typeLogoUrl: string` |
| `NotificationMeta` | `currentPage: int`, `hasMore: boolean`, `pageSize: int`, `total: int`, `totalPages: int` |
| `NotificationPaginationResponse` | `items: NotificationItem[]`, `meta: NotificationMeta` |
| `NotificationType` | `count: string`, `id: string`, `name: string` |
| `Barcode` | `type: string`, `value: string` |
| `Card` | `barcode: Barcode`, `rows: Row[]` |
| `CardInfo` | `card: Card`, `extraInfo: ExtraInfo`, `navTitle: string` |
| `ExtraInfo` | `rows: Row[]`, `sessionTitle: string` |
| `Row` | `action: Action`, `key: string`, `label: string`, `order: int`, `type: string`, `value: unknown`, `valueToDisplay: string` |
| `RowX` | `key: string`, `label: string`, `order: int`, `type: string`, `value: string`, `valueToDisplay: string` |

### Dashboard, tin tức và menu

| DTO | Trường JSON |
| --- | --- |
| `Action` | `screenId: string`, `screenName: string` |
| `BasicInfo` | `des: string`, `name: string`, `nameEn: string` |
| `DashboardNoAuthResponse` | `academicOfficeHotline: string`, `admissionsOfficeHotline: string`, `basicInfo: BasicInfo`, `clericalDepartmentHotline: string`, `emergencyHotline: EmergencyHotline[]`, `hotline: string`, `nonAuthMenus: NonAuthMenus`, `onboarding: Onboarding[]`, `quickAccess: QuickAccess`, `studentMenus: StudentMenus`, `support_email: string`, `teacherMenus: TeacherMenus`, `theme: Theme` |
| `EmergencyHotline` | `data: Hotline[]`, `subTitle: string`, `title: string`, `type: string` |
| `Hotline` | `action: Action`, `id: string`, `title: string`, `value: string` |
| `Menu` | `action: Action`, `imageUrl: string`, `isEnable: boolean`, `subTitle: string`, `title: string` |
| `NonAuthMenus` | `menus: Menu[]`, `subTitle: string`, `title: string` |
| `Onboarding` | `images: string[]`, `sub: string`, `title: string` |
| `QuickAccess` | `menus: Menu[]`, `subTitle: string`, `title: string` |
| `StudentMenus` | `menus: Menu[]`, `subTitle: string`, `title: string` |
| `TeacherMenus` | `menus: unknown[]`, `subTitle: string`, `title: string` |
| `Theme` | `mainColor: string`, `textColor: string`, `textWarnningColor: string`, `warnningColor: string` |
| `News` | `action: Action`, `categoryID: string`, `dateToDisplay: string`, `subTitle: string`, `thumbnaiImageURL: string`, `title: string` |
| `NewsResponse` | `items: News[]`, `leftSubTitle: string`, `leftTitle: string`, `rightTitle: string` |

### Dịch vụ và xử lý văn bản

| DTO | Trường JSON |
| --- | --- |
| `Appointment` | `denGio: string`, `ghiChuToDisplay: string`, `id: long`, `isActive: boolean`, `loaiDichVuToDisplay: string`, `luuYToDisplay: string`, `mauTrangThaiToDisplay: string`, `moTaToDisplay: string`, `ngayPhucVuToDisplay: string`, `options: AppointmentOption[]`, `stt: long`, `sttToDisplay: string`, `tenCa: string`, `tenDichVuToDisPlay: string`, `tenDichVuToDisplay: string`, `tenLoaiDichVuToDisplay: string`, `tenTrangThaiToDisplay: string`, `tuGio: string`, `viTriToDisplay: string` |
| `AppointmentOption` | `donGia: string`, `id: long`, `name: string`, `soLuong: int` |
| `AppointmentRequest` | `ghiChu: string`, `idCaPhucVu: long`, `ngay: string`, `optionIds: OptionId[]` |
| `AppointmentResponse` | `gioPhucVu: string`, `id: long`, `ngayPhucVu: string`, `stt: long`, `tenDichVu: string`, `viTri: string` |
| `ItemOption` | `allowChoiceAmount: boolean`, `amount: int`, `check: boolean`, `displayName: string`, `id: long`, `idDichVu: long`, `maxAmount: int`, `minAmount: int`, `price: string` |
| `OptionId` | `amount: int`, `id: long` |
| `SelectionItem` | `checked: boolean`, `choPhepDangKy: boolean`, `id: long`, `isRequiredOption: boolean`, `moTaToDisplay: string`, `multipleChoice: boolean`, `nameToDisplay: string`, `options: ItemOption[]`, `thoiGianBatDauToDisplay: string`, `thoiGianKetThucToDisplay: string`, `viTriToDisplay: string` |
| `Attachment` | `fileName: string`, `fileSize: string`, `fileType: string`, `fileUrl: string`, `id: long` |
| `AttachmentX` | `fileName: string`, `fileSize: string`, `fileType: string`, `fileUrl: string`, `id: int` |
| `DetailDocument` | `attachments: Attachment[]`, `canResolution: boolean`, `documentType: DocumentType`, `dueDate: string`, `fileUrl: string`, `id: long`, `incomingNumber: string`, `issuedDate: string`, `issuingAgencyGroup: string`, `issuingAuthority: string`, `pdfUrl: string`, `receivedDate: string`, `referenceCode: string`, `reports: Report[]`, `resolution: Resolution`, `signer: string`, `status: StatusX`, `storageLocation: string`, `summary: string`, `unitProfile: string`, `urgencyLevel: UrgencyLevel` |
| `Directive` | `attachments: Attachment[]`, `avatar_url: string`, `content: string`, `directedAt: string`, `directedBy: string`, `role: Role` |
| `Document` | `attachments: Attachment[]`, `doKhan: string`, `dueDate: string`, `dueDateColor: string`, `fileUrl: string`, `id: long`, `kyHieu: string`, `loaiVanBan: string`, `ngayBanHanh: string`, `soDen: string`, `statusColor: string`, `statusLabel: string`, `trangThai: string`, `trichYeu: string` |
| `DocumentResponse` | `items: Item[]`, `meta: Meta` |
| `DocumentType` | `color: unknown`, `label: string`, `value: unknown` |
| `FeedbackItem` | `content: string`, `date: string`, `id: long`, `replies: FeedbackReply[]`, `status: string`, `statusColor: string`, `userName: string`, `userRole: string` |
| `FeedbackReply` | `avatar_url: string`, `content: string`, `date: string`, `id: long`, `userName: string` |
| `FilterStatus` | `color: string`, `isDefault: boolean`, `label: string`, `value: string` |
| `Item` | `attachments: Attachment[]`, `dueDate: string`, `dueDateColor: string`, `hasFile: boolean`, `id: long`, `incomingNumber: string`, `orderIndex: string`, `receivedDate: string`, `referenceCode: string`, `status: ItemStatus`, `summary: string`, `url: string` |
| `ItemStatus` | `color: string`, `label: string`, `value: string` |
| `LeaderComment` | `avatarUrl: string`, `content: string`, `date: string`, `id: long`, `leaderName: string`, `leaderTitle: string` |
| `Meta` | `currentPage: int`, `hasMore: boolean`, `pageSize: int`, `total: int`, `totalPages: int` |
| `Personnel` | `id: int`, `isSelected: boolean`, `name: string`, `phongBan: string` |
| `Reply` | `attachments: Attachment[]`, `avatar_url: string`, `content: string`, `id: int`, `repliedBy: string`, `repliedDate: string`, `role: Role` |
| `Report` | `allowAction: string[]`, `attachments: Attachment[]`, `avatar_url: string`, `content: string`, `directive: Directive`, `id: int`, `initials: string`, `reply: Reply`, `reportedBy: string`, `reportedDate: string`, `role: Role`, `status: Status`, `type: string` |
| `Resolution` | `avatar_url: string`, `content: string`, `id: int`, `position: string`, `resolveBy: string`, `resolveDate: string`, `taggedUsers: TaggedUser[]` |
| `ResolutionRequest` | `resolution: string` |
| `Role` | `label: string`, `value: string` |
| `Status (mailbox)` | `color: string`, `label: string`, `value: string` |
| `StatusX` | `color: string`, `label: string`, `value: string` |
| `TaggedUser` | `name: string`, `userId: string` |
| `UrgencyLevel` | `color: unknown`, `label: string`, `value: unknown` |

### Điểm danh và chấm công

| DTO | Trường JSON |
| --- | --- |
| `CheckInResponse` | `action: Action`, `buttonTitle: string`, `imageUrl: string`, `navTitle: string`, `subTitle: string`, `title: string` |
| `CheckInOutResponse` | `check_in_time: string`, `check_out_time: string`, `state: string` |
| `Geofence` | `checked: boolean`, `geofences: GeofenceX[]`, `inside_geofence_ids: int[]` |
| `GeofenceX` | `id: int`, `name: string`, `polygon: double[][]` |
| `History` | `check_in: string`, `check_out: string`, `id: int` |
| `Reason` | `reasons: ReasonItem[]` |
| `ReasonItem` | `id: long`, `name: string` |
| `Status (timekeeping)` | `last_check_in: string`, `last_check_out: string`, `state: string`, `worked_duration: string` |
| `TimePolicy` | `check_in: string`, `check_out: string` |
| `UserFaces` | `faces_count: int`, `has_face: boolean` |
| `WorkspaceInformation` | `geofence: Geofence`, `history: History[]`, `status: Status`, `timePolicy: TimePolicy`, `user_faces: UserFaces` |

## Mẫu request/response thực tế (đã redact)

### Login thành công

```bash
curl -i -X POST "https://portal-publicapp.ut.edu.vn/api/v1/user/login?g-recaptcha-response=eweqweqweqweq" \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json' \
  -H 'User-Agent: okhttp/4.12.0' \
  --data '{
    "username":"<MSSV>",
    "password":"<password>",
    "deviceId":"<device-id>",
    "deviceModel":"<device-model>",
    "deviceName":"<device-name>",
    "deviceVersion":"<os-version>",
    "platform":"Android",
    "versionApp":"2.0.26",
    "lang":"vi",
    "lat":0.0,"long":0.0,
    "fcmToken":""
  }'
```

Response (200):
```json
{
  "success": true,
  "status": 200,
  "message": "Đăng nhập thành công",
  "body": "sv",
  "token": "<JWT_TOKEN>",
  "timestamp": "2026-12-08T01:25:13.315+00:00"
}
```

### Lấy lịch ngày

```bash
curl -sS "https://portal-publicapp.ut.edu.vn/api/v1/lichhoc/ngay?date=2026-12-08" \
  -H "Authorization: Bearer <JWT_TOKEN>" \
  -H "User-Agent: okhttp/4.12.0" \
  -H "Accept: application/json"
```

Response (200, rút gọn):
```json
{
  "success": true,
  "status": 200,
  "message": null,
  "body": [
    {
      "id": 0,
      "tenMonHoc": "<ten_mon_hoc>",
      "isTamNgung": false,
      "tenPhong": "<ten_phong>",
      "tuTiet": 1,
      "denTiet": 3,
      "tuGio": "06:45",
      "denGio": "09:15",
      "ghiChu": null,
      "maLopHocPhan": "<ma_lop_hoc_phan>"
    }
  ]
}
```

### Lịch tuần (không có giờ)

```bash
curl -sS "https://portal-publicapp.ut.edu.vn/api/v1/lichhoc/tuan?date=2026-12-07" \
  -H "Authorization: Bearer <JWT_TOKEN>" \
  -H "User-Agent: okhttp/4.12.0" \
  -H "Accept: application/json"
```

Response (200, rút gọn — lưu ý **không có** `tuGio`/`denGio`, **có thể `giangVien: null`**):
```json
{
  "success": true,
  "status": 200,
  "message": null,
  "body": [
    {
      "ngayBatDauHoc": "07/12/2026",
      "tenPhong": "<ten_phong>",
      "thu": 2,
      "tuTiet": 7,
      "denTiet": 9,
      "maLopHocPhan": "<ma_lop_hoc_phan>",
      "tenMonHoc": "<ten_mon_hoc>",
      "giangVien": null,
      "isTamNgung": false
    }
  ]
}
```

### Lỗi Cloudflare khi thiếu User-Agent

```bash
curl -i "https://portal-publicapp.ut.edu.vn/api/v1/lichhoc/tuan?date=2026-12-07" \
  -H "Authorization: Bearer <JWT_TOKEN>"
# → HTTP/2 403
# content-type: text/html; charset=UTF-8
# cf-mitigated: challenge
# body: <!DOCTYPE html>... Cloudflare challenge page
```

## Nguồn đối chiếu

Ba báo cáo đầu vào gồm `ANALYSIS.md`, `API_INVENTORY.md` và `AUTH_FLOW.md`. Các khai báo Retrofit được đối chiếu với `base.apk!classes4.dex`. SHA-256 của `base.apk` là `1d3658b107dc19cbfce507c8de6844f5d0422d8c8579a927053b09fa7517cc4e`. Các tên class/interface trong tài liệu dùng để tra bản giải biên dịch tương ứng.

**Kiểm thử thực tế** được thực hiện ngày 08/12/2026 trên một tài khoản SV bằng `curl` từ Linux, với APK `com.uth.app` phiên bản `2.0.26` (build `56`). Các kết quả đánh dấu ✅ trong tài liệu này là output thật từ server, không phải suy luận từ code decompile. **Toàn bộ dữ liệu PII trong mẫu đã được redact** — thay bằng placeholder để tránh lộ thông tin cá nhân.