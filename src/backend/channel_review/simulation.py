"""Deterministic sensitivity for a like-for-like collection cohort."""
from decimal import Decimal

from backend.policy_catalog.parameters import get_parameter

DEFAULT_CAPITAL_RATE = Decimal(str(get_parameter("annual_cost_of_capital")))


def _metric(value: int | float | None, unit: str, basis: str = "assumed") -> dict:
    return dict(value=value, unit=unit, basis=basis)


def simulate(metrics: dict[str, dict], window_days: int | None, *,
             capital_rate: Decimal = DEFAULT_CAPITAL_RATE) -> list[dict]:
    """Model fee and timing deltas without representing them as quotes."""
    if not capital_rate.is_finite() or not 0 <= capital_rate <= 1:
        raise ValueError("capital_rate must be a fraction from 0 to 1")
    daily = metrics.get("daily_eligible_receipts_vnd", metrics.get("daily_receipts_vnd", {})).get("value")
    elapsed = metrics.get("settlement_calendar_days", {}).get("value")
    sales = metrics.get("sales_revenue_vnd", {}).get("value")
    fee = metrics.get("effective_fee_bps", {}).get("value")
    processing = metrics.get('processing_volume_vnd', {}).get('value')
    daily = daily if daily is not None and daily > 0 else None
    annual_sales = Decimal(sales) * 365 / window_days if sales is not None and window_days else None
    annual_processing = Decimal(processing) * 365 / window_days if processing and window_days else None
    results = []
    for name, speed_change, fee_change in (("low", -1, -25), ("base", 1, 25), ("high", 2, 50)):
        faster = min(speed_change, elapsed) if elapsed is not None else None
        fee_delta = min(fee_change, fee) if fee is not None and fee >= 0 else None
        capital = Decimal(str(daily)) * faster if daily is not None and faster is not None else None
        savings = (annual_processing * Decimal(str(fee_delta)) / 10_000
                   if annual_processing is not None and fee_delta is not None else None)
        results.append(dict(name=name, status="conditional", conditions=[
            "Giữ nguyên phân khúc, cơ cấu giao dịch và tốc độ bán; chưa tính phí cố định hoặc chi phí chuyển đổi.",
            "Mức thay đổi phí chỉ áp dụng cho mẫu giao dịch khách đã trả, không áp dụng cho toàn bộ doanh số.",
            "Vốn lưu động không tính đơn hủy, giao dịch thu trùng và đơn cần hoàn tiền.",
            "Thay đổi về tốc độ và phí chỉ là giả định kịch bản, không phải điều khoản của nhà cung cấp.",
        ], metrics={
            "calendar_days_observed": _metric(window_days, "calendar_days", "observed"),
            "daily_receipts_vnd": _metric(daily, "VND/calendar_day", "observed"),
            "sales_revenue_vnd": _metric(sales, "VND", "observed"),
            "baseline_settlement_days": _metric(elapsed, "calendar_days", "observed"),
            "baseline_fee_bps": _metric(fee, "bps", "observed"),
            "annual_sales_vnd": _metric(round(annual_sales) if annual_sales is not None else None, "VND/year"),
            "processing_volume_vnd": _metric(processing, "VND", "observed"),
            "days_faster": _metric(faster, "calendar_days"),
            "fee_delta_bps": _metric(fee_delta, "bps"),
            "capital_rate": _metric(float(capital_rate), "fraction/year"),
            "working_capital_released_vnd": _metric(round(capital) if capital is not None else None, "VND one-time"),
            "annual_capital_cost_benefit_vnd": _metric(round(capital * capital_rate) if capital is not None else None,
                                                      "VND/year"),
            "annual_fee_savings_vnd": _metric(round(savings) if savings is not None else None, "VND/year"),
        }))
    return results
