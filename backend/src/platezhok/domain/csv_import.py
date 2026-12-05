import csv
from io import StringIO

from platezhok.domain.orders import OrderDraft, field_errors

CSV_HEADER = (
    "order_id",
    "customer_ref",
    "amount_minor",
    "currency",
    "status",
    "fulfillment_status",
    "payment_ids",
    "revision",
)
CSV_MAX_ROWS = 500
CSV_MAX_BYTES = 256 * 1024
_TEMPLATE = (
    "order_id,customer_ref,amount_minor,currency,status,fulfillment_status,payment_ids,revision\n"
    "order-1001,customer-1001,150000,RUB,unpaid,pending,pay-1001,1\n"
)


def csv_template() -> str:
    return _TEMPLATE


class CsvRow:
    def __init__(
        self,
        line: int,
        draft: OrderDraft | None,
        errors: tuple[str, ...],
        order_id: str,
        customer_ref: str,
        amount_minor: int | None,
        currency: str,
        payment_ids: tuple[str, ...],
        revision: int | None,
    ) -> None:
        self.line = line
        self.draft = draft
        self.errors = errors
        self.order_id = order_id
        self.customer_ref = customer_ref
        self.amount_minor = amount_minor
        self.currency = currency
        self.payment_ids = payment_ids
        self.revision = revision


class CsvDocument:
    def __init__(self, rows: tuple[CsvRow, ...], errors: tuple[str, ...]) -> None:
        self.rows = rows
        self.errors = errors

    @property
    def ok(self) -> bool:
        return not self.errors and all(not row.errors for row in self.rows)


def parse_csv(text: str, shop_currency: str = "RUB") -> CsvDocument:
    if "\x00" in text or len(text.encode("utf-8")) > CSV_MAX_BYTES:
        return CsvDocument((), ("invalid_csv",))
    reader = csv.reader(StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        return CsvDocument((), ("invalid_header",))
    if tuple(cell.strip() for cell in header) != CSV_HEADER:
        return CsvDocument((), ("invalid_header",))
    rows: list[CsvRow] = []
    seen_orders: set[str] = set()
    seen_payments: set[str] = set()
    for index, cells in enumerate(reader, start=2):
        if index - 1 > CSV_MAX_ROWS:
            return CsvDocument(tuple(rows), ("too_many_rows",))
        if not any(cell.strip() for cell in cells):
            continue
        rows.append(_row(index, cells, shop_currency, seen_orders, seen_payments))
    return CsvDocument(tuple(rows), ())


def _row(
    line: int,
    cells: list[str],
    shop_currency: str,
    seen_orders: set[str],
    seen_payments: set[str],
) -> CsvRow:
    if len(cells) != len(CSV_HEADER):
        return _blank(line, "invalid_row")
    raw = [cell.strip() for cell in cells]
    if any(value.startswith(("=", "+", "@", "\t", "\r")) for value in raw):
        return _blank(line, "unsafe_cell", raw[0])
    order_id, customer_ref, amount_text, currency, status, fulfillment, payments, revision_text = (
        raw
    )
    errors: list[str] = []
    amount_minor: int | None = None
    if not amount_text.isdigit() or amount_text.startswith("0"):
        errors.append("invalid_amount")
    else:
        amount_minor = int(amount_text)
    revision: int | None = None
    if revision_text:
        if not revision_text.isdigit() or revision_text.startswith("0"):
            errors.append("invalid_revision")
        else:
            revision = int(revision_text)
    parts = [part.strip() for part in payments.split("|")] if payments else []
    if any(not part for part in parts):
        errors.append("invalid_payment")
    payment_ids = tuple(parts)
    draft = OrderDraft(
        order_id=order_id,
        customer_ref=customer_ref,
        amount_minor=amount_minor or 0,
        currency=currency.upper(),
        status=status.lower(),
        fulfillment_status=fulfillment.lower(),
        payment_ids=payment_ids,
        revision=revision,
    )
    errors.extend(field_errors(draft, shop_currency))
    if order_id in seen_orders:
        errors.append("duplicate_order")
    elif order_id:
        seen_orders.add(order_id)
    for payment_id in payment_ids:
        if payment_id in seen_payments:
            errors.append("duplicate_payment")
        else:
            seen_payments.add(payment_id)
    unique = tuple(dict.fromkeys(errors))
    if unique:
        draft = None
    return CsvRow(
        line,
        draft,
        unique,
        order_id[:64],
        customer_ref[:64],
        amount_minor,
        currency.upper()[:3],
        payment_ids,
        revision,
    )


def _blank(line: int, code: str, order_id: str = "") -> CsvRow:
    return CsvRow(line, None, (code,), order_id[:64], "", None, "", (), None)
