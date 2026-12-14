"""Recompute the figures of the thesis evaluation chapter (Chapter 6) and the defense slides.

Every check prints the value as published (report or slide) next to the value this script
computes, so an examiner can compare them line by line. Nothing here calls a network
service or needs an API key; all inputs are committed under `data/fixtures/` and
`docs/archive/reports/`.

Two kinds of check are reported:

* "tính lại": recomputed from per-item or per-request raw data with the project's own
  scoring code (attribute and localization scoring, try-on summaries, Spearman, Wilson,
  exact McNemar and sign tests).
* "đối chiếu": read from the stored run summary, because the live run kept only the
  summary for that metric (for example the bootstrap interval of nDCG@3). Derived
  figures such as Wilson intervals and percentages are still recomputed from its counts.

`--rerun-offline` additionally re-runs the deterministic offline benchmark (about 80 s,
no LLM) and checks Table 6.6 against the fresh run instead of the archived one.

Usage (from the repository root):
    python backend/scripts/verify_report_figures.py
    python backend/scripts/verify_report_figures.py --rerun-offline
    python backend/scripts/verify_report_figures.py --json-out verification.json
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
import json
import logging
import math
from pathlib import Path
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.vision_evaluation import region_coverage  # noqa: E402
from scripts.evaluate_live_ingestion import (  # noqa: E402
    LocalizationDataset,
    _load_gold,
    score_attributes,
    score_localization,
)
from tests.evaluation.benchmark.metrics import compute_spearman_rho  # noqa: E402
from tests.evaluation.tryon_spike import blind_labels, percentile, summarize_ratings, summarize_runs  # noqa: E402

FIXTURES = REPOSITORY_ROOT / "data" / "fixtures"
REPORTS = REPOSITORY_ROOT / "docs" / "archive" / "reports"

LIVE_BENCHMARK = REPORTS / "LIVE_MULTI_AGENT_BENCHMARK_2026-11-23.json"
OFFLINE_BENCHMARK = REPORTS / "MULTI_AGENT_OFFLINE_BENCHMARK_2026-11-22_v3.json"
JUDGE_CALIBRATION = REPORTS / "JUDGE_CALIBRATION_GPT61_TERRA_2026-11-23.json"
HUMAN_VS_JUDGE = REPORTS / "HUMAN_VS_JUDGE_CALIBRATION_2026-11-25.json"
CHAT_LATENCY = REPORTS / "LIVE_CHAT_LATENCY_2026-11-25.json"
WEATHER_CONTEXT = REPORTS / "WEATHER_CONTEXT_LIVE_2026-11-03.json"

BENCHMARK_DATASET = FIXTURES / "multi_agent_benchmark_v1.json"
BENCHMARK_WARDROBES = FIXTURES / "stylist_benchmark_wardrobes_v1.json"
CALIBRATION_DATASET = FIXTURES / "judge_calibration_v1.json"
CONTEXT_DATASET = FIXTURES / "context_evaluation_v1.json"
RETRIEVAL_REPORT = FIXTURES / "retrieval_evaluation_v1_report.json"
GOLD_V1 = FIXTURES / "vision_attribute_gold_v1.json"
GOLD_V2 = FIXTURES / "vision_attribute_gold_v2.json"
MULTI_ITEM_SET = FIXTURES / "vision_real_review_v3.json"
REAL_PHOTO_SET = FIXTURES / "vision_real_review_v2.json"
TRYON_RAW = FIXTURES / "tryon_spike_raw_v1_20261120.json"
TRYON_RATINGS = tuple(FIXTURES / f"tryon_spike_ratings_v1_R{index}.json" for index in (1, 2, 3))
TRYON_EXTRAS = FIXTURES / "tryon_extras_raw_v1_20261122.json"

ATTRIBUTE_RUNS = {
    "yolo_flash": FIXTURES / "live_ingestion_attributes_v1_yolo_world_20261125.json",
    "gemini_flash": FIXTURES / "live_ingestion_attributes_v1_gemini_20261125.json",
    "gemini_lite": FIXTURES / "live_ingestion_attributes_v1_gemini_flash_lite_20261125.json",
    "yolo_lite": FIXTURES / "live_ingestion_attributes_v1_yolo_world_flash_lite_20261125.json",
    "gemini_flash_five_level": FIXTURES / "live_ingestion_attributes_v2_gemini_20261126.json",
}
LOCALIZATION_RUNS = {
    "B": (
        MULTI_ITEM_SET,
        FIXTURES / "live_ingestion_localization_v3_yolo_world.json",
        FIXTURES / "live_ingestion_localization_v3_gemini_20261125.json",
    ),
    "C": (
        REAL_PHOTO_SET,
        FIXTURES / "live_ingestion_localization_v2_yolo_world.json",
        FIXTURES / "live_ingestion_localization_v2_gemini_20261125.json",
    ),
}
FLAT_LAY_PREFIX = "images_bayra"
OFFLINE_SYSTEMS = ("B0", "B1", "M-Full", "M-NoLoop1", "M-NoLoop2", "M-NoLoops", "M-NoPersonalization")

RECOMPUTED = "tính lại"
READ_BACK = "đối chiếu"


@dataclass(frozen=True)
class Check:
    table: str
    label: str
    report: str
    computed: str
    method: str
    ok: bool


@dataclass(frozen=True)
class Note:
    table: str
    text: str


class Collector:
    def __init__(self) -> None:
        self.checks: list[Check] = []
        self.notes: list[Note] = []

    def equal(self, table: str, label: str, report: str, computed: str, method: str = RECOMPUTED) -> None:
        self.checks.append(Check(table, label, report, computed, method, report == computed))

    def claim(self, table: str, label: str, report: str, computed: str, holds: bool, method: str = RECOMPUTED) -> None:
        self.checks.append(Check(table, label, report, computed, method, holds))

    def note(self, table: str, text: str) -> None:
        self.notes.append(Note(table, text))


# --- Formatting in the report's style (decimal comma) ----------------------------


def vn(value: float, digits: int) -> str:
    """Python's own float formatting, which produced the archived reports."""
    return f"{value:.{digits}f}".replace(".", ",")


def pct(value: float, digits: int = 1) -> str:
    return f"{vn(value * 100, digits)}%"


