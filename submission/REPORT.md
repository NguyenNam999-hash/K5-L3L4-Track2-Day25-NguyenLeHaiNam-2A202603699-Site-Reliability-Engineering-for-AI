# Báo cáo Day 25: SRE cho dịch vụ LLM

Họ tên: Nguyễn Lê Hải Nam · MSSV: 2A202603699 · Máy đo (CPU, số lõi, OS, Python): _(điền)_

Mọi số liệu dẫn kèm đường dẫn tệp trong `results/`.

## Phần A: SLI, SLO và baseline

**A1.** SLI đã chọn và lý do tách TTFT/TPOT: hai SLI riêng, đo trên cùng một cửa sổ 30 ngày.

- **Availability** = tỉ lệ request được trả 200 trên tổng request (`success_rate` trong
  `results/baseline.json`). Lỗi 5xx của provider, breaker mở, shed, tenant bị chặn đều là request hỏng.
- **Latency** = tỉ lệ request 200 có TTFT ≤ 800 ms (`good_rate` trong `results/baseline.json`). Đây là SLI
  người dùng cảm nhận: toàn bộ thời gian xếp hàng ở gateway, retry, backoff và chờ slot decode đều tính vào TTFT.

Không gộp TTFT với TPOT thành một "latency" vì hai số đo hai cơ chế khác nhau và có hai cách sửa khác nhau.
TTFT quyết định "câu trả lời bắt đầu chảy sau bao lâu", bị chi phối bởi hàng đợi, retry và admission; TPOT quyết
định tổng thời gian đọc, gần như chỉ phụ thuộc model và tải decode. Ở baseline, TTFT p95 = 237,4 ms trong khi TPOT
p50 = 9,78 ms/token (~0,3 s cho 32 token): TTFT nhạy với tải đến, TPOT thì không. Nếu lấy một số trung bình, một
retry 0,4 s sẽ "giấu" vào latency mà không cho biết người dùng chờ ở khâu nào.

**A2.** p95 TTFT tự tính và so với `results/baseline.json`: đọc 137 dòng trong
`results/baseline.requests.jsonl`, lấy các dòng `status == 200`, sắp xếp `ttft_ms` rồi lấy phần tử thứ
`int(0.95 * n)` = 130 (nearest-rank, đúng hàm `pct()` của `vlab/gateway.py`). Kết quả: p50 = 128,9 ms,
**p95 = 237,4 ms**, p99 = 315,1 ms. Khớp chính xác `results/baseline.json` (`ttft_ms.p95 = 237.4`) vì cùng một
định nghĩa percentile: không nội suy tuyến tính như numpy, nên nếu tính bằng `numpy.percentile` sẽ lệch vài ms.

**A3.** Error budget 30 ngày (phút, số request lỗi ở 300 req/phút): SLO 99% trong 30 ngày ⇒ budget = 1% × 30 ×
24 × 60 = **432 phút**. Ở 300 request/phút: 300 × 43.200 phút = 12.960.000 request, 1% = **129.600 request lỗi**
(hoặc 300 × 432 = 129.600). Budget là "số dư" để đốt: sự cố `fast_burn` trong `results/alerts.json` đốt 3,5%
budget trong 1 giờ, tức ~15 phút budget.

## Phần B: Resilience dưới chaos

**B1.** Bảng trước/sau theo từng hook (mỗi dòng là một lần chạy `lab.py chaos`, cùng seed 25):

| Thay đổi | errors: success / p95 TTFT / amp | outage: success / p95 TTFT / amp | ratelimit: success / p95 TTFT / amp |
|---|---|---|---|
| starter (`results/before/chaos.json`) | 0,768 / 159,5 ms / 1,0 | 0,000 / — / 1,0 | 0,852 / 274,1 ms / 1,0 |
| + `is_retryable` + jitter, `max_attempts=3` (`results/b-retry/chaos.json`) | 1,000 / 284,2 ms / 1,29 | 0,000 / — / **3,0** | 0,877 / 614,2 ms / 1,259 |
| + `CircuitBreaker` 5 lỗi liên tiếp / 2 s (`results/b-breaker/chaos.json`) | 1,000 / 279,3 ms / 1,29 | 0,000 / — / 0,304 | 0,864 / 1.011,9 ms / 1,173 |
| + `fallback-small` (`results/chaos.json`) | **1,000** / 324,0 ms / **1,29** | **1,000** / 226,3 ms / **1,304** | 0,877 / 1.061,1 ms / 1,605 |

