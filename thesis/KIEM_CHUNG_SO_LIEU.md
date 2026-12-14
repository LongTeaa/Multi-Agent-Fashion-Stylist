# Kiểm chứng số liệu Chương 6

Tài liệu này hướng dẫn tính lại các số liệu ở Chương 6 (Thực nghiệm và đánh giá) của báo cáo khóa luận từ mã nguồn và dữ liệu trong kho mã. Mọi dữ liệu đầu vào đã được commit trong `data/fixtures/` và `docs/archive/reports/`.

## 1. Chuẩn bị (một lần)

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -c constraints.txt -e ".[dev]"
cd ..
```

Không cần khóa API, tệp `.env` hay kết nối mạng cho mức 1 và mức 2.

## 2. Ba mức kiểm chứng

| Mức | Lệnh (chạy từ thư mục gốc) | Thời gian | Kiểm chứng điều gì |
| :--- | :--- | :--- | :--- |
| 1. Tính lại từ dữ liệu đã lưu | `backend\.venv\Scripts\python backend/scripts/verify_report_figures.py` | khoảng 2 giây | 146 số liệu: Bảng 6.1 đến 6.10, phần thảo luận và các số chỉ có trên slide |
| 2. Chạy lại thực nghiệm tất định | `backend\.venv\Scripts\python backend/scripts/verify_report_figures.py --rerun-offline` | khoảng 2 phút | Chạy lại toàn bộ thực nghiệm lược bỏ (Bảng 6.6) trên mã nguồn hiện tại rồi so với báo cáo |
| 3. Chạy lại trên dịch vụ thật | Xem mục 5 | vài giờ, có chi phí | Lặp lại thực nghiệm với Gemini, giám khảo GPT-6.1 Terra và fal.ai |

Mỗi dòng kết quả in giá trị đã công bố (báo cáo hoặc slide) cạnh giá trị vừa tính, kèm trạng thái `KHỚP` hoặc `LỆCH` và cách kiểm:

- **tính lại**: tính từ dữ liệu thô theo từng mẫu (từng ảnh, từng yêu cầu, từng phiếu chấm) bằng chính mã chấm điểm của hệ thống.
- **đối chiếu**: đọc từ bản tổng hợp của lần chạy, vì lần chạy trực tuyến chỉ lưu tổng hợp cho chỉ số đó (ví dụ khoảng tin cậy bootstrap của nDCG@3). Các đại lượng dẫn xuất như khoảng Wilson, tỷ lệ phần trăm và kiểm định thống kê vẫn được tính lại từ số đếm.
- **chạy lại**: thực nghiệm được chạy lại từ đầu (chỉ có ở mức 2).

Tham số `--json-out <tệp>` ghi toàn bộ kết quả ra JSON.

### Notebook trình chiếu

`thesis/chung_minh_so_lieu_slide.ipynb` chỉ trình bày các số có trên slide, cùng điểm của giám khảo LLM và của người chấm, theo thứ tự slide 11 đến 14. Kết quả đã được lưu sẵn trong notebook. Muốn chạy lại thì cài kernel một lần (`backend\.venv\Scripts\python -m pip install ipykernel`), chọn kernel `backend/.venv` rồi bấm Run All (khoảng 20 giây; ô slide 13 chạy lại thật 12 tình huống khó).

## 3. Nguồn dữ liệu và mã tính của từng bảng

| Bảng | Dữ liệu | Mã tính |
| :--- | :--- | :--- |
| 6.1 Dữ liệu thực nghiệm | `multi_agent_benchmark_v1.json`, `stylist_benchmark_wardrobes_v1.json`, `judge_calibration_v1.json`, `vision_attribute_gold_v1.json`, `vision_real_review_v3.json`, `vision_real_review_v2.json`, `tryon_spike_raw_v1_20261120.json` | Đếm trực tiếp |
| 6.2 Hiệu chuẩn giám khảo | `HUMAN_VS_JUDGE_CALIBRATION_2026-11-25.json` (điểm từng người chấm trên 20 mẫu), `JUDGE_CALIBRATION_GPT61_TERRA_2026-11-23.json` | Spearman `compute_spearman_rho` trong `tests/evaluation/benchmark/metrics.py` |
| 6.3, 6.4 Tổng thể 56 kịch bản | `LIVE_MULTI_AGENT_BENCHMARK_2026-11-23.json` | Khoảng Wilson; McNemar và kiểm định dấu chính xác từ danh sách ca không đạt |
| 6.5 Độ trễ | `LIVE_CHAT_LATENCY_2026-11-25.json` (từng yêu cầu) | Phân vị nội suy tuyến tính như `measure_live_chat_latency.py` |
| 6.6 Lược bỏ thành phần | `MULTI_AGENT_OFFLINE_BENCHMARK_2026-11-22_v3.json`, hoặc chạy lại bằng `evaluate_multi_agent_chatbot.py` | Bộ chạy benchmark `tests/evaluation/benchmark/` |
| 6.7, 6.8 Thuộc tính và mức trang trọng | `live_ingestion_attributes_*_2026112*.json` (đầu ra mô hình cho từng ảnh), `vision_attribute_gold_v1.json`, `vision_attribute_gold_v2.json` | `score_attributes` trong `evaluate_live_ingestion.py` |
| 6.9 Định vị nhiều món | `live_ingestion_localization_v3_*.json`, `live_ingestion_localization_v2_*.json` (khung dự đoán cho từng ảnh) | `score_localization` và `region_coverage` |
| 6.10 Thử đồ ảo | `tryon_spike_raw_v1_20261120.json`, `tryon_spike_ratings_v1_R1..R3.json` | `summarize_runs`, `summarize_ratings` trong `tests/evaluation/tryon_spike.py` |

Các tệp `.json` ở cột Dữ liệu nằm trong `data/fixtures/` hoặc `docs/archive/reports/`. Mỗi tệp kết quả trực tuyến ghi mã commit đã chạy (`metadata.git_commit`), mô hình và thời điểm chạy.

Các script đánh giá cũng có sẵn chế độ chấm lại riêng, cho kết quả trùng với script tổng hợp:

```powershell
cd backend
.venv\Scripts\python scripts/evaluate_live_ingestion.py --score ../data/fixtures/live_ingestion_attributes_v1_yolo_world_20261125.json ../data/fixtures/live_ingestion_attributes_v1_gemini_20261125.json ../data/fixtures/live_ingestion_attributes_v1_gemini_flash_lite_20261125.json
.venv\Scripts\python scripts/evaluate_live_ingestion.py --score ../data/fixtures/live_ingestion_localization_v3_yolo_world.json ../data/fixtures/live_ingestion_localization_v3_gemini_20261125.json --localization-manifest ../data/fixtures/vision_real_review_v3.json
.venv\Scripts\python scripts/spike_tryon_providers.py score --raw ../data/fixtures/tryon_spike_raw_v1_20261120.json --ratings ../data/fixtures/tryon_spike_ratings_v1_R1.json ../data/fixtures/tryon_spike_ratings_v1_R2.json ../data/fixtures/tryon_spike_ratings_v1_R3.json
```

### Số liệu trên slide bảo vệ

Script kiểm cả các con số trên `SLIDE_BAO_CAO_KLTN.pptx` (nhóm `Slide` ở cuối kết quả). Các số trùng với báo cáo được kiểm ở bảng tương ứng.

| Slide | Số liệu | Nơi chứng minh |
| :--- | :--- | :--- |
| 5, 9 | 5 tác tử, Vòng lặp 1 ≤ 2 lượt, Vòng lặp 2 ≤ 1 lượt | `backend/app/agents/stylist_graph.py` (`create_stylist_graph`, 5 nút và các cạnh điều kiện); `MAX_RELAXATION_ROUNDS = 2` trong `backend/app/agents/state.py`; Vòng lặp 2 chỉ quay lại khi `critique_round == 0` trong `backend/app/agents/coordinator.py` |
| 9 | 23 bảng | Các lớp `table=True` trong `backend/app/models/entities.py` |
| 10 | Hạn mức 30 tư vấn · 20 ảnh · 5 thử đồ | `.env.production.example` (`QUOTA_*_PER_USER`) |
| 11 | 56 kịch bản (38 · 18), 12 tình huống khó, ρ = 0,90 | Bảng 6.1, Bảng 6.2 |
| 12 | Ràng buộc, đáp ứng, giữ riêng, token, 2,08 s, 0,912 so với 0,742, giảm 55,5% token | Bảng 6.3, Bảng 6.5. Riêng "B1 < 0,1 s" lấy từ thời gian xử lý trong benchmark (không gọi LLM) |
| 13 | 4/12 → 12/12 | Bảng 6.6, cột tập thử thách (B1 so với M-Full) |
| 14 | 98,3% / 93,1%, 60,3% → 86,2%, 93,6% so với 55,3%, toàn bộ bảng thử đồ, 2,9 lần, 62,7%, 6/6 bộ nhiều lớp | Bảng 6.7 (cột Gemini 3.6 Flash), 6.8, 6.9, 6.10; 6/6 từ `tryon_extras_raw_v1_20261122.json` |
| 15 | 56/56, 92,9%, 55,5%, dưới 5 s, 98,3%, 93,6%, gần 3 lần, 62,7% | Bảng 6.3, 6.5 (phân vị 95 là 4,23 s), 6.7, 6.9, 6.10 |

## 4. Phạm vi tái lập

- **Tái lập chính xác:** Bảng 6.6 (ngoại tuyến, không gọi LLM) cho cùng kết quả khi chạy lại trên mã nguồn hiện tại. Bảng 6.2, 6.5, 6.7, 6.8, 6.9 và 6.10 được tính lại từ dữ liệu từng mẫu đã lưu.
- **Đối chiếu tổng hợp:** Ở Bảng 6.3 và 6.4, điểm giám khảo của từng bộ đồ không được lưu riêng, chỉ có bản tổng hợp và danh sách ca không đạt. Vì vậy nDCG@3, tỷ lệ bộ đầu tốt/kém, điểm hữu ích của lời giải thích và kết quả so sánh cặp được đối chiếu, còn tỷ lệ đạt, khoảng Wilson, McNemar, kiểm định dấu và mức giảm token được tính lại.
- **Không tái lập từng ký tự khi chạy lại trên dịch vụ thật:** đầu ra của Gemini, GPT-6.1 Terra và mô hình thử đồ thay đổi giữa các lần gọi, nên một lần chạy mới cho số liệu gần nhưng không trùng khớp tuyệt đối.

## 5. Chạy lại trên dịch vụ thật (mức 3)

Các lệnh dưới đây gọi dịch vụ trả phí. `GEMINI_API_KEY` và `BENCH_JUDGE_API_KEY` đặt trong `.env`; `FAL_KEY` đặt trong biến môi trường của phiên. Mỗi lệnh ghi một tệp kết quả mới, chấm bằng các lệnh ở mục 3.

```powershell
# Bảng 6.3, 6.4: 56 kịch bản, bốn hệ thống, có giám khảo
backend\.venv\Scripts\python backend/scripts/evaluate_multi_agent_chatbot.py --systems B0,B1,B2,M-Full --split all --live-llm --judge --llm-delay-seconds 1.5 --cache-dir data/eval_cache --report-json <ket_qua>.json --report-md <ket_qua>.md

# Bảng 6.5: độ trễ qua API tư vấn
backend\.venv\Scripts\python backend/scripts/measure_live_chat_latency.py --wardrobe-user female_realistic_30=<uuid> --wardrobe-user male_realistic_27=<uuid> --queries 30 --repeats 2 --out <ket_qua>.json

# Bảng 6.7 đến 6.9: số hóa tủ đồ
backend\.venv\Scripts\python backend/scripts/evaluate_live_ingestion.py --live --detector gemini --out <ket_qua>.json
backend\.venv\Scripts\python backend/scripts/evaluate_live_ingestion.py --live --detector yolo_world --out <ket_qua>.json

# Bảng 6.10: thử đồ ảo (chọn ca, gọi hai mô hình, dựng trang chấm mù)
backend\.venv\Scripts\python backend/scripts/spike_tryon_providers.py plan --user female=<uuid> --user male=<uuid>
$env:FAL_KEY = "<khoa>"
backend\.venv\Scripts\python backend/scripts/spike_tryon_providers.py run --live
backend\.venv\Scripts\python backend/scripts/spike_tryon_providers.py review --raw <ket_qua>.json
```