def ratio(hits: int, total: int) -> str:
    share = "100%" if hits == total else pct(hits / total)
    return f"{hits}/{total} ({share})"


def wilson_interval(hits: int, total: int) -> tuple[float, float]:
    """95% Wilson score interval, unrounded (same formula as `metrics.wilson_ci_95`)."""
    z = 1.959963984540054
    share = hits / total
    denominator = 1 + z * z / total
    centre = (share + z * z / (2 * total)) / denominator
    half = z * math.sqrt((share * (1 - share) + z * z / (4 * total)) / total) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


def wilson(hits: int, total: int, digits: int = 1, unit: str = "") -> str:
    low, high = wilson_interval(hits, total)
    return f"[{vn(low * 100, digits)}{unit}; {vn(high * 100, digits)}{unit}]"


def seconds(ms: float) -> str:
    return f"{vn(ms / 1000, 2)} s"


def parse_ratio(text: str) -> tuple[int, int]:
    hits, total = text.split("/")
    return int(hits), int(total)


# --- Statistics ----------------------------------------------------------------


def exact_binomial_two_sided(successes: int, trials: int) -> float:
    """Exact two-sided binomial test against p = 0.5 (McNemar and sign test)."""
    if trials == 0:
        return 1.0
    tail = min(successes, trials - successes)
    return min(1.0, 2 * sum(math.comb(trials, k) for k in range(tail + 1)) / 2**trials)


def interpolated_percentile(values: Sequence[float], q: float) -> float:
    """Linear interpolation, as in `measure_live_chat_latency.py`."""
    ordered = sorted(values)
    k = (len(ordered) - 1) * q
    low, high = math.floor(k), math.ceil(k)
    return ordered[low] + (ordered[high] - ordered[low]) * (k - low)


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


# --- Table 6.1: datasets -------------------------------------------------------


def check_datasets(c: Collector) -> None:
    table = "Bảng 6.1"
    bench = load(BENCHMARK_DATASET)
    cases = bench["representative_cases"]
    dev = sum(case["split"] == "dev" for case in cases)
    c.equal(table, "Kịch bản đại diện (phát triển / giữ riêng)", "56 (38 / 18)", f"{len(cases)} ({dev} / {len(cases) - dev})")
    c.equal(table, "Kịch bản thử thách", "12", str(len(bench["stress_cases"])))
    wardrobes = load(BENCHMARK_WARDROBES)["wardrobes"]
    c.equal(table, "Tủ đồ nữ / nam", "30 / 27",
            f"{len(wardrobes['female_realistic_30'])} / {len(wardrobes['male_realistic_27'])}")
    calibration = load(CALIBRATION_DATASET)
    c.equal(table, "Hiệu chuẩn: mẫu chấm điểm / cặp so sánh", "20 / 12",
            f"{len(calibration['pointwise_samples'])} / {len(calibration['pairwise_samples'])}")
    latency = load(CHAT_LATENCY)
    main_runs = latency["main_run"]["runs"]
    served = {name: sum(r["status_code"] == 200 for r in run["requests"]) for name, run in main_runs.items()}
    confirmation = sum(len(run["requests"]) for run in latency["confirmation_run"]["runs"].values())
    c.equal(table, "Độ trễ: yêu cầu mỗi cấu hình / ca xác nhận", "54 / 12",
            f"{'/'.join(str(v) for v in sorted(set(served.values())))} / {confirmation}")
    weather = load(WEATHER_CONTEXT)["cases"]
    live_weather = [case for case in weather if case["context"].get("weather_source") == "api"]
    c.equal(table, "Thời tiết: yêu cầu lấy dự báo thật", "3", str(len(live_weather)))
    cities = sorted({case["context"]["location_text"] for case in live_weather})
    c.note(table, f"Ba yêu cầu thời tiết thật thuộc {len(cities)} thành phố ({', '.join(cities)}): "
                  "Hà Nội nắng, Hà Nội mưa và Đà Lạt. Báo cáo ghi \"3 địa điểm\"; chính xác hơn là "
                  "\"3 yêu cầu địa điểm - thời điểm\".")
    c.equal(table, "Câu ngữ cảnh", "30", str(len(load(CONTEXT_DATASET)["cases"])))
    c.equal(table, "Tập A: ảnh đơn món", "58", str(len(load(GOLD_V1)["items"])))
    for name, (manifest, *_runs) in LOCALIZATION_RUNS.items():
        data = LocalizationDataset.model_validate_json(manifest.read_text(encoding="utf-8"))
        expected = {"B": "14 ảnh / 47 khung", "C": "7 ảnh / 10 khung"}[name]
        c.equal(table, f"Tập {name}", expected,
                f"{len(data.cases)} ảnh / {sum(len(case.regions) for case in data.cases)} khung")
    runs = load(TRYON_RAW)["runs"]
    branches = tryon_branches(runs)
    dresses = sum(branch == "dress" for branch in branches.values())
    c.equal(table, "Thử đồ: bộ đối chứng (áo quần / đầm)", "10 (7 / 3)",
            f"{len(branches)} ({len(branches) - dresses} / {dresses})")
    renders = load(TRYON_EXTRAS)["renders"]
    c.equal(table, "Thử đồ mở rộng: kịch bản / lượt chạy", "6 / 12",
            f"{len({r['case_id'] for r in renders})} / {len(renders)}")


# --- Table 6.2: judge calibration ----------------------------------------------


