"""以十进制计算，不合并不同币种，不推测部分付款金额。"""
import json
from decimal import Decimal, InvalidOperation
from exceptions import ApiError
from models import StudentServiceContract


def money(value, field):
    try:
        val = Decimal(str(value))
        if val.is_finite() and 0 <= val < 10**10 and val == val.quantize(Decimal(".01")):
            return val.quantize(Decimal(".01"))
    except (ValueError, InvalidOperation):
        pass
    raise ApiError(f"{field} 需为非负金额，最多两位小数", http_status=400)


def currency(value):
    code = str(value).upper()
    if code not in ("CNY", "EUR", "SGD", "USD", "GBP", "AUD", "CAD", "HKD"):
        raise ApiError("currency 暂不支持该币种", http_status=400)
    return code


def linked_contract(db, key, student_id, code=None):
    if key is None:
        return
    contract = db.get(StudentServiceContract, key)
    if not contract or contract.student_id != student_id or (code and contract.currency != code):
        raise ApiError("contract_id 需属于当前学生并使用相同币种", http_status=400)


def encode(value):
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value):
        return json.dumps(value, ensure_ascii=False)
    raise ApiError("deliverables 需为文本或非空字符串组成的数组", http_status=400)


def decode(value):
    if not value:
        return []
    try:
        parsed = json.loads(value)
        if isinstance(parsed, list) and all(isinstance(v, str) for v in parsed):
            return parsed
    except ValueError:
        pass
    return [value]


def totals(contracts, charges):
    groups = {}
    def bucket(row):
        return groups.setdefault(row.currency, dict.fromkeys(
            ("contract", "included", "extra", "third_party", "standalone", "paid", "unpaid", "refunded"), Decimal("0.00")))
    for c in contracts:
        if c.status == "cancelled":
            continue
        group = bucket(c)
        group["contract"] += c.final_amount
        if c.payment_status == "partial":
            group["partial_unknown"] = True
        elif c.payment_status in ("paid", "unpaid", "refunded"):
            group[c.payment_status] += c.final_amount
    for c in charges:
        if c.status == "cancelled":
            continue
        group = bucket(c)
        if c.charge_type == "service" and c.contract_id:
            group["included"] += c.amount
            continue
        group[c.charge_type if c.charge_type in ("extra", "third_party") else "standalone"] += c.amount
        group["paid" if c.status == "paid" else "unpaid"] += c.amount
    for group in groups.values():
        if group.get("partial_unknown"):
            group["paid"] = group["unpaid"] = None
        for k,v in group.items():
            if isinstance(v, Decimal):
                group[k] = format(v, ".2f")
    return groups
