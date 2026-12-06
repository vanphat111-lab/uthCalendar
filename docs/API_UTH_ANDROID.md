# API ứng dụng Android UTH

Tài liệu mô tả giao diện mạng quan sát được trong APK Android `com.uth.app` phiên bản `2.0.26` (build `56`, `prodRelease`). Phân tích tĩnh xác định những gì client khai báo và xử lý. Quyền truy cập, trường bắt buộc, dữ liệu phản hồi thực tế và tuổi thọ phiên cần xác nhận riêng với UTH. API của Portal web và Moodle được ghi tại [API_KNOWLEDGE.md](API_KNOWLEDGE.md).

## Máy chủ và định dạng

| Phạm vi | Base URL | Bằng chứng |
| --- | --- | --- |
| API mobile chính | `https://portal-publicapp.ut.edu.vn/` | `BuildConfig`, `AppSetting.getBaseUrl`, `NetworkModule.provideRetrofit` |
| ERP chấm công | `https://erp.ut.edu.vn/uth_api/public/` | `NetworkModule.provideFaceRecognitionRetrofit`, Hilt gắn `WorkspaceService` vào client này |
| Portal web | `https://portal.ut.edu.vn/` | Host của frontend web. Xem [API_KNOWLEDGE.md](API_KNOWLEDGE.md) |

App dùng Retrofit/OkHttp và Gson. `BaseResponse<T>` khai báo `success: boolean?`, `status: int?`, `message: string?`, `body: T?`, `data: T?`, `token: string?` và `timestamp: string?`. Các repository lịch đọc `body`. `data` là trường riêng. HTTP status và `status` trong JSON cần được đọc riêng.

## Danh mục endpoint

12 interface Retrofit có 39 khai báo tương ứng 38 cặp method/path. `registerDevice` có hai khai báo cùng method/path cho hai trạng thái đăng nhập. Path tính từ base mobile, trừ dòng đánh dấu ERP. `q` là query, `p` là biến đường dẫn, `unknown` là `Object` phía client. `NoAuth` mô tả cách app gửi request. Quyền truy cập phía server chưa được kiểm tra.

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
| POST | `api/v1/user/login` | Theo luồng của app | Theo luồng của app | `string` · app đọc `body` và `token` | `LoginService` |
| POST | `api/v1/user/validateOtpLogin` | — | Theo luồng của app | `BrowserToken` · app đọc `body.browserToken` và `token` | `LoginService` · NoAuth |
| POST | `api/v1/user/resendOTPNoAuth` | — | Theo luồng của app | `unknown` | `LoginService` · NoAuth |
| POST | `api/v1/user/registerDevice` | — | Theo luồng của app | `unknown` | `LoginService` · NoAuth ở biến thể khách |
| GET | `api/v1/user/logout` | — | — | `unknown` | `ApiService` |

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
| POST | `api/v1/xuLyVanBan/assign/{id}` | p `id: long` | multipart `assigneeIds` (mảng ID JSON dưới dạng text, có thể bỏ qua), `instructions` (text), `file` (tùy chọn) | `unknown` | `MailboxService` |
| GET | `api/v1/xuLyVanBan/getAll` | q `page: int`, `pageSize: int`, `status?: string`, `search?: string` | — | `DocumentResponse` | `MailboxService` |
| GET | `api/v1/xuLyVanBan/getDetail/{id}` | p `id: long` | — | `DetailDocument` | `MailboxService` |
| GET | `api/v1/xuLyVanBan/getStatus` | — | — | `FilterStatus[]` | `MailboxService` |
| GET | `api/v1/xuLyVanBan/getNhanSu` | q `search: string` (mặc định `""`) | — | `Personnel[]` | `MailboxService` |
| POST | `api/v1/xuLyVanBan/processReport/{id}` | p `id: long` | multipart `isCompleted` (`true`/ `false` dưới dạng text), `content` (text), `file` (tùy chọn) | `unknown` | `MailboxService` |
| PUT | `api/v1/xuLyVanBan/resolution/{id}` | p `id: long` | JSON `ResolutionRequest` | `unknown` | `MailboxService` |
| POST | `api/v1/event/attendance` | — | Theo luồng của app | `CheckInResponse` | `CheckInService` |
| POST | `attendance/face_check_in_out` | — | Theo luồng của app | `CheckInOutResponse` | `WorkspaceService` · ERP |
| GET | `attendance/initial_information` | Theo luồng của app | — | `WorkspaceInformation` | `WorkspaceService` · ERP |
| GET | `attendance/reasons` | — | — | `Reason` | `WorkspaceService` · ERP |