def check_calibration(c: Collector) -> None:
    table = "Bảng 6.2"
    data = load(HUMAN_VS_JUDGE)
    samples = data["per_sample"]
    rater_count = len(samples[0]["human_scores"])
    by_rater = [[sample["human_scores"][index] for sample in samples] for index in range(rater_count)]
    pairs = [(a, b) for i, a in enumerate(by_rater) for b in by_rater[i + 1:]]
    rhos = [compute_spearman_rho(a, b) for a, b in pairs]
    maes = [round(statistics.fmean(abs(x - y) for x, y in zip(a, b)), 4) for a, b in pairs]
    c.equal(table, "Đồng thuận giữa ba người chấm (ρ / MAE)", "ρ = 0,9463 (MAE 0,63)",
            f"ρ = {vn(statistics.fmean(r for r in rhos if r is not None), 4)} (MAE {vn(statistics.fmean(maes), 2)})")
    human = [sample["human_mean"] for sample in samples]
    judge = [sample["judge_score"] for sample in samples]
    rho = compute_spearman_rho(human, judge)
    mae = statistics.fmean(abs(h - j) for h, j in zip(human, judge))
    c.equal(table, "Người chấm và giám khảo (ρ / MAE)", "ρ = 0,8953 / 0,44",
            f"ρ = {vn(rho or 0.0, 4)} / {vn(mae, 2)}")
    judge_run = load(JUDGE_CALIBRATION)
    passed = sum(detail["passed"] for detail in judge_run["details"])
    c.equal(table, "Phân loại đúng mức chất lượng", "17/20 (85,0%)",
            f"{passed}/{len(judge_run['details'])} ({pct(passed / len(judge_run['details']))})")
    c.equal(table, "So sánh cặp / nhất quán vị trí", "12/12 (100%) / 100%",
            f"{judge_run['pairwise_hits']} ({pct(judge_run['pairwise_accuracy'], 0)}) / "
            f"{pct(judge_run['position_consistency_rate'], 0)}", READ_BACK)


# --- Tables 6.3 and 6.4: live benchmark ----------------------------------------


def failed_cases(benchmark: dict[str, Any], system_id: str, *, layer_a_only: bool) -> set[str]:
    failed: set[str] = set()
    for row in benchmark["failure_breakdown"]:
        if row["suite"] != "rep" or row["system_id"] != system_id:
            continue
        if row["layer_a_violations"] or (not layer_a_only and row["functional_failures"]):
            failed.add(row["case_id"])
    return failed


def check_live_benchmark(c: Collector) -> None:
    table = "Bảng 6.3"
    bench = load(LIVE_BENCHMARK)
    summary = bench["representative_summary"]
    systems = ("B0", "B1", "M-Full", "B2")

    expected_layer_a = ("49/56 (87,5%)", "56/56 (100%)", "56/56 (100%)", "54/56 (96,4%)")
    expected_functional = (
        "34/56 (60,7%) [47,6; 72,4]", "43/56 (76,8%) [64,2; 85,9]",
        "52/56 (92,9%) [83,0; 97,2]", "49/56 (87,5%) [76,4; 93,8]",
    )
    expected_split = ("55,3% / 72,2%", "79,0% / 72,2%", "92,1% / 94,4%", "84,2% / 94,4%")
    expected_ndcg = ("0,344 [0,288; 0,406]", "0,738 [0,679; 0,795]", "0,742 [0,681; 0,798]", "0,912 [0,881; 0,938]")
    expected_top1 = ("10,7% / 16,7%", "65,0% / 0,0%", "63,5% / 0,0%", "86,3% / 0,0%")
    expected_cost = ("0 (0,00)", "0 (0,00)", "51.931 (1,93)", "116.719 (1,00)")

    for index, system in enumerate(systems):
        row = summary[system]
        layer_a = parse_ratio(row["layer_a"]["case_pass_ratio"])
        failed_a = failed_cases(bench, system, layer_a_only=True)
        c.equal(table, f"{system}: ràng buộc bắt buộc", expected_layer_a[index], ratio(*layer_a))
        c.claim(table, f"{system}: ràng buộc khớp danh sách ca lỗi", f"{layer_a[1] - layer_a[0]} ca vi phạm",
                f"{len(failed_a)} ca vi phạm", len(failed_a) == layer_a[1] - layer_a[0])

        hits, total = parse_ratio(row["functional"]["pass_ratio"])
        failed = failed_cases(bench, system, layer_a_only=False)
        c.equal(table, f"{system}: đáp ứng yêu cầu [95% Wilson]", expected_functional[index],
                f"{ratio(hits, total)} {wilson(hits, total)}")
        c.claim(table, f"{system}: đáp ứng khớp danh sách ca lỗi", f"{total - hits} ca không đạt",
                f"{len(failed)} ca không đạt", len(failed) == total - hits)

        split = row["split_breakdown"]
        c.equal(table, f"{system}: phát triển / giữ riêng", expected_split[index],
                " / ".join(pct(fraction(split[name]["pass_ratio"])) for name in ("dev", "holdout")))

        quality = row["layer_b"]["b2_quality"]
        if quality.get("ndcg_at_3") is not None:
            low, high = quality["ndcg_at_3_ci95"]
            c.equal(table, f"{system}: nDCG@3 [95% CI]", expected_ndcg[index],
                    f"{vn(quality['ndcg_at_3'], 3)} [{vn(low, 3)}; {vn(high, 3)}]", READ_BACK)
            c.equal(table, f"{system}: bộ đầu tốt / kém", expected_top1[index],
                    f"{pct(quality['hit_at_1'])} / {pct(quality['unacceptable_rate'])}", READ_BACK)

        cost = row["layer_b"]["b5_cost"]
        tokens = f"{cost['total_estimated_tokens']:,}".replace(",", ".")
        c.equal(table, f"{system}: token ước lượng (lượt gọi LLM)", expected_cost[index],
                f"{tokens} ({vn(cost['avg_llm_calls'], 2)})", READ_BACK)

    for system, expected in (("B1", "87,6% (226/258)"), ("M-Full", "92,6% (239/258)")):
        context = summary[system]["layer_b"]["b1_context"]
        c.equal(table, f"{system}: hiểu đúng ngữ cảnh", expected,
                f"{pct(context['hits'] / context['total_checks'])} ({context['hits']}/{context['total_checks']})")

    for system, expected in (("B0", "— / 1,90"), ("B1", "— / 3,23"), ("M-Full", "99,4% / 3,39"), ("B2", "100% / 4,04")):
        explanation = summary[system]["layer_b"]["b4_explanation"]
        accepted = explanation.get("explanation_llm_accepted_rate")
        accepted_text = "—" if accepted is None else ("100%" if accepted == 1 else pct(accepted))
        c.equal(table, f"{system}: giải thích (đúng dữ liệu / hữu ích)", expected,
                f"{accepted_text} / {vn(explanation['explanation_usefulness_mean'], 2)}", READ_BACK)

    full_tokens = summary["M-Full"]["layer_b"]["b5_cost"]["total_estimated_tokens"]
    single_tokens = summary["B2"]["layer_b"]["b5_cost"]["total_estimated_tokens"]
    c.equal("Mục 6.2.1", "M-Full dùng ít token hơn B2", "55,5%", pct(1 - full_tokens / single_tokens))

    for layer_a_only, label in ((False, "đáp ứng yêu cầu"), (True, "ràng buộc bắt buộc")):
        full = failed_cases(bench, "M-Full", layer_a_only=layer_a_only)
        single = failed_cases(bench, "B2", layer_a_only=layer_a_only)
        only_full, only_single = len(full - single), len(single - full)
        p_value = exact_binomial_two_sided(only_full, only_full + only_single)
        c.claim("Mục 6.2.1", f"McNemar M-Full vs B2, {label}", "p ≥ 0,25",
                f"p = {vn(p_value, 3)} (chỉ M-Full trượt {only_full}, chỉ B2 trượt {only_single})", p_value >= 0.25)
    holdout = [summary[s]["split_breakdown"]["holdout"]["pass_ratio"] for s in ("M-Full", "B2")]
    c.equal("Mục 6.2.1", "Giữ riêng: M-Full / B2", "17/18 / 17/18", " / ".join(holdout), READ_BACK)

    table = "Bảng 6.4"
    expected_pairs = {
        "B0": "52 | 44 (84,6%) | 0 | 8 | 100,0%",
        "B1": "40 | 15 (37,5%) | 10 | 15 | 80,0%",
        "B2": "49 | 10 (20,4%) | 3 | 36 | 93,9%",
    }
    for system, expected in expected_pairs.items():
        pair = bench["pairwise_comparisons"][system]
        computed = (f"{pair['total_pairs']} | {pair['wins']} ({pct(pair['wins'] / pair['total_pairs'])}) | "
                    f"{pair['ties']} | {pair['losses']} | {pct(pair['position_consistency_rate'])}")
        adds_up = pair["wins"] + pair["ties"] + pair["losses"] == pair["total_pairs"]
        c.claim(table, f"M-Full vs {system} (cặp hợp lệ | thắng | hòa | thua | nhất quán)", expected, computed,
                adds_up and computed == expected, READ_BACK)
    b2 = bench["pairwise_comparisons"]["B2"]
    decided = b2["wins"] + b2["losses"]
    p_value = exact_binomial_two_sided(b2["wins"], decided)
    c.claim("Mục 6.2.1", "Kiểm định dấu: B2 thắng trên các cặp phân định", "36/46, p < 0,001",
            f"{b2['losses']}/{decided}, p = {p_value:.5f}".replace(".", ","),
            b2["losses"] == 36 and decided == 46 and p_value < 0.001)


