# Kiến thức tổng quan và Tư vấn dịch vụ Cloud Server

## Cloud Server là gì và Khác biệt với VPS thông thường
Cloud Server (máy chủ đám mây) là máy chủ ảo được triển khai trên một cụm hạ tầng gồm nhiều máy chủ vật lý kết nối với nhau và hệ thống lưu trữ phân tán tập trung (SAN/CEPH), thay vì chạy phụ thuộc trên một máy chủ vật lý đơn lẻ như VPS truyền thống.
- **Tính sẵn sàng cao (High Availability - HA):** Nếu một node máy chủ vật lý trong cụm gặp sự cố phần cứng, hệ thống tự động di chuyển (failover) máy chủ ảo sang node khác hoạt động bình thường, giảm thiểu tối đa thời gian gián đoạn (downtime).
- **Khả năng mở rộng linh hoạt (Scalability):** Cho phép nâng cấp hoặc hạ cấp tài nguyên (vCPU, RAM, ổ cứng NVMe) nhanh chóng theo nhu cầu tải thực tế mà không cần cài đặt lại hệ điều hành.
- **Hiệu năng lưu trữ tập trung:** Dữ liệu được nhân bản (replicate) trên nhiều ổ cứng tốc độ cao, đảm bảo an toàn dữ liệu và tốc độ đọc/ghi ổn định.

## Khi nào doanh nghiệp nên chọn Cloud Server thay vì VPS?
- **Website & Hệ thống thương mại điện tử:** Các nền tảng bán hàng, cổng thanh toán có lưu lượng truy cập biến động mạnh theo chiến dịch khuyến mãi cần mở rộng tài nguyên tức thì.
- **Phần mềm doanh nghiệp (ERP, CRM, Kế toán):** Các ứng dụng vận hành liên tục yêu cầu cam kết uptime cao và cơ chế dự phòng phần cứng tự động.
- **Hệ thống cơ sở dữ liệu và API Backend:** Các dịch vụ yêu cầu độ ổn định I/O cao, sao lưu snapshot nhanh trước mỗi lần cập nhật phiên bản phần mềm.

---

# Kiến thức tổng quan và Tư vấn dịch vụ Colocation (Thuê chỗ đặt máy chủ)

## Colocation là gì và Lợi ích khi đặt máy chủ tại Datacenter
Colocation (dịch vụ thuê chỗ đặt máy chủ) là hình thức doanh nghiệp sử dụng máy chủ vật lý có sẵn của mình và thuê không gian tủ rack (tính theo đơn vị U hoặc nguyên tủ Rack), nguồn điện, hệ thống làm mát, đường truyền Internet và hạ tầng bảo mật tại trung tâm dữ liệu (Datacenter) đạt chuẩn quốc tế (Tier III).
- **Hạ tầng điện & Làm mát dự phòng:** Hệ thống điện lưới 2 nguồn độc lập kết hợp bộ lưu điện UPS và máy phát điện dự phòng N+1, điều hòa chính xác duy trì nhiệt độ và độ ẩm tiêu chuẩn 24/7.
- **Kết nối mạng tốc độ cao & IP tĩnh:** Cung cấp cổng mạng băng thông trong nước và quốc tế ổn định, địa chỉ IP tĩnh riêng biệt và dễ dàng mở rộng băng thông khi cần.
- **An ninh vật lý nghiêm ngặt:** Kiểm soát ra vào nhiều lớp bằng thẻ từ/sinh trắc học, camera giám sát 24/7 và hệ thống phòng cháy chữa cháy khí sạch chuyên dụng cho thiết bị điện tử.
- **Tiết kiệm chi phí xây dựng phòng server nội bộ:** Doanh nghiệp không phải tốn chi phí đầu tư phòng máy, điện dự phòng, chống sét hay nhân sự trực vận hành hạ tầng vật lý tại văn phòng.

## So sánh Thuê chỗ đặt máy chủ (Colocation) và Thuê máy chủ riêng (Dedicated Server)
- **Quyền sở hữu thiết bị:** Với Colocation, doanh nghiệp tự mua và sở hữu phần cứng máy chủ; với Dedicated Server, doanh nghiệp thuê trọn gói cả phần cứng lẫn chỗ đặt từ nhà cung cấp.
- **Trách nhiệm bảo trì phần cứng:** Khi dùng Colocation, doanh nghiệp tự chịu trách nhiệm bảo hành, thay thế linh kiện khi hỏng hóc (kỹ thuật Datacenter hỗ trợ thao tác vật lý cơ bản như reboot/cắm màn hình KVM); với Dedicated Server, nhà cung cấp chịu trách nhiệm thay thế linh kiện lỗi miễn phí.
- **Đối tượng phù hợp:** Colocation phù hợp với doanh nghiệp đã đầu tư sẵn phần cứng chuyên dụng hoặc có yêu cầu tuân thủ nghiêm ngặt về kiểm soát vật lý thiết bị; Dedicated Server phù hợp với doanh nghiệp muốn tối ưu vốn đầu tư ban đầu (CAPEX) và chuyển sang chi phí vận hành hàng tháng (OPEX).

