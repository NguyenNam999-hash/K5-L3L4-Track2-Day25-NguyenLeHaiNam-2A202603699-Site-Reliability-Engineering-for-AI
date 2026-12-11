# Báo cáo Day 25: SRE cho dịch vụ LLM

Họ tên: Nguyễn Lê Hải Nam · MSSV: 2A202603699 · Máy đo (CPU, số lõi, OS, Python): Apple M1 Pro, 8 lõi, macOS 27.0, Python 3.14.7

Mọi số liệu dẫn kèm đường dẫn tệp trong `results/`.

## Phần A: SLI, SLO và baseline

**A1.** SLI đã chọn và lý do tách TTFT/TPOT: hai SLI riêng, đo trên cùng một cửa sổ 30 ngày.

- **Availability** = tỉ lệ request được trả 200 trên tổng request (`success_rate` trong
  `results/baseline.json`). Lỗi 5xx của provider, breaker mở, shed, tenant bị chặn đều là request hỏng.
- **Latency** = tỉ lệ request 200 có TTFT ≤ 800 ms (`good_rate` trong `results/baseline.json`). Đây là SLI
  người dùng cảm nhận: toàn bộ thời gian xếp hàng ở gateway, retry, backoff và chờ slot decode đều tính vào TTFT.

Không gộp TTFT với TPOT thành một "latency" vì hai số đo hai cơ chế khác nhau và có hai cách sửa khác nhau.
TTFT quyết định "câu trả lời bắt đầu chảy sau bao lâu", bị chi phối bởi hàng đợi, retry và admission; TPOT quyết
định tổng thời gian đọc, gần như chỉ phụ thuộc model và tải decode. Ở baseline, TTFT p95 = 200,6 ms trong khi TPOT
p50 = 9,82 ms/token (~0,3 s cho 32 token): TTFT nhạy với tải đến, TPOT thì không. Nếu lấy một số trung bình, một
retry 0,4 s sẽ "giấu" vào latency mà không cho biết người dùng chờ ở khâu nào.

Baseline cuối (`results/baseline.json`): 135/137 request 200 (`success_rate = 0,9854`), p95 TTFT 200,6 ms. Hai
request còn lại bị **tenant token bucket** trả 429 vì lưu lượng thực tế của lượt đo là 137/15 s ≈ 9,1 req/s, sát
trần 10 req/s của bucket. Đây là lý do availability phải đo trên cửa sổ 30 ngày chứ không phải 15 giây: 2/137
request trong 15 s chưa nói được gì về SLO 99%; điều đo được chắc chắn là latency p95 200,6 ms ≤ 800 ms.

**A2.** p95 TTFT tự tính và so với `results/baseline.json`: đọc 137 dòng trong
`results/baseline.requests.jsonl`, lấy các dòng `status == 200` (135 dòng), sắp xếp `ttft_ms` rồi lấy phần tử thứ
`int(0.95 * n)` = 128 (nearest-rank, đúng hàm `pct()` của `vlab/gateway.py`). Kết quả: p50 = 129,1 ms,
**p95 = 200,6 ms**, p99 = 277,6 ms. Khớp chính xác `results/baseline.json` (`ttft_ms.p95 = 200.6`) vì cùng một
định nghĩa percentile: không nội suy tuyến tính như numpy, nên nếu tính bằng `numpy.percentile` sẽ lệch vài ms.

**A3.** Error budget 30 ngày (phút, số request lỗi ở 300 req/phút): SLO 99% trong 30 ngày ⇒ budget = 1% × 30 ×
24 × 60 = **432 phút**. Ở 300 request/phút: 300 × 43.200 phút = 12.960.000 request, 1% = **129.600 request lỗi**
(hoặc 300 × 432 = 129.600). Budget là "số dư" để đốt: sự cố `fast_burn` trong `results/alerts.json` đốt 4,66%
budget trong 1 giờ, tức ~20 phút budget (0,0466 × 432).

## Phần B: Resilience dưới chaos

**B1.** Bảng trước/sau theo từng hook (mỗi dòng là một lần chạy `lab.py chaos`, cùng seed 25):

