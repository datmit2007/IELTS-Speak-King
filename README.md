# IELTS Speak King

Ứng dụng Windows để tạo bài luyện nghe từ video và tạo audio luyện nói. ASR và TTS chạy local sau khi cài các gói cần dùng.

## Chạy app

1. Giải nén bản desktop và mở **IELTS Speak King.exe**. Windows cần Microsoft Edge WebView2 Runtime.
2. Vào **Create → Resource packs** để tải model và công cụ. App tải thành phần còn thiếu, kiểm tra checksum và tiếp tục tải khi đóng hộp thoại.
3. **Create → Speech to text** nhận tệp video hoặc URL. **Nano** và **Cohere Transcribe 2.0** tạo một bản chép có mốc từng từ. **Both models** mở bài sau khi Nano xong, rồi dùng 2.0 để lưu bản đối chiếu riêng. Bấm **Run reference pass** để tiếp tục lượt đối chiếu bị gián đoạn.
4. **Create → Text to speech** hỗ trợ **Chatterbox** và **Qwen3**, tối đa 20 dòng mỗi lượt. Mỗi dòng tạo một WAV. Bạn có thể dùng giọng mẫu, hoặc chọn **VoiceDesign preset** với Qwen3. App giữ model giữa các lượt. Bấm **Unload model** khi muốn giải phóng bộ nhớ.

Khi nhập tệp từ app desktop, video gốc được chuyển vào thư viện sau khi bài sẵn sàng. Khi nhập từ trình duyệt, app lưu một bản sao. Trong player, bấm mốc hoặc từng từ để tua. **T** ẩn hoặc hiện transcript, và **CC** chuyển sang phụ đề ngang.

## Dữ liệu trên máy

| Thư mục | Nội dung |
| --- | --- |
| Projects/asr/ | Video, bản chép chính, bản dịch và bản đối chiếu nếu có |
| Projects/tts/ | WAV và JSON của các câu đã tạo, nhóm theo ngày UTC+7 |
| Projects/voices/ | Giọng tham chiếu |
| Projects/.state/ | Catalog, tiến độ xem và trạng thái xử lý |
| Resource Pack/ | Model và công cụ video |
| Runtime/ | Các môi trường Python của model |

Git bỏ qua thư viện, tài nguyên cài trên máy và tệp build. Xem **AGENTS.md** để sửa, dịch và dựng lại bài.

## Phát triển trên Windows

- **index.html** và **app/** là giao diện và workflow mà EXE đọc trực tiếp. **desktop/** chứa mã launcher. Sau khi sửa giao diện, tải lại trang. Sau khi sửa Python, khởi động lại app.
- Đóng EXE rồi chạy **Run-Development.ps1** để thử trên trình duyệt với cùng thư viện. Dùng **-Port** nếu cần cổng khác.
- Chạy **Build-Desktop.ps1** để build EXE. Với bản clone sạch, trỏ **SPEAK_KING_BUILD_PYTHON** tới Python Windows x64 3.12 đã cài **filelock**. Bản cài hiện có mặc định dùng Python trong **App Files/**. Dùng **-RefreshRuntimes** cùng Python bên ngoài để dựng lại Python tối thiểu.
- Kiểm thử bằng **python -B -m unittest discover -s app/tests -v**.
- Từ bản đã build, chạy **python -B build_share.py** để tạo ZIP desktop trong **Share/**. Thêm **--include-chatgpt-voice** nếu muốn kèm giọng mẫu từ **Projects/voices/chatgpt/**. Người nhận cài model qua **Resource packs** và có thể thêm giọng mẫu bằng **Add reference voice**.
