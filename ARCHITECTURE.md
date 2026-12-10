# Architecture Record · Day 24 · Track 3

Tài liệu mô tả thiết kế hệ multi-agent điều tra khiếu nại đơn hàng Olist theo hướng rules-only trong `src/student_agent/workflow.py`.

## 1. System overview

`day24 run` đọc từng file trong `inputs/<case_id>.json`, ghi event `case_received`, tạo một phiên `Investigation` và gọi `solve_case(case, gateway, trace)`. Luồng xử lý đi qua bốn tầng rõ ràng:

```text
inputs/<case_id>.json
   │
   ▼
day24 run (CLI) ──► Coordinator ──► Specialist agents ──► Verifier ──► outputs/<case_id>.json
                         │                 │                 │          traces/trace.jsonl
                         │                 ▼                 │
                         │         ResilientGateway          │
                         │    (idempotency, retry, timeout)  │
                         │                 │                 │
                         │                 ▼                 │
                         │        MCP Evidence Gateway       │
                         └──────────────► Trace ◄────────────┘
```

1. **Coordinator** kiểm tra `referenced_order_ids`, giao việc đầu tiên cho `order-agent`, rồi dựa vào từ khóa giao hàng trong `customer_message` (`"arrived"`, `"package"`, `"late"`, `"never received"`) để chọn nhánh **Shipment** hoặc nhánh **Payment/Refund**.
2. **Specialist agents** (`order-agent`, `payment-agent`, `shipment-agent`, `refund-agent`, `policy-agent`) gọi đúng các MCP tool thuộc miền của mình qua `ResilientGateway`.
3. **Verifier** kiểm tra các invariant nội bộ trên kết luận, số tiền hoàn, entity và danh sách `evidence_ref` trước khi ghi `verification_completed`. Nếu có bất kỳ thiếu sót dữ liệu hoặc vi phạm invariant nào, hệ thống hạ cấp an toàn về `insufficient_evidence` thay vì đoán dữ liệu.
4. **CLI** kiểm tra output theo `l3a-output-v2.schema.json`, ghi nguyên tử ra `outputs/<case_id>.json`, xóa cache của case và ghi `case_finalized`.

## 2. Agent ownership

| Actor | Tool được phép gọi | Input | Trách nhiệm | Output / handoff |
| --- | --- | --- | --- | --- |
| `coordinator` | Không gọi tool | Bản ghi `case` (`case_id`, `customer_id`, `referenced_order_ids`, `customer_message`) | Kiểm tra case có đúng 1 `order_id`, định tuyến sang nhánh giao hàng hoặc thanh toán/hoàn tiền, tổng hợp kết luận cuối | Ghi `task_assigned` cho specialist và chuyển kết quả nháp sang `verifier` |
| `order-agent` | `get_order`, `get_order_items`, `get_seller` | `order_id`, `customer_id`, hoặc `seller_id` đã thấy trong item | Xác minh đơn tồn tại và khớp `customer_id`; lấy danh sách item (`price`, `freight_value`, `shipping_limit_date`, `seller_id`) khi nhánh nghiệp vụ yêu cầu; tra `get_seller` khi đơn `unavailable` có đúng 1 seller | Trả thông tin đơn, item, seller; cập nhật `affected_entities` và ghi `handoff` (`RECORD_FOUND` / `RECORD_NOT_FOUND`) |
| `payment-agent` | `get_payments` | `order_id` đã xác minh | Lọc giao dịch `captured`, phát hiện capture trùng cùng `(authorization_id, payment_value)`, đối chiếu tổng đã thu với tổng `price + freight_value` | Phân loại `duplicate_charge`, `payment_mismatch`, `valid_split_payment`, hoặc chuyển tiếp cho `refund-agent` khi đơn `canceled`/`unavailable` |
| `shipment-agent` | `get_shipment` | `order_id`, `order_estimated_delivery_date`, `order_delivered_customer_date` | Lấy tracking vận chuyển, phát hiện lệch ngày giao giữa `order` và `shipment`, so ngày lịch giao thực tế với ngày hẹn và so thời điểm `handed_to_carrier_at` (cả ngày và giờ) với `max(shipping_limit_date)` | Phân loại `unsupported_claim`, `late_delivery_seller` hoặc `late_delivery_logistics` kèm phí vận chuyển hoàn |
| `refund-agent` | `get_refunds` | `order_id`, tổng tiền đã capture và `payment_references` | Đối chiếu `payment_reference`, số tiền, trạng thái refund (`failed` hay `pending`/`processing`/`requested`) và hạn SLA theo `received_at` | Phân loại `refund_failed`, `refund_pending`, hoặc báo chưa có refund để áp policy hoàn toàn bộ |
| `policy-agent` | `get_policy` | `topic` (`refund`, `late_delivery`, `refund_sla`, `payments`, `data_sources`) và tên điều khoản cần kiểm | Lấy văn bản chính sách từ MCP, xác minh điều khoản bắt buộc có mặt trước khi áp luật | Ghi `policy_decided` kèm `evidence_ref` của policy và trả nội dung luật cho `coordinator` |
| `verifier` | Không gọi tool | Output nháp, tập `evidence_refs`, `affected_entities`, `refund_ids` | Kiểm tra toàn bộ invariant ở mục 6 trước khi chốt output | Ghi `verification_completed` với `PASS` hoặc mã lý do hạ cấp sang `insufficient_evidence` |