| Thay đổi | errors: success / p95 TTFT / amp | outage: success / p95 TTFT / amp | ratelimit: success / p95 TTFT / amp |
|---|---|---|---|
| starter (`results/before/chaos.json`) | 0,768 / 159,5 ms / 1,0 | 0,000 / — / 1,0 | 0,852 / 274,1 ms / 1,0 |
| + `is_retryable` + jitter, `max_attempts=3` (`results/b-retry/chaos.json`) | 1,000 / 284,2 ms / 1,29 | 0,000 / — / **3,0** | 0,877 / 614,2 ms / 1,259 |
| + `CircuitBreaker` 5 lỗi liên tiếp / 2 s (`results/b-breaker/chaos.json`) | 1,000 / 279,3 ms / 1,29 | 0,000 / — / 0,304 | 0,864 / 1.011,9 ms / 1,173 |
| + `fallback-small` (`results/chaos.json`) | **1,000** / 266,5 ms / **1,29** | **1,000** / 240,0 ms / **1,304** | 0,877 / 1.015,5 ms / 1,432 |

Đọc bảng: retry một mình đã cứu `errors` (0,768 → 1,000) nhưng ở `outage` nó **nhân tải lên 3 lần** (207
provider call cho 69 request, `amplification 3,0`) mà success vẫn 0 vì cả 3 lần đều đánh vào model đã chết.
Breaker cắt đúng chỗ đó: `outage` còn 21 call (`amp 0,304`) vì sau 5 lỗi liên tiếp nó mở và trả lỗi ngay, nhưng
không có model dự phòng nên success vẫn 0. Thêm `fallback-small` mới đổi được success: 69/69 request sang model
12 slot và vẫn xong trong 240,0 ms (`fallback_share 1,0`, `amp 1,304` ≤ 1,6). Ở `errors`, 20% lỗi rơi vào một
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
nhận request, nên chờ đúng 1 s là tự bắn TTFT ra ngoài SLO 800 ms. Tôi đo ba lựa chọn, cùng policy cuối, chỉ khác
cách xử lý 429 (`success` / p95 TTFT / good_rate):

| Cách xử lý 429 | success | p95 TTFT | good_rate | Nguồn |
|---|---:|---:|---:|---|
| Chờ đúng `retry-after` (trần 5 s) | 0,926 | 2.161,6 ms | 0,815 | `results/b3-honor-retry-after/chaos.json` |
| Chờ tối đa `RETRY_BUDGET_S = 0,45 s` (đã chọn) | 0,877 | 1.015,5 ms | 0,803 | `results/chaos.json` |
| Không retry 429 | 0,852 | **218,9 ms** | **0,852** | `results/b3-no-retry-429/chaos.json` |

Chờ đủ `retry-after` mua thêm 4,9 điểm success (0,877 → 0,926) nhưng đẩy p95 TTFT lên 2,2 s: cứu availability
bằng cách hy sinh hoàn toàn latency. Không retry 429 giữ TTFT 219 ms nhưng mất 2,5 điểm success. Tôi chọn mức
giữa: vẫn retry 429, nhưng trần chờ 0,45 s đủ để bucket 15k ITPM (250 token/s, ~72 token/request ⇒ cần ~0,3 s)
nạp lại một request, nên nhiều lần retry vẫn thành công mà mỗi lần chờ không một mình đốt hết budget 800 ms.
Cái giá là `ratelimit` vẫn không đạt SLO latency; đó là giới hạn quota, phải xử lý ở tầng tenant (phần C) chứ
retry không tạo thêm capacity.

## Phần C: Công bằng giữa tenant và load shedding

**C1.** Cách chọn `tenant_rate_per_s`, `tenant_burst`: từ capacity đo được của `main-large`, không từ cảm tính.
Provider có 6 decode slot; một request 32 token tốn W ≈ 0,4417 s (trung bình `total_ms` của 135 request 200 trong
`results/baseline.requests.jsonl`). Định luật Little cho trần: λmax = S / W = 6 / 0,4417 ≈ 13,6 req/s.

- `tenant_rate_per_s = 10`: dưới trần 13,6 để **một** tenant không chiếm hết provider (10/13,6 ≈ 74%, còn ~3,6
  req/s cho tenant khác), nhưng vẫn trên 8–9 req/s của kịch bản chaos và baseline để tenant bình thường không bị
  chặn vì bucket. Đo được: `shop` 36/36 request qua bucket (`results/fairness.json`). Mức 10 cũng là điểm cân bằng:
  `noisy` (10) + `shop` (5) = 15 req/s ≈ đúng trần đo được, nên gần như toàn bộ phần dư bị chặn ở bucket thay vì
  kéo dài hàng đợi của `shop`.
- `tenant_burst = 9`: ~0,9 s lưu lượng ở rate 10, đủ nuốt burst Poisson (baseline 9,1 req/s vẫn có 2 request 429
  trong 137, cho thấy burst nhỏ hơn nữa là quá chặt). Phải giữ burst **dưới** `max_inflight = 10`: nếu burst ≥ 10,
  một tenant ồn có thể lấp đầy 10 slot đồng thời ngay giây đầu và đẩy request của tenant khác vào `should_shed`.
