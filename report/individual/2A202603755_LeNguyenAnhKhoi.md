# Báo cáo Day 24 · Track 3 · LeNguyenAnhKhoi · 2A202603755

Fork: https://github.com/KN-16/K5-L3B-Track3-Day24-LeNguyenAnhKhoi-2A202603755-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `00ae7919e6fc2075e1e8048075088142742ff7c1`

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Server không tiêm lỗi 503 nên cả 370 request (đo từ lần chạy dev) hoàn tất ngay ở lần thử đầu, không phát sinh retry hay fallback. |
| `fault=0.05` | 19 | 0 | Với xác suất lỗi độc lập 5% trên mỗi lượt gọi và `max_attempts=3`, kỳ vọng số retry cho 370 request là `370 × (0,05 + 0,05²) ≈ 19,4` (khoảng 19). Xác suất lỗi cả 3 lần là `0,05³ = 0,000125`, kỳ vọng dưới 0,05 case nên dự đoán không có fallback. |
| `fault=0.2` | 89 | 3 | Ở mức lỗi 20%, kỳ vọng số retry cho 370 request là `370 × (0,2 + 0,2²) ≈ 88,8` (khoảng 89) và số lượt hết cả 3 lần thử là `370 × 0,2³ ≈ 2,96` (khoảng 3 case fallback). Nếu có case dừng sớm qua fallback thì tổng request thực tế có thể hơi giảm dưới 370. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

Đối chiếu với `results/runs.csv` trên cùng bản `workflow_sha = 3ade0eabeaef`: ở điều kiện `fault=0`, dự đoán `0 retries` và `0 fallback_cases` khớp hoàn toàn với kết quả đo (`0 retries`, `0 fallback_cases` trên `370 requests`). Ở điều kiện `fault=0.05`, dự đoán là `19 retries` và `0 fallback_cases`, còn số đo thực tế là `16 retries` và `0 fallback_cases` trên `370 requests` — số fallback khớp, còn `retries` lệch `-3` lượt. Ở điều kiện `fault=0.2`, dự đoán là `89 retries` và `3 fallback_cases`, thực tế đo được `78 retries` và `1 fallback_cases` trên `367 requests` — thấp hơn dự đoán `11 retries` và `2 fallback_cases`. Hai nguyên nhân cơ chế giải thích độ lệch này: thứ nhất, lỗi 503 ở `mock-server` được lấy mẫu ngẫu nhiên độc lập không cố định seed, nên với kích thước mẫu `370` request, cả số lần lỗi tạm thời lẫn số sự kiện hiếm (lỗi liên tiếp 3 lần với xác suất `0,2³ = 0,008`) đều có phương sai đáng kể quanh giá trị kỳ vọng; thứ hai, ở điều kiện `fault=0.2`, việc `L3A_MOCK_068` hết 3 lần thử ngay ở lệnh `get_order` đầu tiên khiến 3 lệnh kế tiếp của case này (`get_payments`, `get_order_items`, `get_policy`) bị bỏ qua, làm tổng `requests` giảm từ `370` (ở `fault=0`) xuống `367` (ở `fault=0.2`) và kéo giảm số lượt có thể phát sinh retry.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | 3ade0eabeaef | 370 | 370 | 0 | 0 | 0 |
| `fault=0.05` | 3ade0eabeaef | 370 | 386 | 16 | 0 | 0 |
| `fault=0.2` | 3ade0eabeaef | 367 | 445 | 78 | 1 | 1 |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? Với `max_attempts = 3` (tối đa 2 lần retry cho mỗi request), tại điều kiện `fault=0.05`, toàn bộ `16 retries` đều khôi phục được phản hồi hợp lệ nên `failures = 0` và `fallback_cases = 0` trên cả 100 case. Khi nâng lên điều kiện `fault=0.2`, dù `78 retries` vẫn cứu được phần lớn lỗi 503 tạm thời, đã có `1` request gặp lỗi liên tiếp cả 3 lần thử (`failures = 1`), khiến `fallback_cases` tăng từ `0` (ở `fault=0.05`) lên `1` (ở `fault=0.2`). Như vậy cơ chế retry che kín hoàn toàn lỗi ở `fault=0.05`, còn bắt đầu phát sinh fallback ở `fault=0.2`.
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? `requests` đếm số lời gọi logic mà các agent gửi qua gateway, còn `server_calls` đếm tổng số lần gọi thực sự chạm tới MCP server (gồm lần thử đầu cộng tất cả các lần retry). Trong cả ba điều kiện `fault=0`, `fault=0.05` và `fault=0.2`, workflow không gọi trùng cặp `(case_id, tool, args)` nào nên `cache_hits = 0` và `inflight_joins = 0`; do đó `server_calls = requests + retries`. Phần chênh lệch `server_calls − requests` lần lượt là `370 − 370 = 0` ở `fault=0`, `386 − 370 = 16` ở `fault=0.05`, và `445 − 367 = 78` ở `fault=0.2`, khớp đúng cột `retries` của từng điều kiện.
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? Case duy nhất bị fallback ở `fault=0.2` là `L3A_MOCK_068`, hết cả 3 lần thử ngay tại `get_order` do lỗi `"503 service unavailable, try again"`. Khi `ResilientGateway` ném `GatewayError(transient)`, CLI chuyển `L3A_MOCK_068` sang output fallback với `primary_issue = insufficient_evidence`, `case_status = needs_investigation`, `confidence = 0,2`, `recommended_refund_brl = 0` và `evidence_refs = []`, kèm event `FALLBACK_TOOL_TRANSIENT` (tổng trace của cả lần chạy giảm từ `1507` event ở `fault=0` xuống `1495` event ở `fault=0.2`). So với kết quả ở điều kiện `fault=0` (`L3A_MOCK_068` là `valid_split_payment`, `no_action`, `confidence = 0,97`, hoàn `0 BRL`, action `EXPLAIN_SPLIT_PAYMENT` với 4 `evidence_ref`), fallback bảo vệ 99 case còn lại không bị dừng và ngăn hệ thống đoán bừa, nhưng đánh đổi bằng việc mất kết luận nghiệp vụ và bằng chứng bắt buộc của `L3A_MOCK_068`.