Phạm vi tool được giới hạn chặt theo miền: `coordinator` và `verifier` chỉ xử lý dữ liệu trong bộ nhớ, không có quyền gọi MCP. Hai tool `get_customer` và `get_product` không được gọi vì 11 loại vấn đề nghiệp vụ đều xác định đủ từ đơn hàng, item, thanh toán, vận chuyển, hoàn tiền, seller và policy.

## 3. Giao tiếp giữa các agent

- **Message envelope và correlation theo `case_id`:** Mọi lượt giao việc trong `Investigation.read()` đều gắn cứng `case_id` cùng `actor`, tên tool và tham số truy vấn (`order_id`, `seller_id` hoặc `topic`). `case_id` đồng thời nằm trong `idempotency_key` của `ResilientGateway` và trong từng dòng sự kiện của `TraceWriter`.
- **Điều kiện handoff:** Mỗi lần specialist hoàn tất một lệnh đọc MCP, hàm `read()` ghi tuần tự `task_assigned` (`coordinator` → specialist, `decision_code = tool.upper()`) → `tool_result_consumed` (specialist, kèm `[evidence_ref]`) → `handoff` (specialist → `coordinator`, `decision_code = "RECORD_FOUND"` nếu `data.found` là true, ngược lại `"RECORD_NOT_FOUND"`). Nếu bản ghi không tồn tại (`found=false`) hoặc ID/topic trả về lệch với tham số yêu cầu (`ENTITY_MISMATCH`), specialist ném `MissingEvidence` để dừng nhánh ngay lập tức và chuyển sang `verifier` lập kết luận `insufficient_evidence` có giữ lại ref đã nhận.
- **Timeout và chống vòng lặp:** Mỗi lời gọi MCP chịu giới hạn `call_timeout = 60s` và `max_attempts = 3` trong `ResilientGateway`. Đồ thị phối hợp giữa các agent là một DAG chạy một chiều (`order-agent` → nhánh `shipment-agent` hoặc `payment-agent`/`refund-agent` → `policy-agent` → `verifier`), không có bước quay vòng hay giao lại việc đã hoàn thành.
- **Nguyên tắc trace:** Trace chỉ ghi mã sự kiện, actor/target, `decision_code`, `tool_name` và `evidence_refs` theo `trace-event-v1.schema.json`; tuyệt đối không ghi prompt, nội dung lời khai khách hàng, dữ liệu cá nhân hay suy luận nội bộ.

## 4. Evidence lifecycle