def fraction(text: str) -> float:
    hits, total = parse_ratio(text)
    return hits / total


# --- Table 6.5: latency --------------------------------------------------------


def check_latency(c: Collector) -> None:
    table = "Bảng 6.5"
    data = load(CHAT_LATENCY)
    configurations = (
        ("Mặc định (giải thích dựng sẵn)", data["main_run"]["runs"]["llm_explanations_off"],
         "54 | 2,08 s | 3,94 s | 4,23 s | 77% | 0,06 s"),
        ("Bật giải thích bằng LLM", data["main_run"]["runs"]["llm_explanations_on"],
         "54 | 4,90 s | 6,64 s | 8,65 s | 90% | 0,07 s"),
        ("Bật giải thích LLM, có mốc thời gian cứng", data["confirmation_run"]["runs"]["llm_explanations_on"],
         "12 | 3,63 s | — | 4,07 s | 98% | 0,07 s"),
    )
    for label, run, expected in configurations:
        requests = run["requests"]
        served = [r for r in requests if r["status_code"] == 200]
        total = [r["total_ms"] for r in served]
        local = [r["total_ms"] - r["llm_ms"] - r["weather_ms"] for r in served]
        share_all = sum(r["llm_ms"] for r in requests) / sum(r["total_ms"] for r in requests)
        p90 = "—" if len(served) < 20 else seconds(interpolated_percentile(total, 0.9))
        computed = (f"{len(served)} | {seconds(interpolated_percentile(total, 0.5))} | {p90} | "
                    f"{seconds(interpolated_percentile(total, 0.95))} | {pct(share_all, 0)} | "
                    f"{vn(interpolated_percentile(local, 0.5) / 1000, 2)} s")
        c.equal(table, label, expected, computed)
        if len(served) != len(requests):
            share_served = sum(r["llm_ms"] for r in served) / sum(total)
            c.note(table, f"{label}: trung vị và phân vị tính trên {len(served)} yêu cầu thành công, còn tỷ trọng "
                          f"chờ Gemini {pct(share_all, 0)} tính trên cả {len(requests)} yêu cầu (gồm "
                          f"{len(requests) - len(served)} yêu cầu trả 422 NO_COMPLETE_OUTFIT). Tính trên "
                          f"{len(served)} yêu cầu thành công thì tỷ trọng là {pct(share_served, 0)}.")


# --- Table 6.6: ablation (offline, deterministic) ------------------------------


def rerun_offline_benchmark(directory: Path) -> Path:
    report = directory / "offline_rerun.json"
    command = [
        sys.executable, str(BACKEND_DIR / "scripts" / "evaluate_multi_agent_chatbot.py"),
        "--systems", ",".join(OFFLINE_SYSTEMS), "--split", "all", "--include-stress", "--include-noise",
        "--report-json", str(report), "--report-md", str(directory / "offline_rerun.md"),
    ]
    print("Đang chạy lại benchmark ngoại tuyến (khoảng 80 giây, không gọi LLM)...", flush=True)
    subprocess.run(command, check=True, cwd=REPOSITORY_ROOT, capture_output=True)
    return report