Về trình tự ghi nhận trong `results/runs.csv`: lần chạy `dev` (`2026-12-10T19:24:26Z`, tức `02:24:26` ngày `11/12/2026` UTC+7, `370 requests`, `0 fallback_cases`) dùng để xác nhận workflow hoạt động ổn định trước thí nghiệm. Commit dự đoán `00ae791` được tạo lúc `02:25:10` ngày `11/12/2026` (UTC+7, tức `2026-12-10T19:25:10Z`), trước dòng thí nghiệm `fault=0` đầu tiên lúc `2026-12-10T19:25:38Z`. Cả ba mức thí nghiệm và lần chạy `final` (`fault=0`, `370 requests`, `0 retries`, `0 fallback_cases`) chạy trên cùng `workflow_sha = 3ade0eabeaef` với `mock-server` khởi động mới cho mỗi mức, và `submission/submission.zip` được đóng gói từ lần chạy `final`.

## 2. Naive so với resilient (`day24 simulate`)

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: Trong kịch bản `server_503_twice`, bản `naive` bị `CRASH` ngay tại lần gọi server thứ `1` (`calls = 1`) khi gặp `RuntimeError: MCP tool get_order failed: 503 service unavailable`. Ở bản `resilient`, hàm `classify()` trong `src/student_agent/resilience.py` kiểm tra chuỗi lỗi đối chiếu với `TRANSIENT_MARKERS` (khớp `"503"` và `"unavailable"`) để phân loại thành `ErrorKind.TRANSIENT`, sau đó `_call_with_retry()` áp dụng `RetryPolicy(max_attempts=3)` với exponential backoff và jitter để thử lại cùng request đó. Nhờ vậy kịch bản vượt qua hai lần lỗi liên tiếp và kết thúc `OK` với `4 calls` và `2 retries`.

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

- **Case:** `L3A_MOCK_007`
- **Lời khách:** `"I paid for order 17730abfa8d9d28e57620c6e99043790 and never heard back. What happened?"`
- **Quá trình điều tra và bằng chứng:** `coordinator` giao việc cho `order-agent` gọi `get_order(order_id="17730abfa8d9d28e57620c6e99043790")`. Gateway trả về `evidence_ref` `ev_MOCK_ddRSDGkpE09WOgfhl9qE_lnNl7K5zda0` với `data.found = false`. `order-agent` ghi `tool_result_consumed` rồi bàn giao `RECORD_NOT_FOUND` về `coordinator` và dừng sớm nhánh tra cứu.
- **Kết luận và lý do:** `verifier` ghi `verification_completed` với mã `GET_ORDER_NOT_FOUND`, chốt `primary_issue = insufficient_evidence`, `case_status = needs_investigation`, `confidence = 0,2`, `responsible_parties = unknown`, hoàn `0 BRL` và đề xuất `ESCALATE_TO_MANUAL_REVIEW`. Đây không phải `unsupported_claim` vì bằng chứng `found=false` chỉ xác nhận hệ thống đơn hàng không có bản ghi cho mã đơn khách nêu, chứ không bác bỏ được lời khai thanh toán; việc trích dẫn chính `ev_MOCK_ddRSDGkpE09WOgfhl9qE_lnNl7K5zda0` là bằng chứng của sự vắng mặt.

