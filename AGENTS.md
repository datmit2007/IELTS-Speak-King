# Hướng dẫn làm việc với IELTS Speak King

## App và dữ liệu

- EXE chạy trực tiếp **index.html** và **app/**. Mã launcher nằm trong **desktop/**, kiểm thử trong **app/tests/**. Xem **README.md** để chạy và build trên Windows.
- Dữ liệu hoạt động nằm trong **Projects/asr/**, **Projects/tts/**, **Projects/voices/** và **Projects/.state/**. Giữ URL **/app/Projects/** tương thích với các bài đã tạo. **Resource Pack/** chứa model và công cụ. **Runtime/** chứa môi trường model. Gỡ pack giữ dữ liệu trong **Projects/**.

## Tạo bài và audio

- Trong **Create → Speech to text**, chọn **Nano** (asr-mode nano), **Cohere Transcribe 2.0** (full) hoặc **Both models** (both, mặc định). Chế độ một model ghi **transcript.json** với mốc từng từ tính bằng mili giây và dựng **index.html**. Trường model ghi tên model chính.
- **Both models** dùng Nano cho bản chính và mở bài ngay khi video và trang sẵn sàng. Sau khi Nano thoát, 2.0 ghi **transcript.reference.json** theo từng đoạn. Dùng **Run reference pass** hoặc **--reference-only** với transcript.json để tiếp tục. Cùng nguồn và cùng model chính có thể dùng lại bài cũ cùng bản dịch. Model chính khác tạo bài riêng. Với URL mới, yt-dlp tải video trong lúc model chính nạp.
- Create trong desktop và nhập trực tiếp qua workflow chuyển video gốc vào bài sau khi dựng trang. Bản gốc cần chuyển định dạng mang tên **source** kèm đuôi gốc. Create qua trình duyệt lưu bản sao. Video từ YouTube dùng tiêu đề làm tên thư mục và phát từ **video.mp4** hoặc **video.webm**.
- TTS đi qua **app/tts_workflow.py**, **app/tts_session.py**, **app/tts_worker.py** và worker **app/shadowing.py**, với môi trường riêng của Chatterbox hoặc QwenTTS. Mỗi dòng sinh một WAV và JSON có câu gốc, tên/ID model, thời điểm UTC+7, sample rate, thời lượng và preset hoặc mô tả VoiceDesign đã dùng. Áp dụng preset trong bộ nhớ, không ghi đè cấu hình TTS gốc hay **Resource Pack/Models/QwenTTS/voice_design.json**.
- Đóng hộp Create, chuyển sang nghe hoặc tải lại giữ worker TTS. Chỉ Unload, đổi model, bắt đầu ASR hoặc tắt app mới giải phóng worker. Chờ worker cũ thoát trước khi nạp model khác hoặc chạy ASR. ASR và TTS dùng chung khóa xử lý. Đổi preset trong cùng model không nạp lại worker. Trạng thái cạnh Create phản ánh worker đang sống.

## Sửa và dịch bài

1. Trước khi dịch, rà tiếng Anh theo ngữ cảnh và bản đối chiếu cùng mốc thời gian nếu có. Sửa lỗi nhận dạng có căn cứ, gồm tên riêng và thuật ngữ, nhất quán toàn bài. Với chỗ chưa rõ, giữ tiếng Anh và tiếp tục dịch.
2. Đọc liền các khối rồi chỉnh ranh giới trong phạm vi yêu cầu. Lấy 12–14 từ làm mốc mềm. Gộp đoạn bị cắt giữa câu và tách đoạn dài ở cuối câu hoặc chỗ chuyển ý. Giữ trọn tên riêng và cụm từ đi liền.
3. Giữ thứ tự lời nói và mốc từng từ. Đặt start_ms và end_ms của khối theo từ đầu và cuối. Giữ ID của khối nguyên vẹn và cấp ID duy nhất cho khối mới. Nếu sửa en thì đồng bộ words[].text. Khi đổi số từ, phân lại mốc trong khoảng thời gian cụm đã sửa.
4. Điền vi tự nhiên, đủ nghĩa, nhất quán tên riêng, thuật ngữ và ngôi xưng. Đọc bản chính và bản đối chiếu cùng lượt khi có thể. Ghi các thay đổi vào transcript.json UTF-8 trong một lần. Kiểm tra mốc, ID, en khớp words[].text và video còn cùng thư mục. Với bản dịch toàn bài, kiểm tra mỗi khối đều có vi.
5. Với bản dịch toàn bài, sau khi bản đối chiếu hoàn tất nếu có, chạy workflow một lần với **--no-open --finalize**. Lệnh dựng trang, đánh dấu đã chốt và dọn bản đối chiếu. Với bản dịch một phần hoặc khi người dùng muốn giữ bản đối chiếu, chỉ dùng **--no-open**. Kiểm tra phụ đề Anh–Việt và đường dẫn video sau khi chạy.

Dùng **app/player.html** làm mẫu. Các bài dùng chung **app/player.css** và **app/player.js**.

## Chạy workflow từ PowerShell

Chạy từ thư mục chứa EXE và thay đường dẫn bên dưới bằng bài cần dựng.

```powershell
$env:SPEAK_KING_HOME = (Get-Location).Path
$env:SPEAK_KING_RUNTIME = Join-Path $env:SPEAK_KING_HOME 'App Files\runtime'
& '.\App Files\runtime\core\python.exe' -B -u .\app\workflow.py '.\Projects\asr\<tên bài>\transcript.json' --no-open
```

Khi nhập video từ shell, dùng đường dẫn tệp hoặc URL thay cho transcript.json và thêm **--asr-mode nano**, **--asr-mode full** hoặc **--asr-mode both** theo yêu cầu. Đặt đường dẫn có khoảng trắng trong dấu ngoặc kép.