def check_ablation(c: Collector, report_path: Path, source_label: str) -> None:
    table = "Bảng 6.6"
    data = load(report_path)
    summary, stress, noise = data["representative_summary"], data["stress_summary"], data["noise_robustness"]
    expected = {
        "B0": "49/56 (87,5%) | 34/56 (60,7%) | 55,3% / 72,2% | 0/12 [0 / 0] | — | —",
        "M-NoLoops": "56/56 (100%) | 43/56 (76,8%) | 79,0% / 72,2% | 4/12 [0 / 0] | 76,8% → 76,8% | 70,0% / 0,792",
        "B1": "56/56 (100%) | 43/56 (76,8%) | 79,0% / 72,2% | 4/12 [0 / 0] | 76,8% → 76,8% | 70,0% / 0,792",
        "M-NoLoop1": "56/56 (100%) | 43/56 (76,8%) | 79,0% / 72,2% | 8/12 [0 / 4] | 76,8% → 76,8% | 70,0% / 0,792",
        "M-NoLoop2": "56/56 (100%) | 48/56 (85,7%) | 86,8% / 83,3% | 8/12 [5 / 0] | 85,7% → 85,7% | 73,3% / 0,815",
        "M-NoPersonalization": "55/56 (98,2%) | 47/56 (83,9%) | 84,2% / 83,3% | 8/12 [5 / 0] | 83,9% → 83,9% | 80,0% / 0,844",
        "M-Full": "56/56 (100%) | 48/56 (85,7%) | 86,8% / 83,3% | 12/12 (100%) [5 / 4] | 85,7% → 85,7% | 73,3% / 0,815",
    }
    for system, report_value in expected.items():
        row = summary[system]
        split = row["split_breakdown"]
        stress_row = stress[system]
        stress_hits = parse_ratio(stress_row["pass_ratio"])
        stress_text = (ratio(*stress_hits) if stress_hits[0] == stress_hits[1] else stress_row["pass_ratio"])
        stress_text += f" [{stress_row['loop1_count']} / {stress_row['loop2_count']}]"
        if system == "B0":
            noise_text = "— | —"
        else:
            n = noise[system]
            noise_text = (f"{pct(n['clean_func_rate'])} → {pct(n['noisy_func_rate'])} | "
                          f"{pct(n['top1_exact_stability_rate'])} / {vn(n['top1_mean_core_jaccard'], 3)}")
        computed = (f"{ratio(*parse_ratio(row['layer_a']['case_pass_ratio']))} | "
                    f"{ratio(*parse_ratio(row['functional']['pass_ratio']))} | "
                    f"{pct(fraction(split['dev']['pass_ratio']))} / {pct(fraction(split['holdout']['pass_ratio']))} | "
                    f"{stress_text} | {noise_text}")
        c.equal(table, system, report_value, computed, source_label)


# --- Personalization and retrieval (section 6.3.2) -----------------------------


def check_personalization_and_retrieval(c: Collector) -> None:
    table = "Mục 6.3.2"
    personalization = load(LIVE_BENCHMARK)["representative_summary"]["M-Full"]["layer_b"]["b3_personalization"]
    c.equal(table, "Phân biệt hồ sơ sở thích", "5/5", personalization["profile_differentiation_ratio"], READ_BACK)
    c.equal(table, "Tách hoàn cảnh tương phản", "3/3", personalization["contrastive_pair_diff_ratio"], READ_BACK)
    c.equal(table, "Không gợi ý lại bộ vừa mặc", "4/4", personalization["recent_wear_avoid_ratio"], READ_BACK)
    offline = load(OFFLINE_BENCHMARK)["representative_summary"]["M-NoPersonalization"]["layer_b"]["b3_personalization"]
    c.claim(table, "Tắt cá nhân hóa: không phân biệt hồ sơ nào", "0 hồ sơ",
            offline["profile_differentiation_ratio"], offline["profile_differentiation_ratio"].startswith("0/"), READ_BACK)
    retrieval = load(RETRIEVAL_REPORT)
    with_text, metadata_only = retrieval["metadata_plus_full_text"], retrieval["metadata_only"]
    c.equal(table, "Recall@10 truy xuất tủ đồ", "100%", pct(with_text["recall_at_10"], 0), READ_BACK)
    c.claim(table, "Precision@5 tốt hơn chỉ lọc thuộc tính", "cao hơn",
            f"{vn(with_text['precision_at_5'], 4)} so với {vn(metadata_only['precision_at_5'], 4)}",
            with_text["precision_at_5"] > metadata_only["precision_at_5"], READ_BACK)


# --- Tables 6.7, 6.8 and 6.9: wardrobe digitization ----------------------------


def attribute_scores(run: str, gold_path: Path) -> dict[str, Any]:
    return score_attributes(load(ATTRIBUTE_RUNS[run]), _load_gold(gold_path))


def exact_formality(scores: dict[str, Any]) -> set[str]:
    return {item for item, verdict in scores["per_item"].items()
            if verdict is not None and verdict.get("formality_error") == 0}