### 3.2 Một case có `data_conflicts`

- **Case:** `L3A_MOCK_021`
- **Lời khách:** `"Order be8e82214fcaada34c6b645f54e20737 arrived 22 days late. I want compensation."`
- **Quá trình điều tra và bằng chứng:**
  - `order-agent` gọi `get_order` → `ev_MOCK_JAUJKcgkHE24Aa2OlL4lOPBri0Ol-bIn`: đơn có trạng thái `delivered`, ngày giao dự kiến `2017-12-18`, nhưng `order_delivered_customer_date` ghi `2018-01-08 17:35:24`.
  - `shipment-agent` gọi `get_shipment` → `ev_MOCK_Xk4KiRIWQjCgKKy6y4Toq41ILOyvdpod`: tracking của `carrier_loggi` (`shp_e7b02ba14ca27a5b`) ghi `delivered_at = 2018-01-09 19:35:24` và `handed_to_carrier_at = 2017-11-29 18:59:01`.
  - Do ngày giao giữa `order` (`2018-01-08`) và `shipment` (`2018-01-09`) lệch nhau, `policy-agent` gọi `get_policy(topic="data_sources")` → `ev_MOCK_4a8dtAUu1RRdLZ4yybaW5oSlUrbJrPHx`. Policy chọn tracking của hãng vận chuyển (`shipment`) làm nguồn chuẩn, nên workflow ghi vào `data_conflicts` (`field: "delivery_date"`, `sources: ["order", "shipment"]`, `selected_source: "shipment"`, `resolution_code: "PREFER_CARRIER_TRACKING"`).
  - `policy-agent` gọi `get_policy(topic="late_delivery")` → `ev_MOCK_c-KkLeUaQJXXN8PpcauzcSGU0G657GGA` để xác nhận quy tắc tính trễ theo ngày lịch và mức hoàn bằng tổng `freight_value`.
  - Vì ngày giao theo nguồn chuẩn `2018-01-09` sau ngày hẹn `2017-12-18` (trễ 22 ngày lịch), `order-agent` gọi `get_order_items` → `ev_MOCK_MvN57mU0_kdJbxjPnYwLKswngvlPxyou`, lấy `shipping_limit_date = 2017-12-04 03:31:44` và `freight_value = 14,10 BRL`.
- **Kết luận và lý do:** Thời điểm seller bàn giao cho hãng vận chuyển (`2017-11-29 18:59:01`) sớm hơn hạn `2017-12-04 03:31:44`, nên trách nhiệm thuộc `logistics_provider` (`carrier_loggi`). `verifier` ghi `PASS`, chốt `primary_issue = late_delivery_logistics`, `case_status = action_required`, `confidence = 0,97`, đề xuất hoàn `14,10 BRL` (`LATE_DELIVERY_FREIGHT`) và hành động `REFUND_FREIGHT`.

### 3.3 Một case bạn làm sai hoặc không chắc

- **Case:** `L3A_MOCK_005`
- **Lời khách:** `"Order 68664ce4c84bcf1e6682d90992c7504d: item out of stock and I was charged anyway."`
- **Quá trình điều tra và bằng chứng:**
  - `order-agent` gọi `get_order` → `ev_MOCK_zwayPnIqwbVbwL65zdDPl6i07gVpsQpz`: trạng thái đơn là `unavailable`.
  - `payment-agent` gọi `get_payments` → `ev_MOCK_dS68VYATfcQElczPwi5kDbpLoNjZhro-`: có 1 capture (`pay_295ddeba14b33f22`) trị giá `245,66 BRL`.
  - `refund-agent` gọi `get_refunds` → `ev_MOCK_e6DsRVJ_BIWW9rs2QaL5ondytKs1JT5T`: danh sách hoàn tiền rỗng (`[]`).
  - `order-agent` gọi `get_order_items` → `ev_MOCK_KBrdIO-JTtYCdaU8dHyq_C7My72NrIrq`: trả `items: []`, không có `item_id` hay `seller_id`.
  - `policy-agent` gọi `get_policy(topic="refund")` → `ev_MOCK_eVlzgxW9GKFc_f7LkQzrFVp9pJ4lxqR_`: quy định hoàn toàn bộ khoản đã capture theo `order_id`.
