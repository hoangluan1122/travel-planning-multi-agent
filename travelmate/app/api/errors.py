"""Form errors (HTTP 422) in Vietnamese, for the people filling in the forms.

Pydantic writes "budget_vnd: Input should be greater than 0". This handler keeps FastAPI's
`detail` list (loc, type, msg) so API clients still see which field failed, but each `msg` is a
Vietnamese sentence that names the field ("Ngân sách phải lớn hơn 0."), so the page can show the
messages as they are.
"""

# Lỗi nhập liệu (422) viết bằng tiếng Việt, có tên trường dễ hiểu; vẫn giữ cấu trúc detail của FastAPI.

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

FIELDS = {
    "destination": "Điểm đến", "start_date": "Ngày đi", "end_date": "Ngày về", "travelers": "Số người",
    "budget_vnd": "Ngân sách", "travel_style": "Mức chi tiêu", "interests": "Sở thích", "notes": "Ghi chú",
    "email": "Email", "password": "Mật khẩu", "new_password": "Mật khẩu mới", "name": "Tên",
    "message": "Nội dung", "rating": "Số sao", "text": "Nội dung đánh giá", "title": "Tên chuyến đi",
    "reason": "Lý do", "role": "Quyền", "keyword": "Từ khoá", "category": "Loại địa điểm", "limit": "Số kết quả",
    "token": "Mã", "home_city": "Thành phố", "radius_m": "Bán kính",
}
# The models' own English rules, said in Vietnamese.
RULES = {
    "Destination must not be blank": "Điểm đến không được để trống.",
    "Start date must not be in the past": "Ngày đi không được ở trong quá khứ.",
    "Trip must last 1 to 14 days": "Chuyến đi phải dài từ 1 đến 14 ngày, và ngày về không được trước ngày đi.",
    "Destination must contain at least two characters": "Điểm đến cần ít nhất 2 ký tự.",
}


def field_name(loc):
    """The Vietnamese label of the last named part of loc, or the raw name if there is no label."""
    names = [part for part in loc if isinstance(part, str) and part not in {"body", "query", "path"}]
    return FIELDS.get(names[-1], names[-1]) if names else "Thông tin"


def vietnamese(error):
    """One pydantic error as a Vietnamese sentence."""
    kind, ctx, field = error.get("type", ""), error.get("ctx") or {}, field_name(error.get("loc", ()))
    if kind == "value_error":
        raw = str(error.get("msg", "")).removeprefix("Value error, ")
        return RULES.get(raw, raw if not raw.isascii() else f"{field} chưa hợp lệ.")
    if kind == "missing":
        return f"Thiếu {field.lower() if field != 'Email' else field}."
    if kind in {"greater_than", "greater_than_equal", "less_than", "less_than_equal"}:
        word = {"greater_than": "lớn hơn", "greater_than_equal": "ít nhất là", "less_than": "nhỏ hơn",
                "less_than_equal": "không quá"}[kind]
        limit = next(iter(ctx.values()), "")
        return f"{field} phải {word} {limit}."
    if kind == "string_too_short":
        return f"{field} cần ít nhất {ctx.get('min_length')} ký tự." if ctx.get("min_length", 1) > 1 else (
            f"{field} không được để trống.")
    if kind == "string_too_long":
        return f"{field} dài tối đa {ctx.get('max_length')} ký tự."
    if kind in {"too_long", "too_short"}:
        return f"{field} có số mục chưa hợp lệ."
    if kind.startswith("date") or kind.startswith("datetime"):
        return f"{field} không phải ngày hợp lệ."
    if kind in {"int_parsing", "int_type", "float_parsing", "decimal_parsing", "int_from_float", "decimal_type"}:
        return f"{field} phải là số."
    if kind == "literal_error" or kind == "enum":
        return f"{field} không nằm trong các lựa chọn cho phép."
    if kind == "json_invalid":
        return "Dữ liệu gửi lên không đúng định dạng."
    return f"{field} chưa hợp lệ."


async def validation_error(request: Request, exc: RequestValidationError):
    detail = [{"loc": list(e.get("loc", ())), "type": e.get("type"), "msg": vietnamese(e)} for e in exc.errors()]
    return JSONResponse({"detail": detail}, status_code=422)
