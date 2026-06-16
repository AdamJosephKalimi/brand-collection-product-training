"""
Tests for PO table/header detection in ItemGenerationService.

Regression coverage for the bug where a PO with a title/vendor banner above the
real table caused "LLM could not identify SKU column": pandas treats row 0 as the
header, so the real ["SKU", "Color", "Size", "Quantity"] row gets pushed into the
data and the column identifier never sees a SKU column.

The service module instantiates Firebase/LLM singletons at import time, so we stub
those leaf modules before import. The methods under test are pure, so we build the
instance with __new__ and skip __init__.

Run standalone:  python3 test_item_generation_po_parsing.py
(Also works under pytest if it is ever added: functions are named test_*.)
"""
import sys
import types

# --- Stub heavy singleton modules so importing the service doesn't init Firebase ---
for _name in (
    'app.services.firebase_service',
    'app.services.storage_service',
    'app.services.parser_service',
    'app.services.llm_service',
):
    _m = types.ModuleType(_name)
    setattr(_m, _name.split('.')[-1], object())  # the singleton the module exports
    sys.modules[_name] = _m

from app.services.item_generation_service import ItemGenerationService  # noqa: E402


def _service():
    # Skip __init__ (which wires the singletons); the methods under test are pure.
    return ItemGenerationService.__new__(ItemGenerationService)


# Mirrors what parser_service.parse_excel produces with pandas' default header=0:
# the banner's first row becomes raw_headers, everything below becomes raw_rows.
BANNER_HEADERS = ['PURCHASE ORDER', 'Unnamed: 1', 'Unnamed: 2', 'Unnamed: 3']
BANNER_ROWS = [
    ['', '', '', ''],
    ['Vendor:', 'R13 Denim', '', ''],
    ['Season:', 'SS26', '', ''],
    ['PO Number:', 'PO-R13-SS26-W-0001', '', ''],
    ['Order Date:', '2026-06-15', '', ''],
    ['Department:', 'Womens', '', ''],
    ['', '', '', ''],
    ['SKU', 'Color', 'Size', 'Quantity'],          # the real header, row offset 8
    ['R13WD211-D446B', 'ECRU BANDANA', '27', 12],
    ['R13WD232-D446B', 'ECRU BANDANA', '28', 8],
]


def test_detects_header_below_banner():
    svc = _service()
    headers, rows = svc._normalize_purchase_order_table(BANNER_HEADERS, BANNER_ROWS)
    assert headers == ['SKU', 'Color', 'Size', 'Quantity'], headers
    # Only the two real data rows survive; banner/blank rows are dropped.
    assert len(rows) == 2, rows
    assert rows[0][0] == 'R13WD211-D446B', rows[0]


def test_infer_mapping_after_detection():
    svc = _service()
    headers, _ = svc._normalize_purchase_order_table(BANNER_HEADERS, BANNER_ROWS)
    mapping = svc._infer_column_mapping_from_headers(headers)
    assert mapping == {
        'sku_column': 0, 'color_column': 1, 'size_column': 2, 'quantity_column': 3
    }, mapping


def test_clean_table_where_row0_is_header():
    """A PO with no banner (row 0 already the header) must still work."""
    svc = _service()
    headers = ['SKU', 'Color', 'Size', 'Quantity']
    rows = [['ABC-1', 'Red', 'M', 5], ['ABC-2', 'Blue', 'L', 3]]
    out_headers, out_rows = svc._normalize_purchase_order_table(headers, rows)
    assert out_headers == headers, out_headers
    assert len(out_rows) == 2, out_rows


def test_no_recognizable_header_falls_back():
    """When nothing scores like a PO header, fall back to cleaned raw headers (no crash)."""
    svc = _service()
    headers = ['col1', 'col2', 'col3']
    rows = [['a', 'b', 'c'], ['d', 'e', 'f']]
    out_headers, out_rows = svc._normalize_purchase_order_table(headers, rows)
    assert out_headers == ['col1', 'col2', 'col3'], out_headers
    assert out_rows == rows, out_rows


def test_infer_mapping_skips_unnamed_and_handles_synonyms():
    svc = _service()
    mapping = svc._infer_column_mapping_from_headers(
        ['Unnamed: 0', 'Style Number', 'Colorway', 'Size Range', 'Qty']
    )
    assert mapping['sku_column'] == 1, mapping
    assert mapping['color_column'] == 2, mapping
    assert mapping['size_column'] == 3, mapping
    assert mapping['quantity_column'] == 4, mapping


def test_score_header_row_prefers_sku_row():
    svc = _service()
    sku_row_score = svc._score_po_header_row(['SKU', 'Color', 'Size', 'Quantity'])
    banner_score = svc._score_po_header_row(['PURCHASE ORDER', '', '', ''])
    assert sku_row_score >= 5, sku_row_score
    assert sku_row_score > banner_score, (sku_row_score, banner_score)


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    failures = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"FAIL {t.__name__}: {e}")
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    sys.exit(1 if failures else 0)