- **Điểm chưa chắc và cách sửa:** Phần phân loại `unavailable_order_paid`, `case_status = action_required`, `confidence = 0,97` và số tiền hoàn `245,66 BRL` (`ISSUE_FULL_REFUND`) có đủ căn cứ. Điểm tôi còn băn khoăn là trường `responsible_parties`: khi `get_order_items` trả danh sách rỗng, không có `seller_id` để phân biệt hết hàng do seller hay do lỗi đồng bộ tồn kho phía sàn, trong khi workflow đang gán mặc định `party_type = platform`. Nếu cải thiện thêm, tôi sẽ tách rõ phần quyết định hoàn tiền khỏi phần quy trách nhiệm, và dùng `party_type = unknown` khi dữ liệu item không cung cấp được thông tin seller.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Các tình huống `duplicate_charge`, `payment_mismatch`, `refund_pending`, `refund_failed` và xung đột ngày giao được bổ sung vào đơn Olist lịch sử (2016–2018), tạo phân bố gần đồng đều (9–10 case mỗi loại trên 100 case). Do đó không thể suy tỷ lệ từng loại khiếu nại hay tổng số tiền hoàn trong bài ra phân bố vận hành thực tế của Olist hay một sàn TMĐT hiện tại. |
| Lời khiếu nại sinh từ mẫu câu | Bộ định tuyến bằng từ khóa trong `workflow.py` đạt `0` case định tuyến sai trên 100 lời khai tiếng Anh sinh từ mẫu có sẵn, nhưng khi gặp tin nhắn tự nhiên nhiều ngôn ngữ, viết tắt hoặc ghép nhiều khiếu nại trong cùng một câu thì quy tắc từ khóa đơn giản có thể chọn nhầm nhánh điều tra. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Kết quả `0 fallback_cases` ở `fault=0.05` và `1 fallback_cases` ở `fault=0.2` chỉ phản ánh một mẫu lỗi 503 độc lập trên server local không độ trễ mạng. Trong môi trường production với sự cố sập dịch vụ kéo dài vượt cửa sổ retry của `RetryPolicy(max_attempts=3)` (~1,5–2 giây backoff) hoặc lỗi tương quan giữa nhiều microservice, số `fallback_cases` có thể cao hơn nhiều so với mức `1/100` đo được ở điều kiện `fault=0.2`. |
| Chấm bằng scorer so với đáp án có sẵn | `day24 verify` và các bài test local mới xác nhận đúng schema, provenance và tính nhất quán nội bộ của 100 output, chưa tự chứng minh điểm nghiệp vụ đối chiếu với đáp án ẩn của scorer, và cũng chưa đo được mức độ hài lòng hay tính dễ hiểu của phương án xử lý đối với nhân viên CSKH và khách hàng thật. |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

- **Công cụ AI đã sử dụng:** Sử dụng trợ lý AI (OpenAI Codex) để hỗ trợ đối chiếu và gợi ý code, cũng như hỗ trợ phản biện các nhận xét, đánh giá và phân tích trong quá trình hoàn thiện bài.
- **Tài liệu đã đọc:** `README.md`, `RULES.md`, `RUBRIC.md`, `CHECKPOINTS.md`, `SUBMISSION.md`, các hướng dẫn trong `docs/` (`GUIDE.md`, `mock-server.md`, `resilience.md`, `advanced/01-mcp-apps.md`, `advanced/02-ag-ui.md`) và các đặc tả schema/scoring trong `contracts/`.
- **Người đã trao đổi:** Không có; toàn bộ bài làm và kết quả được thực hiện độc lập theo quy định bài cá nhân.

## 6. Bonus (nếu làm)

Tôi thực hiện cả hai bài nâng cao **MCP Apps** và **AG-UI** trong thư mục `advanced/`, dùng chung host local `advanced/host.py`. Cách cài đặt, khởi chạy và kiểm thử được ghi rõ trong [advanced/README.md](../../advanced/README.md). Chạy kiểm thử `pytest -q tests advanced/test_bonus.py` đạt `67/67` passed (gồm 65 test bài chính và 2 test in-process/SSE cho phần bonus).