- `max_inflight = 10`: trần đồng thời ở gateway, ~1,5× số slot; trên mức này request chỉ xếp hàng chứ không nhanh
  hơn, nên để `should_shed` trả 503 sớm.

**C2.** 503 sớm so với xếp hàng, số `shop`/`noisy` trước và sau: hàng đợi **không tạo thêm capacity**, nó chỉ đổi
"từ chối nhanh" thành "chờ rồi vẫn trễ". Trước (`results/before/fairness.json`): `noisy` 30 req/s chiếm hết hàng
đợi chung, `shop` p50 TTFT **7.287 ms**, p95 **9.978 ms**, 4 request `504`, `shop.good_rate = 0,111`;
`noisy.good_rate = 0,049`. Sau (`results/fairness.json`): `noisy` 305 request → 101 được trả 200, **197 bị bucket
chặn (`429`)** và **7 bị shed (`503`)** ngay lập tức; `shop` 36/36 request 200, p50 **188,6 ms**, p95 **315,9 ms**,
`good_rate = 1,0`; `noisy.good_rate = 0,331` trên phần được nhận. Request bị từ chối không còn kéo TTFT của request
được nhận, nên goodput của tenant quan trọng tăng từ 0,111 lên 1,0. Đây là đánh đổi có chủ ý: 503 cho `noisy` rẻ
hơn 504 sau 10 s cho tất cả.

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
| policy goodput | 3,5 | 6,33 | 11,33 | 14,67 | 14,5 | 14,5 | 14,67 |
| policy p95 TTFT (ms) | 159 | 232 | 420 | 406 | 443 | 490 | 501 |

Starter: `first_step_below_slo_rps = 16` (`results/before/ramp_meta.json`), goodput đạt đỉnh 11,83 rồi **sụp** còn
3,0 ở 28 req/s vì mọi request vẫn được nhận, hàng đợi phình, p95 TTFT 6,4 s. Policy: `first_step_below_slo_rps = 12`
(`results/ramp_meta.json`) nhưng `max_goodput_rps = 14,67` và goodput **phẳng** 14,5–14,67 từ 16 đến 28 req/s. Con số
12 đến sớm hơn không phải vì hệ thống yếu đi: khi đã chạm trần, phần dư bị trả 503 nên `good_rate` giảm theo thiết
kế, còn goodput (số request tốt mỗi giây) mới là thứ đo capacity. Ở 28 req/s, goodput = 14,67 = 100%
`max_goodput_rps` (ngưỡng rubric 80%), p95 TTFT 501 ms thay vì 6.440 ms.

**D2.** Kiểm Little's law: L = λ·W, với L = 6 slot decode và W là thời gian phục vụ một request. Đo từ baseline
(`results/baseline.requests.jsonl`): W ≈ **0,4417 s** (trung bình `total_ms`; TPOT p50 9,82 ms/token ⇒ 31 khoảng
× 9,82 ≈ 305 ms decode + ~130 ms TTFT). Vậy λmax lý thuyết = 6 / 0,4417 ≈ **13,6 req/s**. `max_goodput_rps` đo được
là **14,67** (`results/ramp_meta.json`), cao hơn ~8% so với lý thuyết: cửa sổ đo 6 s tính cả request hoàn tất sau
khi ngừng bơm tải, và một phần request có TTFT thấp hơn trung bình baseline (p50 320 ms ở bậc 28). Sai lệch 8%
nằm trong sai số đo; kết luận là hệ thống chạy sát trần 6 slot, không có capacity thừa — muốn tăng goodput phải
tăng slot hoặc giảm W.

**D3.** Số replica cho 60 req/s và giả định: cần 60 × 0,4417 ≈ **26,5 request đồng thời**, tức 27/6 = 4,5 → **5
provider replica** `main-large` (4 chạy + 1 dự phòng N+1); nếu chấp nhận không dự phòng thì 4 replica (24 slot ≈ 54
req/s, thiếu). Gateway: một process bị chặn ở `max_inflight = 10` nên goodput tối đa ~10/0,4417 ≈ 22,6 req/s;
60/22,6 ≈ 2,7 → **3 gateway** sau load balancer, và bucket phải chuyển sang Redis dùng chung (C3). Giả định: cùng
hỗn hợp request (32 token ra, ~72 token vào), provider scale tuyến tính theo slot, không có key/quota dùng chung
làm trần (60 req/s × 72 token ≈ 4.320 token/s = 259k ITPM, phải chia nhiều key hoặc nâng quota), và gateway chỉ
proxy nên CPU không phải nút thắt.