def check_attributes(c: Collector) -> None:
    table = "Bảng 6.7"
    runs = {name: attribute_scores(name, GOLD_V1) for name in ("yolo_flash", "gemini_flash", "gemini_lite")}
    rows = (
        ("Loại đồ (6 lớp phối đồ)", "category", ("57/58 (98,3%)", "57/58 (98,3%)", "57/58 (98,3%)")),
        ("Nhóm đồ hiển thị", "item_group", ("54/58 (93,1%)", "57/58 (98,3%)", "57/58 (98,3%)")),
        ("Kiểu đồ chi tiết", "garment_type", ("50/58 (86,2%)", "52/58 (89,7%)", "53/58 (91,4%)")),
        ("Màu sắc chính", "primary_color", ("53/58 (91,4%)", "54/58 (93,1%)", "51/58 (87,9%)")),
        ("Họa tiết", "pattern", ("55/58 (94,8%)", "56/58 (96,6%)", "56/58 (96,6%)")),
        ("Chất liệu", "material", ("56/58 (96,6%)", "54/58 (93,1%)", "55/58 (94,8%)")),
    )
    labels = ("YOLO-World + 3.6 Flash", "Gemini 3.6 Flash", "Gemini 3.5 Flash-Lite")
    for row_label, metric, expected in rows:
        for column, (name, scores) in enumerate(runs.items()):
            value = scores["metrics"][metric]
            c.equal(table, f"{row_label}, {labels[column]}", expected[column], ratio(value["correct"], value["total"]))
    for column, (name, scores) in enumerate(runs.items()):
        expected = ("11/58 / 7,7 s", "0/58 / 11,6 s", "0/58 / 5,3 s")[column]
        frame = scores["full_frame_box"]
        c.equal(table, f"Cắt toàn khung / trung vị độ trễ, {labels[column]}", expected,
                f"{frame['count']}/{frame['total']} / {vn(scores['latency_seconds']['median'], 1)} s")

    flash, lite = exact_formality(runs["gemini_flash"]), exact_formality(runs["gemini_lite"])
    only_flash, only_lite = len(flash - lite), len(lite - flash)
    p_value = exact_binomial_two_sided(only_lite, only_flash + only_lite)
    c.equal("Mục 6.4.1", f"Trang trọng: 3.6 Flash vs Flash-Lite, McNemar ({only_flash} so với {only_lite} ảnh)",
            "p = 0,021", f"p = {vn(p_value, 3)}")
    c.note("Mục 6.4.1", "Giá trị p = 0,021 giữa Flash và Flash-Lite tính theo nhãn gold v1 (thang cũ). Theo gold v2 "
                        "của Bảng 6.8, Flash cũng hơn Flash-Lite (35 so với 25 ảnh đúng chính xác).")

    table = "Bảng 6.8"
    old = attribute_scores("gemini_flash", GOLD_V2)
    new = attribute_scores("gemini_flash_five_level", GOLD_V2)
    for label, scores, expected in (("Câu lệnh cũ", old, ("35/58 (60,3%)", "0,397", "−0,397", "23 thấp / 0 cao")),
                                    ("Câu lệnh mới", new, ("50/58 (86,2%)", "0,123", "−0,018", "4 thấp / 3 cao"))):
        errors = [v["formality_error"] for v in scores["per_item"].values()
                  if v is not None and v.get("formality_error") is not None]
        exact = scores["metrics"]["formality_exact"]
        c.equal(table, f"{label}: đúng chính xác", expected[0], ratio(exact["correct"], exact["total"]))
        c.equal(table, f"{label}: MAE", expected[1], vn(statistics.fmean(abs(e) for e in errors), 3))
        c.equal(table, f"{label}: sai số có dấu", expected[2],
                vn(statistics.fmean(errors), 3).replace("-", "−"))
        c.equal(table, f"{label}: thấp hơn / cao hơn", expected[3],
                f"{sum(e < 0 for e in errors)} thấp / {sum(e > 0 for e in errors)} cao")
    before, after = exact_formality(old), exact_formality(new)
    gained, lost = len(after - before), len(before - after)
    c.equal(table, f"McNemar câu lệnh mới vs cũ ({gained} so với {lost} ảnh)", "p = 0,0026",
            f"p = {vn(exact_binomial_two_sided(lost, gained + lost), 4)}")
    c.equal(table, "Mức tăng độ chính xác", "25,9 điểm %",
            f"{vn((len(after) - len(before)) / 58 * 100, 1)} điểm %")


def localization(manifest: Path, raw_path: Path) -> tuple[LocalizationDataset, dict[str, Any], dict[str, Any]]:
    dataset = LocalizationDataset.model_validate_json(manifest.read_text(encoding="utf-8"))
    raw = load(raw_path)
    return dataset, raw, score_localization(raw, dataset)


def iou_only_matches(dataset: LocalizationDataset, raw: dict[str, Any]) -> dict[str, int]:
    rows = {row["id"]: row for row in raw["localization_results"]}
    matched: dict[str, int] = {}
    for case in dataset.cases:
        boxes = [tuple(box["box"]) for box in rows[case.id]["boxes"]]
        coverage = region_coverage([r.box for r in case.regions], boxes, dataset.iou_threshold, min_retention=0.0)
        matched[case.id] = int(coverage["matched_regions"])
    return matched


def check_localization(c: Collector) -> None:
    table = "Bảng 6.9"
    results: dict[tuple[str, str], tuple[LocalizationDataset, dict[str, Any], dict[str, Any]]] = {}
    for name, (manifest, yolo, gemini) in LOCALIZATION_RUNS.items():
        results[(name, "yolo")] = localization(manifest, yolo)
        results[(name, "gemini")] = localization(manifest, gemini)

    def strict(name: str, detector: str, interval: bool) -> str:
        scores = results[(name, detector)][2]
        text = ratio(scores["matched_regions"], scores["expected_regions"])
        return f"{text} {wilson(scores['matched_regions'], scores['expected_regions'], unit='%')}" if interval else text

    c.equal(table, "Tập B nghiêm ngặt, YOLO-World", "17/47 (36,2%) [24,0%; 50,5%]", strict("B", "yolo", True))
    c.equal(table, "Tập B nghiêm ngặt, Gemini", "25/47 (53,2%) [39,2%; 66,7%]", strict("B", "gemini", True))
    for detector, expected in (("yolo", "26/47 (55,3%) [41,2%; 68,6%]"), ("gemini", "44/47 (93,6%) [82,8%; 97,8%]")):
        dataset, raw, _ = results[("B", detector)]
        hits = sum(iou_only_matches(dataset, raw).values())
        c.equal(table, f"Tập B IoU ≥ 0,5, {detector}", expected, f"{ratio(hits, 47)} {wilson(hits, 47, unit='%')}")
    for detector, expected in (("yolo", "8/27 (29,6%)"), ("gemini", "16/27 (59,3%) [40,7%; 75,5%]")):
        dataset, _, scores = results[("B", detector)]
        flat = [case for case in dataset.cases if case.id.startswith(FLAT_LAY_PREFIX)]
        hits = sum(int(scores["per_case"][case.id]["matched_regions"]) for case in flat)
        total = sum(len(case.regions) for case in flat)
        text = ratio(hits, total) + (f" {wilson(hits, total, unit='%')}" if detector == "gemini" else "")
        c.equal(table, f"Ảnh trải phẳng ({len(flat)} ảnh), {detector}", expected, text)
    for detector, expected in (("yolo", "5/10 (50,0%) (2/5 ảnh)"), ("gemini", "9/10 (90,0%) (5/5 ảnh)")):
        scores = results[("C", detector)][2]
        count = scores["count_pass"]
        c.equal(table, f"Tập C nghiêm ngặt, {detector}", expected,
                f"{strict('C', detector, False)} ({count['count']}/{count['total']} ảnh)")
    for detector, expected in (("yolo", "32 / 9 (0,24 s)"), ("gemini", "60 / 11 (5,3 s; phân vị 90 là 6,9 s)")):
        boxes = [sum(len(row["boxes"]) for row in results[(name, detector)][1]["localization_results"])
                 for name in ("B", "C")]
        latency = results[("B", detector)][2]["latency_seconds"]
        suffix = (f"{vn(latency['median'], 2)} s" if detector == "yolo"
                  else f"{vn(latency['median'], 1)} s; phân vị 90 là {vn(latency['p90'], 1)} s")
        c.equal(table, f"Số khung dự đoán B / C và độ trễ, {detector}", expected, f"{boxes[0]} / {boxes[1]} ({suffix})")

    better = worse = images = 0
    for name in ("B", "C"):
        yolo_cases, gemini_cases = results[(name, "yolo")][2]["per_case"], results[(name, "gemini")][2]["per_case"]
        for case_id in yolo_cases:
            images += 1
            delta = int(gemini_cases[case_id]["matched_regions"]) - int(yolo_cases[case_id]["matched_regions"])
            better += delta > 0
            worse += delta < 0
    p_value = exact_binomial_two_sided(worse, better + worse)
    c.equal("Mục 6.4.1", "Gemini vs YOLO-World theo ảnh (kiểm định dấu)", "tốt hơn 9/21, kém 1, p = 0,021",
            f"tốt hơn {better}/{images}, kém {worse}, p = {vn(p_value, 3)}")


