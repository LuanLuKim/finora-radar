# Backend — Order-to-Cash core

- `common/`: tiền VND, lịch ngày làm việc, canonical digest.
- `data_integration/`: intake, chuẩn hóa, coverage và snapshot theo merchant.
- `policy_catalog/`, `policy_engine/`: hợp đồng, phí, hạn và tra cứu tất định (C12). `policy_intake/`: đọc tài liệu hợp đồng, chỉ có hiệu lực sau khi chủ duyệt.
- `financial_intelligence/`: matching, forecast, diagnosis, verification và analytics (C02).
- `investigation/`: Investigation Agent, công cụ chỉ đọc, `simulate_allocation` và xác nhận của kế toán (C03, C04).
- `recovery/`: lọc hành động, Recovery Agent và bản nháp (C05). `resolution/`: vòng đời hồ sơ, bàn giao mô phỏng (C06).
- `channel_review/`: khuyến nghị kênh theo quy tắc, không gọi mô hình (C07, C08).
- `agents/`: gọi mô hình, che dữ liệu, cache và Gemini Decision 2. `governance/`: quyền, chữ ký, consent, kiểm đầu ra AI (C11).
- `shared_state/`, `orchestrator/`, `knowledge/`: phiên dữ liệu và khóa (C09), điều phối sự kiện (C10), tri thức của doanh nghiệp (C14).
- `contracts/`: kiểu dữ liệu dùng chung giữa các package.
- `presentation/`: view model cho màn hình, chiếu từ release (không quyết định tiền, không đọc PII người mua).
- `api/`: server HTTP cho frontend (`python -B -m backend.api.server`, cổng 8000). Mở trực tiếp SQLite bằng thư viện [`src/database/`](../database/README.md) (`FINORA_DB_PATH`).
- `cli.py`: chạy batch và xuất `summary.json` cùng `releases/<merchant>.json`.

Chạy cả hai tiến trình (ứng dụng 8000, cổng web 8080): `python -B scripts/run_services.py`, rồi mở http://127.0.0.1:8080/.

Chạy batch và test từ repo root (Git Bash; với PowerShell, đặt `$env:PYTHONPATH = 'src'` trước):

```bash
PYTHONPATH=src python -B -m backend.cli run --data 'H4B S1_Round 2_Topic 2_dataset/ai-merchant-revenue-assurance' --out "$(mktemp -d)"
python -m pytest -q
node tests/frontend/run.mjs
```

Phần phụ thuộc bắt buộc gồm openpyxl, pypdf và defusedxml. OCR cục bộ và pytest là nhóm cài thêm trong [`pyproject.toml`](../../pyproject.toml). `-B` và `tests/backend/conftest.py` không cho Python ghi bytecode vào `src/` khi chạy CLI và test tương ứng.

Thiết kế: [C01](../../docs/components/c01-data-integration.md), [C02](../../docs/components/c02-financial-intelligence.md), [bản đồ triển khai](../../docs/architecture/implementation-map.md).