## Phần E: Cảnh báo, runbook, postmortem

**E1.** Ngưỡng và % budget mỗi rule (`submission/alerts.json`, kiểm bằng `results/alerts.json`):

| Rule | severity | cửa sổ dài / ngắn | burn_rate | % budget trong cửa sổ dài | Bắt được |
|---|---|---|---:|---:|---|
| `page-fast` | page | 60 / 5 phút | 14,4 | 14,4 × 60 / 43.200 = **2,0%** trong 1 giờ | `fast_burn` sau **34 phút** |
| `page-slow` | page | 360 / 30 phút | 6,0 | 6,0 × 360 / 43.200 = **5,0%** trong 6 giờ | `slow_burn` sau **273 phút** |
| `ticket-chronic` | ticket | 2.880 / 360 phút | 1,0 | 1,0 × 2.880 / 43.200 = **6,7%** trong 2 ngày | `chronic` sau **1.326 phút** |

(30 ngày = 43.200 phút; burn 1,0 nghĩa là đốt budget đúng tốc độ "đều" để vừa hết trong 30 ngày.)

Hai cửa sổ mỗi rule: cửa sổ dài (60/360/2.880 phút) chống nhiễu, cửa sổ ngắn (1/12 cửa sổ dài: 5/30/360 phút)
để cảnh báo tắt nhanh sau khi sự cố hết. Ví dụ `blip` (30% lỗi trong 3 phút) có burn 5 phút = 30 × 3/5 = 18 > 14,4
nên cửa sổ ngắn **một mình** sẽ page; cửa sổ dài 60 phút pha loãng còn 30 × 3/60 = 1,5 < 14,4 nên không page —
đúng yêu cầu "không đánh thức ai vì blip" (`blip_paged: false`). Ngược lại `fast_burn` cần 34 phút mới vượt 14,4 ở
cửa sổ 60 phút vì burn trung bình = 25 × phần trăm thời gian sự cố trong cửa sổ (25 × 34/60 ≈ 14,2); muốn nhanh
hơn phải hạ cửa sổ dài, nhưng hạ xuống 30 phút thì blip (18 × 0,5 = 9) vẫn an toàn còn spike 5%/1 phút vẫn bị pha
loãng. Tôi giữ 60 phút theo khuyến nghị SRE Workbook và chấp nhận page chậm 34 phút cho sự cố đốt 4,66% budget.
`ticket-chronic` dùng cửa sổ 2 ngày thay vì 3 ngày của công thức 10%/3 ngày để ticket đến sau ~22 giờ thay vì ~1,5
ngày; `chronic` đốt 19,13% budget trong 3 ngày nên không thể là page, nhưng cũng không thể bỏ qua.
Kết quả: `noise_pages = 0`, `chronic_paged = false` (`results/alerts.json`).

**E2.** Runbook cảnh báo `page-fast` (burn 14,4× / 1 giờ, SLO availability 99%):

1. **Triệu chứng**: page "error budget burn 14,4× trên 60 phút". Xác nhận trên dashboard: error ratio > 14,4%,
   request lỗi tăng đột biến; nếu chỉ là 1 spike ngắn thì cửa sổ ngắn 5 phút sẽ tự tắt, không cần hành động.
2. **Khoanh vùng trong 2 phút** — dùng log JSON `results/*.requests.jsonl` (hoặc log production tương đương):
   - `status` + `reason`: `provider_503`/`provider_429`/`breaker_open`/`shed`/`tenant_rate_limit` cho biết lỗi
     đến từ provider, từ breaker, từ chính gateway hay từ bucket tenant.
   - `tenant`: lỗi tập trung ở `noisy` (một tenant phá) hay rải đều (provider sự cố)?
   - `model` + `fallback`: đang chạy `main-large` hay đã chuyển `fallback-small`; `fallback_share` tăng nghĩa là
     primary đang chết.
   - `attempts`: > 1 nhiều nghĩa là retry đang khuếch đại tải; `amplification = provider_calls / requests` lấy từ
     `results/chaos.json` khi tái hiện.
   - `ttft_ms`/`tpot_ms` và status code theo phút; span có `gen_ai.usage.input_tokens` để xem có tenant nào đốt ITPM.