def check_ingestion_calls(c: Collector) -> None:
    calls = errors = 0
    for name in ("gemini_flash", "gemini_lite", "yolo_flash", "yolo_lite"):
        raw = load(ATTRIBUTE_RUNS[name])
        for row in raw["attribute_results"]:
            provider_calls = list(row["vision_calls"])
            if raw["detector"] == "gemini":
                provider_calls += row["detector_calls"]
            calls += len(provider_calls)
            errors += sum(call["status"] != "ok" for call in provider_calls)
    for name in ("B", "C"):
        raw = load(LOCALIZATION_RUNS[name][2])
        calls += len(raw["localization_results"])
        errors += sum(row["status"] != "ok" for row in raw["localization_results"])
    c.equal("Mục 6.4.1", "Lượt gọi Gemini trả phí (25/11) / lỗi", "376 / 0", f"{calls} / {errors}")


# --- Table 6.10: virtual try-on --------------------------------------------------


def tryon_branches(runs: Iterable[dict[str, Any]]) -> dict[str, str]:
    """A FASHN run that starts with the one-pieces pass is a dress outfit."""
    return {run["case_id"]: ("dress" if run["calls"][0]["stage"].endswith("one-pieces") else "top_bottom")
            for run in runs if run["provider"] == "fashn"}


def check_tryon(c: Collector) -> None:
    table = "Bảng 6.10"
    raw = load(TRYON_RAW)
    runs, salt, providers = raw["runs"], raw["salt"], raw["providers"]
    ratings = [load(path) for path in TRYON_RATINGS]
    run_summary = summarize_runs(runs)
    rating_summary = summarize_ratings(ratings, salt, providers)
    branches = tryon_branches(runs)

    def branch_latency(provider: str, branch: str) -> float:
        values = [run["total_latency_ms"] / 1000 for run in runs
                  if run["provider"] == provider and run["success"] and branches[run["case_id"]] == branch]
        return percentile(values, 50) or 0.0

    fidelity: dict[tuple[str, str], list[int]] = {}
    for document in ratings:
        for row in document["ratings"]:
            provider = blind_labels(row["case_id"], salt, providers)[row["label"]]
            fidelity.setdefault((provider, row["case_id"]), []).append(row["garment_fidelity"])

    def branch_fidelity(provider: str, branch: str) -> float:
        return statistics.fmean(score for (p, case), scores in fidelity.items()
                                if p == provider and branches[case] == branch for score in scores)

    expected = {
        "fashn": ("10/10 / 1,7 lượt", "20,4 s / 25,2 s (22,3 s / 10,4 s)", "$0,1275", "3,83 (3,67 / 4,22)",
                  "4,97 / 4,60", "4/30 (13,3%)"),
        "flux": ("10/10 / 1,0 lượt", "7,0 s / 17,8 s (7,0 s / 8,2 s)", "$0,0475", "4,73 (4,76 / 4,67)",
                 "4,93 / 5,00", "0/30 (0,0%)"),
    }
    for provider, values in expected.items():
        run, rating = run_summary[provider], rating_summary[provider]
        computed = (
            f"{run['succeeded']}/{run['attempted']} / {vn(run['mean_model_calls'], 1)} lượt",
            f"{vn(run['latency_ms_p50'] / 1000, 1)} s / {vn(run['latency_ms_p95'] / 1000, 1)} s "
            f"({vn(branch_latency(provider, 'top_bottom'), 1)} s / {vn(branch_latency(provider, 'dress'), 1)} s)",
            f"${vn(run['estimated_cost_usd_per_success'], 4)}",
            f"{vn(rating['mean_garment_fidelity'], 2)} ({vn(branch_fidelity(provider, 'top_bottom'), 2)} / "
            f"{vn(branch_fidelity(provider, 'dress'), 2)})",
            f"{vn(rating['mean_person_preservation'], 2)} / {vn(rating['mean_realism'], 2)}",
            ratio(round(rating["unacceptable_rate"] * rating["ratings"]), rating["ratings"]),
        )
        names = ("Hoàn tất / lượt gọi", "Trễ trung vị / p95 (áo quần / đầm)", "Chi phí mỗi bộ",
                 "Trung thực trang phục (áo quần / đầm)", "Giữ dáng / tự nhiên", "Lỗi nặng")
        for name, report_value, computed_value in zip(names, values, computed):
            c.equal(table, f"{name}, {provider.upper()}", report_value, computed_value)

    fashn, flux = run_summary["fashn"], run_summary["flux"]
    c.equal(table, "Giảm số lượt gọi", "41,2%", pct(1 - flux["mean_model_calls"] / fashn["mean_model_calls"]))
    c.equal(table, "Nhanh hơn ở trung vị", "2,9 lần", f"{vn(fashn['latency_ms_p50'] / flux['latency_ms_p50'], 1)} lần")
    c.equal(table, "Tiết kiệm chi phí", "62,7%",
            pct(1 - flux["estimated_cost_usd_per_success"] / fashn["estimated_cost_usd_per_success"]))
    better = sum(statistics.fmean(fidelity[("flux", case)]) > statistics.fmean(fidelity[("fashn", case)])
                 for case in branches)
    c.equal(table, "FLUX trung thực hơn", "8/10 bộ", f"{better}/{len(branches)} bộ")
    agree = all(
        statistics.fmean(r["garment_fidelity"] for r in doc["ratings"]
                         if blind_labels(r["case_id"], salt, providers)[r["label"]] == "flux")
        > statistics.fmean(r["garment_fidelity"] for r in doc["ratings"]
                           if blind_labels(r["case_id"], salt, providers)[r["label"]] == "fashn")
        for doc in ratings)
    c.claim(table, "Cả ba người chấm cho FLUX trung thực hơn", "đồng thuận", "đồng thuận" if agree else "không",
            agree)
    roles = "; ".join(f"{doc['rater']}: {doc.get('rater_role', '?')}" for doc in ratings)
    c.note(table, f"Vai trò người chấm ghi trong phiếu: {roles}. Ảnh được che tên và xáo trộn A/B, "
                  "nhưng R1 là người thiết kế thực nghiệm nên không hoàn toàn \"mù\".")