---

# Kiến thức tổng quan và Tư vấn dịch vụ Cloud GPU & GPU Server

## Cloud GPU là gì và Ứng dụng thực tế
Cloud GPU (máy chủ ảo tích hợp card đồ họa chuyên dụng) là giải pháp cung cấp sức mạnh tính toán song song từ các dòng GPU chuyên nghiệp (như NVIDIA A100, Tesla L4, Tesla T4, RTX A6000) trên nền tảng đám mây, giúp xử lý các tác vụ tính toán nặng mà CPU thông thường không đáp ứng hiệu quả.
- **Trí tuệ nhân tạo (AI) & Học sâu (Deep Learning):** Huấn luyện (training) và triển khai suy luận (inference) cho các mô hình ngôn ngữ lớn (LLM), thị giác máy tính (Computer Vision), nhận diện giọng nói và xử lý dữ liệu lớn (Big Data).
- **Đồ họa 3D & Render Video:** Dựng hình kiến trúc, kỹ xảo điện ảnh, render hình ảnh độ phân giải cao và xử lý video mượt mà.
- **Chạy trình giả lập Android & Kiểm thử ứng dụng:** Vận hành đồng thời nhiều giả lập (LDPlayer, BlueStacks, NoxPlayer) ổn định 24/7 cho kiểm thử phần mềm tự động hoặc vận hành ứng dụng.

## Nên chọn Cloud GPU ảo hóa (vGPU) hay GPU Server vật lý riêng?
- **Cloud GPU (vGPU - chia sẻ tài nguyên card GPU chuyên dụng):** Khởi tạo nhanh trong vài phút, chi phí theo tháng linh hoạt từ mức cấu hình nhỏ (vGPU 6GB – 120GB), dễ nâng cấp tài nguyên; phù hợp cho cá nhân, nhóm phát triển AI thử nghiệm mô hình, chạy giả lập hoặc suy luận AI quy mô vừa.
- **GPU Server (máy chủ vật lý gắn card GPU rời nguyên chiếc):** Toàn bộ tài nguyên CPU, RAM và 100% hiệu năng card GPU vật lý dành riêng cho một khách hàng, không chia sẻ ảo hóa; phù hợp cho doanh nghiệp huấn luyện mô hình AI lớn liên tục 24/7, xử lý đồ họa cường độ cao hoặc yêu cầu bảo mật phần cứng độc lập.

---

# Kiến thức tổng quan và Tư vấn dịch vụ Cloud Backup & Cloud Storage

## Phân biệt Cloud Storage và Cloud Backup
Mặc dù đều lưu trữ dữ liệu trên hạ tầng đám mây, hai dịch vụ này phục vụ hai mục đích vận hành khác nhau:
- **Cloud Storage (Lưu trữ đám mây):** Là không gian lưu trữ dữ liệu trực tuyến linh hoạt (Object Storage / File Storage) dùng để lưu trữ, đồng bộ và truy xuất tệp tin hàng ngày (tài liệu, hình ảnh, video camera, dữ liệu NAS, Data Lake) mọi lúc mọi nơi theo mô hình trả phí theo dung lượng sử dụng.
- **Cloud Backup (Sao lưu đám mây tự động):** Là giải pháp tạo các bản sao dự phòng định kỳ theo lịch trình (snapshot/backup toàn bộ máy chủ ảo) để phục hồi hệ thống về trạng thái an toàn trước đó khi xảy ra sự cố xóa nhầm dữ liệu, lỗi cập nhật phần mềm hoặc tấn công mã độc (ransomware).

## Nguyên tắc sao lưu dữ liệu an toàn cho doanh nghiệp (Quy tắc 3-2-1)
Để giảm thiểu rủi ro mất mát dữ liệu hoàn toàn trước sự cố phần cứng hoặc tấn công mạng, doanh nghiệp nên áp dụng nguyên tắc sao lưu **3-2-1**:
- **3 bản sao dữ liệu:** Giữ ít nhất 1 bản dữ liệu chính đang vận hành và 2 bản sao lưu dự phòng.
- **2 loại phương tiện lưu trữ khác nhau:** Ví dụ lưu trên ổ cứng máy chủ chính và lưu trên hệ thống Cloud Storage / thiết bị NAS độc lập.
- **1 bản lưu trữ ngoài địa điểm vật lý (Off-site):** Đưa ít nhất một bản sao lưu lên Cloud Backup/Cloud Storage ở trung tâm dữ liệu khác để đảm bảo an toàn ngay cả khi văn phòng hoặc máy chủ gốc gặp sự cố nghiêm trọng.
