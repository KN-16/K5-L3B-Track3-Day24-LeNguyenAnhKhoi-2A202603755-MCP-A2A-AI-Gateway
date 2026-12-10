# Bonus Day 24 · MCP Apps & AG-UI

Thư mục này chứa cả hai bài nâng cao, dùng chung host web local tại `advanced/host.py` (chạy từ thư mục gốc repo sau khi bài chính đã có `outputs/` và `traces/trace.jsonl`).

## Cài đặt và khởi chạy

1. Cài thêm dependency cho phần nâng cao và bật `mock-server` ở terminal 1:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,advanced]"
.\.venv\Scripts\day24.exe mock-server --port 8015 --fault-rate 0.05
```

2. Mở host local ở terminal 2:

```powershell
$env:MCP_ENDPOINT = "http://127.0.0.1:8015/mcp"
.\.venv\Scripts\python.exe -m uvicorn advanced.host:app --host 127.0.0.1 --port 8016
```

3. Truy cập `http://127.0.0.1:8016`:

- **Tab Duyệt kết quả (MCP Apps):** Chọn case và bấm **Mở case**. Host gọi MCP server `case-review` (`advanced/review.py`) để nạp resource `ui://case-review/review.html` và kết quả tool `review_case(case_id)` vào iframe sandbox qua `postMessage`. Người duyệt kiểm tra kết luận, tiền hoàn, xung đột nguồn, liên kết agent–`evidence_ref`, timeline và có thể đánh dấu case (gọi `flag_case`, chỉ ghi vào `review/flags.jsonl`, không chạm `outputs/`). Có thể kết nối trực tiếp server qua stdio bằng `.\.venv\Scripts\python.exe -m advanced.review` từ thư mục gốc repo.
- **Tab Điều tra trực tiếp (AG-UI):** Chọn case và bấm **Chạy điều tra**. Backend bọc `solve_case` bằng `LiveGateway` và `LiveTrace` (`advanced/investigate.py`), mã hóa SSE qua `EventEncoder` để stream `TOOL_CALL_*`, `STEP_*` và `STATE_DELTA` theo thời gian thực. Khi gặp lỗi 503 ở `--fault-rate 0.05`, giao diện hiển thị tool vừa retry và vẫn hoàn tất. Sau đó có thể hỏi tiếp trong cùng thread về tiền hoàn, trách nhiệm hoặc `evidence_ref` từ output vừa lưu. Trace demo ghi riêng ra `traces/agui-trace.jsonl`.

## Kiểm thử

Chạy toàn bộ test bài chính và bài bonus từ gốc repo:

```powershell
.\.venv\Scripts\pytest.exe -q tests advanced/test_bonus.py
```