# --- Figures that appear only on the defense slides ------------------------------


def check_slides(c: Collector) -> None:
    from sqlmodel import SQLModel

    import app.models.entities  # noqa: F401  (registers every table on SQLModel.metadata)
    from app.agents.state import MAX_RELAXATION_ROUNDS
    from app.agents.stylist_graph import create_stylist_graph

    nodes = [node for node in create_stylist_graph().get_graph().nodes if not node.startswith("__")]
    c.equal("Slide 5, 9", f"Số tác tử trong đồ thị LangGraph ({', '.join(nodes)})", "5", str(len(nodes)))
    c.equal("Slide 5", "Vòng lặp 1: số lượt nới lỏng tối đa", "≤ 2 lượt", f"≤ {MAX_RELAXATION_ROUNDS} lượt")
    c.equal("Slide 9", "Số bảng dữ liệu", "23 bảng", f"{len(SQLModel.metadata.tables)} bảng")

    settings: dict[str, str] = {}
    for line in (REPOSITORY_ROOT / ".env.production.example").read_text(encoding="utf-8").splitlines():
        key, separator, value = line.partition("=")
        if separator and not key.startswith("#"):
            settings[key.strip()] = value.strip()
    c.equal("Slide 10", "Hạn mức mỗi người/ngày: tư vấn · ảnh · thử đồ", "30 · 20 · 5",
            " · ".join(settings[k] for k in ("QUOTA_CHAT_PER_USER", "QUOTA_INGESTION_IMAGES_PER_USER",
                                             "QUOTA_TRYON_PER_USER")))

    samples = load(HUMAN_VS_JUDGE)["per_sample"]
    rho = compute_spearman_rho([s["human_mean"] for s in samples], [s["judge_score"] for s in samples]) or 0.0
    c.equal("Slide 11", "Giám khảo so với 3 người chấm", "ρ = 0,90", f"ρ = {vn(rho, 2)}")

    b1_ms = load(LIVE_BENCHMARK)["representative_summary"]["B1"]["layer_b"]["b5_cost"]["latency_ms"]["p50_ms"]
    c.claim("Slide 12", "Trung vị độ trễ B1 (xử lý trong tiến trình, không gọi LLM)", "< 0,1 s",
            f"{vn(b1_ms / 1000, 3)} s", b1_ms < 100, READ_BACK)
    extended = [r for r in load(TRYON_EXTRAS)["renders"] if r["arm"] == "extended"]
    c.equal("Slide 14", "Thử đồ nhiều lớp, giày, mũ (bố cục lưới mới) hoàn tất", "6/6",
            f"{sum(r['success'] for r in extended)}/{len(extended)}")


# --- Output --------------------------------------------------------------------


def collect(offline_report: Path, offline_label: str) -> Collector:
    collector = Collector()
    steps: tuple[Callable[[Collector], None], ...] = (
        check_datasets, check_calibration, check_live_benchmark, check_latency,
    )
    for step in steps:
        step(collector)
    check_ablation(collector, offline_report, offline_label)
    for step in (check_personalization_and_retrieval, check_attributes, check_localization,
                 check_ingestion_calls, check_tryon, check_slides):
        step(collector)
    return collector


def render(collector: Collector) -> str:
    lines: list[str] = []
    current = None
    for check in collector.checks:
        if check.table != current:
            current = check.table
            lines.append(f"\n== {current} ==")
        status = "KHỚP" if check.ok else "LỆCH"
        lines.append(f"[{status}] {check.label} ({check.method})")
        lines.append(f"        công bố : {check.report}")
        lines.append(f"        tính lại: {check.computed}")
    mismatches = [check for check in collector.checks if not check.ok]
    lines.append("")
    lines.append(f"Tổng cộng {len(collector.checks)} số liệu: {len(collector.checks) - len(mismatches)} khớp, "
                 f"{len(mismatches)} lệch.")
    if collector.notes:
        lines.append("\nGhi chú:")
        lines.extend(f"- {note.table}: {note.text}" for note in collector.notes)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rerun-offline", action="store_true",
                        help="Re-run the deterministic offline benchmark and check Table 6.6 against it")
    parser.add_argument("--json-out", type=Path, help="Also write every check as JSON")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    logging.disable(logging.WARNING)

    with TemporaryDirectory() as directory:
        if args.rerun_offline:
            offline_report, offline_label = rerun_offline_benchmark(Path(directory)), "chạy lại"
        else:
            offline_report, offline_label = OFFLINE_BENCHMARK, READ_BACK
        collector = collect(offline_report, offline_label)

    print(render(collector))
    if args.json_out:
        args.json_out.write_text(json.dumps(
            {"checks": [asdict(check) for check in collector.checks],
             "notes": [asdict(note) for note in collector.notes]},
            ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0 if all(check.ok for check in collector.checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