1. **Validate envelope:** `EvidenceGateway` kiểm tra từng phản hồi MCP theo `contracts/schemas/mcp-evidence-response-v1.schema.json` trước khi trả về cho agent.
2. **Lưu và liên kết `evidence_ref`:** `Investigation.read()` lưu `evidence_ref` vào danh sách `self.refs` của riêng phiên điều tra, đối chiếu `order_id`/`seller_id`/`topic` khớp với tham số đã hỏi, và lập tức phát `tool_result_consumed` gắn ref đó với đúng specialist đã đọc.
3. **Ánh xạ vào output:** Dữ liệu từ evidence điền trực tiếp vào `affected_entities` (`order_ids`, `item_ids`, `seller_ids`, `payment_references`, `shipment_ids`), `data_conflicts` (khi lệch ngày giao), và `financial_resolution.refund_lines[].entity_id` (gắn với `order_id`, `payment_reference` bị trùng hoặc `refund_id` bị lỗi). Với các bước đọc chính sách, `policy-agent` ghi thêm `policy_decided` trỏ về đúng `evidence_ref` của `get_policy`.
4. **Bằng chứng của sự vắng mặt:** Khi server trả envelope hợp lệ với `data.found = false`, `evidence_ref` vẫn được giữ trong `self.refs`, ghi `tool_result_consumed` và trích dẫn trong output `insufficient_evidence`.
5. **Cô lập giữa các case và provenance:** `idempotency_key(case_id, tool, args)` chứa `case_id` nên cache không bao giờ dùng chéo case; ngoài ra `cli.py` gọi `gateway.forget_case(case_id)` sau mỗi case. Khi chạy `day24 package`, các bản ghi tương ứng từ `mock-data/audit.jsonl` được trích vào `submission/submission.zip` để phục vụ kiểm tra provenance.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 (thực tế gặp `"503 service unavailable, try again"`) | Có: tối đa 3 lần, exponential backoff + jitter (`base_delay=0.5s`, `max_delay=8s`, `jitter=0.25`), `call_timeout=60s` (`resilience.py`) | Hết 3 lần thử thì ném `GatewayError(transient)`, CLI ghi `insufficient_evidence` (`fallback.py`) cho case đó và tiếp tục các case sau | `verification_completed`, `FALLBACK_TOOL_TRANSIENT` |
| Not found / ngoài phạm vi (`"outside the scope of case"`) | Không: lỗi `not_found` / `invalid_request` được cache âm theo idempotency key; bản ghi `data.found=false` không phải exception | Với `data.found=false`, workflow tự hạ cấp sang `insufficient_evidence` và giữ ref của phản hồi; với `GatewayError`, CLI ghi fallback | `GET_ORDER_NOT_FOUND` (khi workflow xử lý) hoặc `FALLBACK_TOOL_NOT_FOUND` / `FALLBACK_TOOL_INVALID_REQUEST` |
| Response sai evidence contract | Không | Fallback `insufficient_evidence`, không dùng dữ liệu hỏng | `verification_completed`, `FALLBACK_TOOL_INVALID_RESPONSE` |
| LLM lỗi / timeout / JSON hỏng | Failover qua provider kế tiếp, circuit breaker (`llm_gateway.py`) | Rule fallback bắt buộc (bản nộp hiện tại chạy thuần luật nên không phụ thuộc LLM) | Không trace prompt; chỉ ghi `provider` vào attributes nếu dùng LLM |
| Source conflict | Không | Khi `order.order_delivered_customer_date` khác `shipment.delivered_at`, gọi `get_policy(topic="data_sources")`, chọn nguồn `shipment` theo chính sách và ghi đủ vào `data_conflicts` (`PREFER_CARRIER_TRACKING`). Nếu policy không nêu rõ nguồn `shipment` thì hạ cấp | `policy_decided` (`DELIVERY_DATE`), hoặc `verification_completed` với `DELIVERY_SOURCE_UNRESOLVED` |
| Invalid specialist result | Không | Giữ lại các `evidence_ref` hợp lệ đã thu thập, trả `insufficient_evidence / needs_investigation`, `confidence = 0.2` và `recommended_refund_brl = 0` | `verification_completed` kèm mã lý do cụ thể (`CUSTOMER_MISMATCH`, `ENTITY_MISMATCH`, `REFUND_LINE_UNVERIFIED`, `SELLER_UNVERIFIED`, `VERIFICATION_FAILED`) |

Kiểm thử offline: `day24 simulate` và `pytest -q` (xem `docs/resilience.md`).

Chuỗi xử lý khi `mock-server` tiêm lỗi `"503 service unavailable, try again"`: server trả `ToolError` → `EvidenceGateway` chuyển tiếp lỗi lên `ResilientGateway` → `classify()` khớp các marker `"503"`, `"unavailable"`, `"try again"` trong `TRANSIENT_MARKERS` thành `ErrorKind.TRANSIENT` → `_call_with_retry()` chờ backoff và thử lại tối đa đủ 3 lần. Nếu cả 3 lần đều thất bại, `GatewayError(transient)` thoát ra `cli.py`, CLI ghi output fallback (`confidence=0.2`, hoàn `0 BRL`, không bịa `evidence_ref`) và chạy tiếp case kế tiếp.