## Xác thực và vòng đời phiên

- App có luồng đăng nhập theo vai trò sinh viên hoặc giảng viên và có thể chuyển sang màn hình OTP. Khi xác thực thành công, app lưu access token cho các request Bearer. Luồng OTP có thể lưu thêm browser token. App đăng ký thiết bị qua Firebase Messaging cho mục đích nhận push.
- Nếu nhận HTTP `401`, interceptor xóa access token, đưa app về màn hình khách và trả phản hồi cho caller. Trong bản APK đã phân tích chưa thấy route refresh, refresh token hoặc cơ chế tự gia hạn. HTTP `403` nằm ngoài nhánh xóa phiên của interceptor này.
- Khi người dùng đăng xuất, UI xóa access token trước khi gọi route logout rồi quay về màn hình khách. Chưa có dữ liệu về việc server thu hồi phiên.
- Mobile và web dùng host khác nhau. Việc cả hai dùng Bearer chưa xác nhận token dùng chung hay bot được cấp quyền sử dụng phiên mobile.

Nguồn trong APK gồm `LoginActivity`, `LoginViewModel`, `LoginService`, `AppSetting`, `AuthInterceptor` và `UnauthorizedInterceptor`.

## Đối chiếu với UTH_Calendar

| Chức năng | Android UTH | Bot và Portal web |
| --- | --- | --- |
| Lịch tuần | `/lichhoc/tuan?date=…`, UI gửi thứ Hai của tuần | Bot gọi `/lichhoc/lichTuan?date=…` trên host web |
| Lịch ngày | `/lichhoc/ngay?date=…`, gồm hôm nay hoặc ngày được chọn | Frontend web gọi `/lichhoc/ngay` cho hôm nay và `/lichhoc/lichNgay?date=…` cho ngày được chọn |
| Lịch tháng | `/lichhoc/thang?date=…`, UI gửi ngày đầu tháng | Web có route cùng tên trên host web |
| Hồ sơ | `/user/getSummaryProfile`, dashboard và thẻ có route riêng | Tài liệu web mô tả `/user/profile` |
| Thông báo | `/notifications/*`, có phân trang và trạng thái đã đọc | Tài liệu web mô tả `/notification/*` |

- App gửi ngày truy vấn theo `yyyy-MM-dd` và đọc `TeachingSchedule.ngayBatDauHoc` theo `dd/MM/yyyy`. Giờ hiển thị có thể có hoặc thiếu giây. `MonthlyData` chỉ có ngày, tổng và tên/màu môn. Chi tiết giờ học, phòng và báo nghỉ nằm ở DTO lịch ngày/tuần.
- Dashboard có GPA, điểm rèn luyện và tiến độ tổng hợp. Chưa xác định route mobile riêng cho lịch thi hoặc bảng điểm chi tiết. Menu có thể mở trang web động, nhưng chưa có phản hồi để biết đích của các mục này.
- Hộp thông báo đọc `body.items` và `body.meta`. UI dùng trang đầu là 1, kích thước mặc định 20, và dừng khi trang thiếu mục hoặc `meta.hasMore` là `false`.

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

## Nguồn đối chiếu

Ba báo cáo đầu vào gồm `ANALYSIS.md`, `API_INVENTORY.md` và `AUTH_FLOW.md`. Các khai báo Retrofit được đối chiếu với `base.apk!classes4.dex`. SHA-256 của `base.apk` là `1d3658b107dc19cbfce507c8de6844f5d0422d8c8579a927053b09fa7517cc4e`. Các tên class/interface trong tài liệu dùng để tra bản giải biên dịch tương ứng.