3. **Giảm thiểu, theo thứ tự (dừng khi burn < 1×)**:
   1. Nếu `reason = provider_429`: xác nhận `retry-after`, kiểm ITPM của key; siết bucket tenant ồn
      (`tenant_rate_per_s`) hoặc tạm chặn tenant đó; **không** tăng retry.
   2. Nếu `reason = provider_503` và breaker của `main-large` mở: giữ fallback `fallback-small` bật, kiểm tra
      `fallback_share`; nếu fallback cũng lỗi, hạ `max_inflight` để shed sớm thay vì xếp hàng.
   3. Nếu lỗi rải đều mọi tenant: bật chế độ degrade (chỉ fallback model, giảm `max_tokens`), báo provider.
   4. Nếu do chính gateway (shed hàng loạt): kiểm CPU/thread, số replica, rồi tăng capacity.
4. **Escalate**: gọi provider/on-call hạ tầng nếu 15 phút chưa hạ được burn; page SRE lead nếu budget còn < 25%
   hoặc lỗi lan sang tenant `bank`. Mở incident channel và ghi timeline ngay từ phút đầu.
5. **Đóng incident**: burn 5 phút và 60 phút đều < 1×, error ratio về baseline ~0,1%, `fallback_share` về 0,
   không còn 503/429 mới; sau đó viết postmortem trong 48 giờ.

**E3.** Postmortem sự cố `fast_burn` (không đổ lỗi):

- **Tóm tắt**: từ phút 7.800 của cửa sổ 30 ngày (ngày 6), provider `main-large` trả 503 cho ~25% request
  trong 60 phút. `page-fast` bắn sau 34 phút. Không có dữ liệu khách hàng bị mất.
- **Tác động**: 25% lỗi × 1 giờ, đốt **4,66% error budget** (~20 phút của 432 phút) — `results/alerts.json`,
  `incidents.fast_burn.budget_consumed = 0.0466`. Request của `shop`/`bank` bị trễ hoặc lỗi trong cửa sổ đó.
- **Timeline** (phút tính từ đầu sự cố): 0 — tỉ lệ 503 tăng từ 0,1% lên 25%. 5 — dashboard error ratio đỏ, chưa
  page vì cửa sổ dài mới 8%. 34 — `page-fast` bắn (burn 14,4×). 37 — on-call xác nhận `reason=provider_503`,
  breaker `main-large` mở, fallback `fallback-small` nhận 100% lưu lượng. 45 — siết `tenant_rate_per_s` của
  `noisy` và hạ `max_inflight`; p95 TTFT về dưới 800 ms. 60 — provider hết lỗi, breaker đóng dần, fallback_share
  về 0. 75 — burn < 1×, đóng incident.
- **Nguyên nhân gốc (giả định)**: provider mất một phần slot decode của `main-large` (sự cố hạ tầng phía provider),
  không phải do gateway; gateway thiếu page sớm hơn vì cửa sổ dài 60 phút.
- **Điều làm tốt**: retry có jitter + breaker + fallback giữ success 1,0 ở `outage`/`errors`
  (`results/chaos.json`), nên sự cố chỉ đốt 4,66% budget thay vì mất toàn bộ lưu lượng; alert không page vì blip.
- **Điều cần cải thiện**: (1) page chậm 34 phút — thêm rule burn 14,4×/30 phút cho sự cố nghiêm trọng để page
  quanh phút 17; (2) runbook chưa có nút "tắt tenant ồn" tự động; (3) chưa có dashboard fallback_share theo phút.
- **Action item**: [SRE on-call] thêm rule `page-fast-30m` và test bằng `lab.py burn` — hạn 1 tuần. [Platform]
  tự động siết bucket tenant khi burn > 6× — hạn 2 tuần. [Provider liaison] thêm SLO phụ thuộc provider và báo
  trước bảo trì — hạn 1 tháng.

## Ghi chú dùng AI

Có dùng AI (opencode, model DeepSeek V4.1 Flash) để: gợi ý cấu trúc `policy.py`, soát chính tả/ngữ pháp báo cáo,
và chạy các lệnh đo (`lab.py`) giúp tôi. Mọi con số trong báo cáo đều lấy trực tiếp từ tệp trong `results/` do
`lab.py` sinh; tôi đã tự kiểm lại p95 TTFT bằng đoạn Python đọc `baseline.requests.jsonl` (A2), đối chiếu từng
dòng bảng B1/C2/D1 với JSON/CSV tương ứng, và tự chạy lại `make all` + `python3 -m labkit` trước khi nộp. Không
đưa key, token hay dữ liệu khách hàng vào prompt.