## 6. Verification invariants

Trước khi finalize một case, `Investigation.verify()` (và sau đó là validator của CLI) kiểm tra các điều kiện sau; bất kỳ vi phạm nào đều hạ cấp kết luận về `insufficient_evidence / needs_investigation` thay vì tự sửa số liệu:

- **Entity scope:** Case phải tham chiếu đúng 1 `order_id`; `order.customer_id` phải khớp `case.customer_id`; dữ liệu trả về từ `get_order`, `get_seller`, `get_policy` phải khớp đúng định danh đã truy vấn.
- **Evidence ownership & linkage:** Danh sách `evidence_refs` không được rỗng và không chứa phần tử trùng; mọi ref đều do `gateway.call()` trả về trong cùng `case_id` và đã được ghi `tool_result_consumed` trong trace; `day24 verify` kiểm lại toàn bộ ref trong `mock-data/audit.jsonl` thuộc đúng key của học viên.
- **Money totals & entity linkage:** Mọi phép tính tiền dùng `Decimal` làm tròn 2 chữ số thập phân; từng dòng trong `refund_lines` phải có `amount_brl >= 0` và `entity_id` thuộc tập entity hoặc `refund_id` đã xác minh trong case; tổng `refund_lines[].amount_brl` phải bằng `recommended_refund_brl` đến từng cent.
- **Status / responsibility / action consistency:** `case_status == "no_action"` bắt buộc `recommended_refund_brl == 0`; `case_status == "action_required"` phải có ít nhất 1 action trong `resolution_actions`; danh sách `resolution_actions` không trùng lặp; nếu `responsible_parties` có `party_type == "seller"` thì `party_id` phải nằm trong `affected_entities.seller_ids`.
- **Confidence bounds:** `0 <= confidence <= 1` (`0.97` cho kết luận xác minh đầy đủ, `0.2` cho `insufficient_evidence`).
- **Schema compliance:** `cli.py` validate mọi output theo `l3a-output-v2.schema.json` và `TraceWriter` validate mọi event theo `trace-event-v1.schema.json`.

## 7. Reproducibility

- **Môi trường & cấu hình:** Chạy thuần luật (rules-only, không dùng LLM) trong `.venv` trên Windows với Python `3.11.18`, cài gói từ `pyproject.toml` bằng `pip install -e ".[dev]"` (và `.[dev,advanced]` cho phần bonus). Bộ dữ liệu là `l3a / olist-v2` gồm 100 case dựng từ Olist (Kaggle) và `day26-cases-v2.zip`. Key xác thực đọc từ `.env` local (không commit).
- **Concurrency & tính ngẫu nhiên:** `day24 run` duyệt tuần tự 100 case (`concurrency = 1`), các lệnh gọi MCP trong mỗi case chạy tuần tự. `day24 mock-server` mặc định không cố định seed và `RetryPolicy` áp dụng jitter ngẫu nhiên ±25%, nên ở mức `fault > 0` số retry và tập case fallback có thể dao động giữa các lần chạy.
- **Lệnh tái lập thí nghiệm và đóng gói:** Mở hai terminal đã kích hoạt `.venv`. Cấu hình cùng `MCP_API_KEY` trong `.env` và đặt `MCP_ENDPOINT=http://127.0.0.1:8014/mcp` ở terminal client (hoặc dùng cổng mặc định `8001` khi chạy thường). Với từng mức `F` ∈ `{0, 0.05, 0.2}`, khởi động mới server và chạy:

```powershell
# Terminal 1
day24 mock-server --port 8014 --fault-rate <F>

# Terminal 2
$env:MCP_ENDPOINT = "http://127.0.0.1:8014/mcp"
day24 run --note "fault=<F>"
day24 validate
```

Sau khi hoàn tất thí nghiệm, khởi động lại server với `--fault-rate 0` rồi chạy lần nộp cuối:

```powershell
day24 run --note "final"
day24 validate
day24 package
day24 verify --mssv 2A202603755
```