Đọc bảng: retry một mình đã cứu `errors` (0,768 → 1,000) nhưng ở `outage` nó **nhân tải lên 3 lần** (207
provider call cho 69 request, `amplification 3,0`) mà success vẫn 0 vì cả 3 lần đều đánh vào model đã chết.
Breaker cắt đúng chỗ đó: `outage` còn 21 call (`amp 0,304`) vì sau 5 lỗi liên tiếp nó mở và trả lỗi ngay, nhưng
không có model dự phòng nên success vẫn 0. Thêm `fallback-small` mới đổi được success: 69/69 request sang model
12 slot và vẫn xong trong 226,3 ms (`fallback_share 1,0`, `amp 1,304` ≤ 1,6). Ở `errors`, 20% lỗi rơi vào một
request 3 lần chỉ với xác suất 0,8% nên success 1,000 với `amp 1,29`.

**B2.** Status được retry và lý do: retry **429, 500, 502, 503, 504**, không retry **400, 401, 403, 404**.

- 429 là "hết quota tạm thời": provider nói khi nào có lại bằng `retry-after`, nên retry có ích.
- 500/502/503/504 là lỗi hạ tầng/provider tạm thời; lần gọi sau có thể rơi vào slot decode khác.
- 400 (request sai), 404 (sai model/đường dẫn) là lỗi xác định: gửi lại đúng byte đó thì mãi mãi vẫn 400, chỉ tốn
  thêm một call và đốt quota chung của key.
- 401/403 là lỗi xác thực: retry không sửa được credential, còn làm tăng số lần sai key — nhà cung cấp thật có thể
  khoá key hoặc bắn cảnh báo bảo mật. Lỗi này phải sửa cấu hình, không phải thử lại.
- Lưu ý production: `POST /chat` không idempotent về mặt tính tiền, nên retry cần idempotency key để không bị tính
  hai lần; trong lab, lần gọi lỗi không sinh token nên retry an toàn.

**B3.** Đánh đổi `retry-after` với TTFT ở `ratelimit`: `retry-after` luôn là 1 s và TTFT được đo từ lúc gateway
nhận request, nên chờ đúng 1 s là tự bắn TTFT ra ngoài SLO 800 ms. Tôi đo ba lựa chọn, cùng policy B, chỉ khác
cách xử lý 429 (`success` / p95 TTFT / good_rate):

| Cách xử lý 429 | success | p95 TTFT | good_rate | Nguồn |
|---|---:|---:|---:|---|
| Chờ đúng `retry-after` (trần 5 s) | 0,938 | 2.179,3 ms | 0,815 | `results/b3-honor-retry-after/chaos.json` |
| Chờ tối đa `RETRY_BUDGET_S = 0,45 s` (đã chọn) | 0,877 | 1.061,1 ms | 0,803 | `results/chaos.json` |
| Không retry 429 | 0,852 | **234,2 ms** | **0,852** | `results/b3-no-retry-429/chaos.json` |

Chờ đủ `retry-after` mua thêm 6,1 điểm success (0,877 → 0,938) nhưng đẩy p95 TTFT lên 2,2 s: cứu availability
bằng cách hy sinh hoàn toàn latency. Không retry 429 giữ TTFT 234 ms nhưng mất 2,5 điểm success. Tôi chọn mức
giữa: vẫn retry 429, nhưng trần chờ 0,45 s đủ để bucket 15k ITPM (250 token/s, ~72 token/request ⇒ cần ~0,3 s)
nạp lại một request, nên nhiều lần retry vẫn thành công mà mỗi lần chờ không một mình đốt hết budget 800 ms.
Cái giá là `ratelimit` vẫn không đạt SLO latency; đó là giới hạn quota, phải xử lý ở tầng tenant (phần C) chứ
retry không tạo thêm capacity.

## Phần C: Công bằng giữa tenant và load shedding

**C1.** Cách chọn `tenant_rate_per_s`, `tenant_burst`: _(điền)_

**C2.** 503 sớm so với xếp hàng, số `shop`/`noisy` trước và sau: _(điền)_

**C3.** Token bucket khi có nhiều replica và bản production: _(điền)_

## Phần D: Capacity, đầu gối, Little's law

**D1.** Đầu gối trước và sau, goodput theo offered: _(điền)_

**D2.** Kiểm Little's law: _(điền)_

**D3.** Số replica cho 60 req/s và giả định: _(điền)_

## Phần E: Cảnh báo, runbook, postmortem

**E1.** Ngưỡng và % budget mỗi rule: _(điền)_

**E2.** Runbook cảnh báo page nhanh: _(điền)_

**E3.** Postmortem sự cố `fast_burn` (≤ 1 trang): _(điền)_

## Ghi chú dùng AI

_(điền)_