### 6.1 MCP Apps (`advanced/review.py`, `advanced/review.html`)

- **Triển khai & kiểm thử:** MCP server `case-review` chỉ đọc `outputs/` và `traces/trace.jsonl`, cung cấp `review_case(case_id)` gắn resource `ui://case-review/review.html` (MIME `text/html;profile=mcp-app`), `flag_case(case_id, reason_code)` với `visibility=["app"]` ghi idempotent vào `review/flags.jsonl` (không chỉnh sửa `outputs/`), cùng `list_cases()` và `list_flagged()`. Test client in-process (`mcp.Client`) xác nhận kiểm tra metadata UI, phát hiện ref chưa liên kết `tool_result_consumed`, chặn path traversal (`../secrets`) bằng `CASE_ID_PATTERN`, và tính idempotent của `flag_case`.
- **Demo & trao đổi thiết kế:** Trên giao diện host, tôi duyệt lần lượt 3 case `L3A_MOCK_007`, `L3A_MOCK_021` và `L3A_MOCK_005`, sau đó đánh dấu `L3A_MOCK_005` với mã `CHECK_RESPONSIBILITY` vì `items` rỗng chưa chỉ ra seller. Việc tách server duyệt khỏi Evidence Gateway giữ cho gateway nguồn bằng chứng bất biến, tránh trộn quyền ghi cờ vận hành với audit log bằng chứng. Con người nên duyệt trước khi hoàn tiền ở các case có `confidence` thấp, khoản hoàn lớn hoặc tồn tại `data_conflicts`. Qua kênh `postMessage` vào iframe sandbox, chỉ truyền kết quả duyệt và metadata cần thiết — tuyệt đối không đưa `MCP_API_KEY`, `.env`, prompt, chain-of-thought hay dữ liệu cá nhân thô của khách hàng.

![Màn hình duyệt case MCP Apps sau khi mở 3 case và đánh dấu L3A_MOCK_005](../../advanced/demo/case-review.png)

### 6.2 AG-UI (`advanced/investigate.py`, `advanced/host.py`, `advanced/host.html`)

- **Triển khai & kiểm thử:** Không sửa `solve_case`; backend bọc gateway và trace bằng `LiveGateway` (đủ `call()`/`try_call()`) và `LiveTrace`, rồi mã hóa SSE bằng `ag_ui.encoder.EventEncoder`. Bộ test kiểm tra đầy đủ thứ tự `RUN_STARTED` → `STATE_SNAPSHOT` / `STEP_*` / `TOOL_CALL_*` / `STATE_DELTA` → `TEXT_MESSAGE_*` → `RUN_FINISHED`, xác minh áp dụng tuần tự snapshot + delta thu được `status="done"` với đủ 5 loại event bắt buộc, câu hỏi nối tiếp trong cùng `threadId` trả lời trực tiếp từ output vừa có, và lỗi từ solver được chuyển thành `RUN_ERROR` không treo stream. Trace demo được tách riêng sang `traces/agui-trace.jsonl`.
- **Demo & trao đổi thiết kế:** Khi chạy `mock-server` ở điều kiện `--fault-rate 0.05`, case `L3A_MOCK_005` gặp lỗi 503 ở `get_payments`, thực hiện `1` lần retry (`get_payments (+1)`) và vẫn hoàn tất với kết luận `unavailable_order_paid` (`confidence = 0,97`). Khi hỏi tiếp `"Hoàn bao nhiêu?"` trong cùng thread, khung chat trả lời `245.66 BRL` lấy trực tiếp từ output đã lưu. Trong thiết kế stream, `TOOL_CALL_RESULT` chỉ gửi tóm tắt (`evidence_ref`, `domain`, `found`, `retries`) thay vì toàn bộ bản ghi để tránh lộ dữ liệu khách hàng và giảm kích thước gói tin; `STATE_SNAPSHOT` dùng để khởi tạo hoặc đồng bộ lại toàn bộ trạng thái khi client vừa kết nối/mất đồng bộ, còn `STATE_DELTA` dùng để cập nhật tăng dần timeline và output; khi người dùng đóng tab giữa chừng, nhánh `finally` trong generator SSE sẽ hủy `asyncio.Task` đang chạy để dừng các lượt gọi MCP tiếp theo.

![Giao diện AG-UI hiển thị timeline có retry get_payments (+1) ở fault=0.05 và phần hỏi đáp L3A_MOCK_005](../../advanced/demo/ag-ui.png)
