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

**B1.** Bảng trước/sau theo từng hook:

| Thay đổi | errors: success / p95 / amp | outage: success / p95 / amp | ratelimit: success / p95 / amp |
|---|---|---|---|
| starter (`results/before/chaos.json`) | _(điền)_ | _(điền)_ | _(điền)_ |
| _(điền)_ | _(điền)_ | _(điền)_ | _(điền)_ |

**B2.** Status được retry và lý do: _(điền)_

**B3.** Đánh đổi `retry-after` với TTFT ở `ratelimit`: _(điền)_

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
