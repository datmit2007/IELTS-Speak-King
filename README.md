# IELTS Speak King

Ứng dụng desktop để tạo bài luyện nghe từ video và tạo audio luyện nói. ASR và TTS chạy local sau khi cài các gói cần dùng. Windows x64 và macOS Apple silicon dùng chung giao diện, backend và định dạng bài luyện nghe.

## Chạy app

1. Trên Windows x64, giải nén ZIP rồi mở **IELTS Speak King.exe**. Windows cần Microsoft Edge WebView2 Runtime. Trên Mac Apple silicon chạy macOS 15 trở lên, mở DMG và kéo **IELTS Speak King.app** vào **Applications**. Gói Mac do CI tạo dùng chữ ký thử nghiệm cục bộ.
2. Vào **Create → Resource packs** để tải model và công cụ. App tải thành phần còn thiếu, kiểm tra checksum và tiếp tục tải khi đóng hộp thoại.
3. **Create → Speech to text** nhận tệp video hoặc URL. **Nano** và **Cohere Transcribe 2.0** tạo một bản chép có mốc từng từ. **Both models** mở bài sau khi Nano xong, rồi dùng 2.0 để lưu bản đối chiếu riêng. Bấm **Run reference pass** để tiếp tục lượt đối chiếu bị gián đoạn.
4. **Create → Speech to text → Text only** chép lời từ tệp audio hoặc video. Chọn **Auto-detect**, **Tiếng Việt** hoặc **English** và một model. App giữ nguyên tệp gốc. Trên màn hình chính, cuộn xuống **Your transcripts** ngay dưới **Your audio**. Bấm vào thẻ bản chép để xem lại, sao chép, chọn nơi lưu TXT hoặc xóa vĩnh viễn sau khi xác nhận. Tên TXT mặc định lấy từ tên tệp nguồn.
   Bản chép **Text only** mới có mốc như **[00:00]**, **[00:30]** và **[01:00]** để dò lại bản thu. Với hội thoại, tải thêm **Speaker breaks · Pyannote** trong **Resource packs** để ngắt đoạn và thêm nhãn như **Speaker 1** ở đầu mỗi lượt nói. Trong **Speakers**, chọn số người nếu đã biết, **Auto** để app ước lượng hoặc **Off** để chỉ chép lời kèm mốc thời gian. Khi một người nói lại, app dùng lại nhãn của người đó trong cùng bản chép. Cohere chép lời, còn Pyannote và TitaNet chạy tách người nói trên máy qua sherpa-onnx.
5. **Create → Text to speech** hỗ trợ **Chatterbox**, **Qwen3** và **Higgs**, tối đa 20 dòng mỗi lượt. Mỗi dòng tạo một WAV. Qwen3 có chế độ **Reference voice** và **VoiceDesign preset**. Higgs dùng giọng mẫu WAV kèm lời trong bản thu. App giữ model giữa các lượt. Bấm **Unload model** để giải phóng bộ nhớ.

Ở chế độ **Video** trên desktop, video gốc được chuyển vào thư viện sau khi bài sẵn sàng. Khi nhập từ trình duyệt, app lưu một bản sao. Trong player, bấm mốc hoặc từng từ để tua. **T** ẩn hoặc hiện transcript, và **CC** chuyển sang phụ đề ngang.

App tách âm thanh từ video gốc để bắt đầu nhận dạng trong lúc chuẩn bị video. Trên Mac, app giữ WebM 8-bit khi trình phát hỗ trợ cả hình và tiếng. Nếu phải mã hóa lại, app thử VideoToolbox trước và dùng libx264 khi cần. Bài mở sau khi cả video và bản chép chính đã sẵn sàng.

Bấm **Export ZIP** ở thẻ video hoặc trên trang xem để tải gói gồm video, trang xem offline và phụ đề đã lưu. Bạn có thể đưa ZIP lên Drive, tải về Windows hoặc Mac, giải nén rồi mở **index.html** bằng trình duyệt.

Higgs dùng bản Higgs TTS 3 4B Q4_K_M với NVIDIA CUDA trên Windows và Apple Metal trên Mac. Mac chạy Cohere, Chatterbox và Qwen3 bằng CPU. **Resource packs** tải các thành phần còn thiếu vào `Resource Pack/Models/` và `Runtime/`.

## Dữ liệu trên máy

Mở **Storage** để xem dung lượng log và tệp còn sót. **Clean up** yêu cầu xác nhận trước khi xóa. Các dự án dở dang chỉ được dọn khi bạn chọn từng mục. Log tác vụ mới tối đa 1 MiB mỗi file.

| Thư mục | Nội dung |
| --- | --- |
| Projects/asr/ | Video, bản chép chính, bản dịch và bản đối chiếu nếu có |
| Projects/transcripts/ | Bản chép Text only cùng tên tệp nguồn, thời điểm tạo, ngôn ngữ và model |
| Projects/tts/ | WAV và JSON của các câu đã tạo, nhóm theo ngày UTC+7 |
| Projects/voices/ | Giọng tham chiếu |
| Projects/.state/ | Catalog, tiến độ xem và trạng thái xử lý |
| Resource Pack/ | Model và công cụ video |
| Runtime/ | Các môi trường Python của model |

Git bỏ qua thư viện, tài nguyên cài trên máy và tệp build. Xem **AGENTS.md** để sửa, dịch và dựng lại bài.

Windows lưu dữ liệu cạnh file EXE. Mac lưu dữ liệu trong `~/Library/Application Support/IELTS Speak King`.

## Phát triển trên Windows

- **index.html** và **app/** là giao diện và workflow mà EXE đọc trực tiếp. **desktop/** chứa mã launcher. Sau khi sửa giao diện, tải lại trang. Sau khi sửa Python, khởi động lại app.
- Đóng EXE rồi chạy **Run-Development.ps1** để thử trên trình duyệt với cùng thư viện. Dùng **-Port** nếu cần cổng khác.
- Chạy **Build-Desktop.ps1** để build EXE. Với bản clone sạch, trỏ **SPEAK_KING_BUILD_PYTHON** tới Python Windows x64 3.12 đã cài **filelock**. Bản cài hiện có mặc định dùng Python trong **App Files/**. Dùng **-RefreshRuntimes** cùng Python bên ngoài để dựng lại Python tối thiểu.
- Kiểm thử bằng **python -B -m unittest discover -s app/tests -v**.
- Từ bản đã build, chạy **python -B build_share.py** để tạo ZIP desktop trong **Share/**. Thêm **--include-chatgpt-voice** nếu muốn kèm giọng mẫu từ **Projects/voices/chatgpt/**. Người nhận cài model qua **Resource packs** và có thể thêm giọng mẫu bằng **Add reference voice**.

## Phát triển trên macOS

- Mã launcher Swift và script build nằm trong **macos/**. Launcher mở cùng `index.html` trong WKWebView và chạy cùng `app/server.py` bằng Python 3.12 arm64 đóng gói trong app.
- Trên Mac Apple silicon có Xcode Command Line Tools, chạy `python3 -B macos/build.py --output Share/IELTS-Speak-King-macos-arm64.dmg` để build và thử backend. Thêm `--smoke-ui` để mở app và kiểm tra thư viện trong WKWebView.
- Workflow **Desktop packages** trên GitHub Actions chạy kiểm thử và xuất hai gói cài đặt riêng.
