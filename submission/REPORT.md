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

**C1.** Cách chọn `tenant_rate_per_s`, `tenant_burst`: từ capacity đo được của `main-large`, không từ cảm tính.
Provider có 6 decode slot; một request 32 token tốn W ≈ 0,4445 s (trung bình `total_ms` của 137 request trong
`results/baseline.requests.jsonl`). Định luật Little cho trần: λmax = S / W = 6 / 0,4445 ≈ 13,5 req/s.

- `tenant_rate_per_s = 10`: dưới trần 13,5 để **một** tenant không chiếm hết provider (10/13,5 ≈ 74%, còn ~3,5
  req/s cho tenant khác), nhưng vẫn trên 5 req/s của `shop` và trên 8 req/s của kịch bản chaos để tenant bình
  thường không bao giờ bị chặn vì bucket. Đo được: `shop` 36/36 request qua bucket (`results/fairness.json`).
- `tenant_burst = 6`: ~0,6 s lưu lượng ở rate 10, đủ nuốt burst Poisson mà không giữ token lâu (burst lớn = một
  tenant ồn có thể đốt cả capacity trong một giây).
- `max_inflight = 10`: trần đồng thời ở gateway, ~1,5× số slot; trên mức này request chỉ xếp hàng chứ không nhanh
  hơn, nên để `should_shed` trả 503 sớm.

**C2.** 503 sớm so với xếp hàng, số `shop`/`noisy` trước và sau: hàng đợi **không tạo thêm capacity**, nó chỉ đổi
"từ chối nhanh" thành "chờ rồi vẫn trễ". Trước (`results/before/fairness.json`): `noisy` 30 req/s chiếm hết hàng
đợi chung, `shop` p50 TTFT **7.287 ms**, p95 **9.978 ms**, 4 request `504`, `shop.good_rate = 0,111`;
`noisy.good_rate = 0,049`. Sau (`results/fairness.json`): `noisy` bị bucket chặn 200 request (`429`) và 5 request
bị shed (`503`) ngay lập tức; `shop` 36/36 request 200, p50 **182,8 ms**, p95 **348,0 ms**, `good_rate = 1,0`;
`noisy.good_rate = 0,328` trên phần được nhận. Request bị từ chối không còn kéo TTFT của request được nhận, nên
goodput của tenant quan trọng tăng từ 0,111 lên 1,0. Đây là đánh đổi có chủ ý: 503 cho `noisy` rẻ hơn 504 sau 10 s
cho tất cả.

**C3.** Token bucket khi có nhiều replica và bản production: bucket nằm trong bộ nhớ mỗi process, nên 3 replica
nghĩa là mỗi tenant có **3 bucket riêng**: rate hiệu dụng 3 × 10 = 30 req/s, đúng bằng `noisy` spam, và tenant ồn
lại chiếm được provider — giá trị cấu hình bị nhân ba mà không ai thấy trong code. Bản production cần: (1) trạng
thái bucket dùng chung, cập nhật nguyên tử bằng Redis + Lua script (refill + take trong một lần eval, tránh
read-modify-write giữa replica), hoặc một limiter tập trung/GCRA; (2) giới hạn theo **token** chứ không theo request
(TPM in/out), vì một request 8k token nặng gấp trăm lần request 80 token; (3) bucket riêng cho quota của provider
theo key, vì mọi tenant dùng chung key đều chia sẻ 60k ITPM; (4) fail-open có kiểm soát khi Redis chết (ví dụ
cho qua nhưng bật cảnh báo), nếu không limiter thành single point of failure.

## Phần D: Capacity, đầu gối, Little's law

**D1.** Đầu gối trước và sau, goodput theo offered (`results/before/ramp.csv` và `results/ramp.csv`):

| offered (req/s) | 4 | 8 | 12 | 16 | 20 | 24 | 28 |
|---|---:|---:|---:|---:|---:|---:|---:|
| starter goodput | 3,5 | 6,33 | 11,83 | 6,67 | 4,0 | 4,83 | 3,0 |
| starter p95 TTFT (ms) | 155 | 235 | 509 | 1.481 | 2.316 | 4.078 | 6.440 |
| policy goodput | 3,5 | 6,33 | 11,0 | 14,83 | 14,5 | 14,67 | 15,0 |
| policy p95 TTFT (ms) | 159 | 244 | 352 | 408 | 447 | 467 | 480 |

Starter: `first_step_below_slo_rps = 16` (`results/before/ramp_meta.json`), goodput đạt đỉnh 11,83 rồi **sụp** còn
3,0 ở 28 req/s vì mọi request vẫn được nhận, hàng đợi phình, p95 TTFT 6,4 s. Policy: `first_step_below_slo_rps = 12`
(`results/ramp_meta.json`) nhưng `max_goodput_rps = 15,0` và goodput **phẳng** 14,5–15,0 từ 16 đến 28 req/s. Con số
12 đến sớm hơn không phải vì hệ thống yếu đi: khi đã chạm trần, phần dư bị trả 503 nên `good_rate` giảm theo thiết
kế, còn goodput (số request tốt mỗi giây) mới là thứ đo capacity. Ở 28 req/s, goodput = 15,0 = 100% `max_goodput_rps`
(ngưỡng rubric 80%), p95 TTFT 480 ms thay vì 6.440 ms.

**D2.** Kiểm Little's law: L = λ·W, với L = 6 slot decode và W là thời gian phục vụ một request. Đo từ baseline
(`results/baseline.requests.jsonl`): W ≈ **0,4445 s** (trung bình `total_ms`; TPOT p50 9,83 ms/token ⇒ 31 khoảng
× 9,83 ≈ 305 ms decode + ~130 ms TTFT). Vậy λmax lý thuyết = 6 / 0,4445 ≈ **13,5 req/s**. `max_goodput_rps` đo được
là **15,0** (`results/ramp_meta.json`), cao hơn ~11% so với lý thuyết: cửa sổ đo 6 s tính cả request hoàn tất sau
khi ngừng bơm tải, và một phần request có TTFT thấp hơn trung bình baseline (p50 320 ms ở bậc 28). Sai lệch 11%
nằm trong sai số đo; kết luận là hệ thống chạy sát trần 6 slot, không có capacity thừa — muốn tăng goodput phải
tăng slot hoặc giảm W.

**D3.** Số replica cho 60 req/s và giả định: cần 60 × 0,4445 ≈ **26,7 request đồng thời**, tức 27/6 = 4,5 → **5
provider replica** `main-large` (4 chạy + 1 dự phòng N+1); nếu chấp nhận không dự phòng thì 4 replica (24 slot ≈ 54
req/s, thiếu). Gateway: một process bị chặn ở `max_inflight = 10` nên goodput tối đa ~10/0,4445 ≈ 22,5 req/s;
60/22,5 ≈ 2,7 → **3 gateway** sau load balancer, và bucket phải chuyển sang Redis dùng chung (C3). Giả định: cùng
hỗn hợp request (32 token ra, ~72 token vào), provider scale tuyến tính theo slot, không có key/quota dùng chung
làm trần (60 req/s × 72 token ≈ 4.320 token/s = 259k ITPM, phải chia nhiều key hoặc nâng quota), và gateway chỉ
proxy nên CPU không phải nút thắt.

## Phần E: Cảnh báo, runbook, postmortem

**E1.** Ngưỡng và % budget mỗi rule: _(điền)_

**E2.** Runbook cảnh báo page nhanh: _(điền)_

**E3.** Postmortem sự cố `fast_burn` (≤ 1 trang): _(điền)_

## Ghi chú dùng AI

_(điền)_
