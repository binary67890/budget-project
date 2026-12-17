"""모델 계층: 데이터 구조(dataclass)와 입력 검증.

검증 함수(parse_*)는 사용자 입력 문자열을 받아 정규화된 값을 돌려주거나
ValidationError(원인 + 힌트)를 던진다. CLI, CSV import, 저장 파일 로드가
모두 같은 함수를 사용하므로 검증 규칙이 한 곳에 모인다.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Final, Iterable, Literal, Mapping

from .errors import ValidationError

TxType = Literal["income", "expense"]
TX_TYPES: Final[tuple[TxType, ...]] = ("income", "expense")
_TYPE_ALIASES: Final[dict[str, TxType]] = {
    "income": "income",
    "i": "income",
    "수입": "income",
    "expense": "expense",
    "e": "expense",
    "지출": "expense",
}

DEFAULT_CATEGORIES: Final[tuple[str, ...]] = ("food", "transport", "rent", "shopping", "salary", "etc")

MAX_AMOUNT: Final = 10**12
MAX_MEMO_LENGTH: Final = 200
MAX_CATEGORY_LENGTH: Final = 30

_DATE_RE: Final = re.compile(r"\d{4}-\d{2}-\d{2}")
_MONTH_RE: Final = re.compile(r"\d{4}-\d{2}")
_INT_RE: Final = re.compile(r"[+-]?\d+")
_TX_ID_RE: Final = re.compile(r"(?:TX-?)?(\d+)", re.IGNORECASE)
_RULE_ID_RE: Final = re.compile(r"(?:RC-?)?(\d+)", re.IGNORECASE)


# ---------------------------------------------------------------------------
# 검증/정규화 함수
# ---------------------------------------------------------------------------


def parse_date(raw: str) -> str:
    """'YYYY-MM-DD' 형식이며 실제로 존재하는 날짜인지 검사한다."""
    value = str(raw).strip()
    if _DATE_RE.fullmatch(value):
        try:
            datetime.strptime(value, "%Y-%m-%d")
            return value
        except ValueError:
            pass
    raise ValidationError(f"날짜 형식이 올바르지 않습니다 (YYYY-MM-DD): {raw!r}", "예: 2024-01-15")


def parse_month(raw: str) -> str:
    """'YYYY-MM' 형식의 월을 검사한다."""
    value = str(raw).strip()
    if _MONTH_RE.fullmatch(value) and 1 <= int(value[5:7]) <= 12:
        return value
    raise ValidationError(f"월 형식이 올바르지 않습니다 (YYYY-MM): {raw!r}", "예: 2024-01")


def parse_type(raw: str) -> TxType:
    """income/expense (별칭: i/e, 수입/지출)."""
    value = str(raw).strip().lower()
    if value in _TYPE_ALIASES:
        return _TYPE_ALIASES[value]
    raise ValidationError(
        f"허용되지 않은 타입입니다: {raw!r}",
        "income(수입) 또는 expense(지출) 중 하나를 입력하세요.",
    )


def parse_amount(raw: str | int) -> int:
    """양의 정수 금액. '15,000', '15000원' 형태도 허용한다."""
    if isinstance(raw, bool):
        raise ValidationError(f"금액이 올바르지 않습니다: {raw!r}", "예: 15000")
    if isinstance(raw, int):
        value = raw
    else:
        text = str(raw).strip().replace(",", "").replace("_", "")
        if text.endswith("원"):
            text = text[:-1].strip()
        if not _INT_RE.fullmatch(text):
            raise ValidationError(
                f"금액은 양의 정수로 입력하세요: {raw!r}",
                "예: 15000 (쉼표 허용: 15,000 / 소수점 불가)",
            )
        value = int(text)
    if value <= 0:
        raise ValidationError(
            f"금액은 0보다 커야 합니다: {raw!r}",
            "양수로 입력하세요. 수입/지출 구분은 타입(income/expense)으로 합니다.",
        )
    if value > MAX_AMOUNT:
        raise ValidationError(f"금액이 너무 큽니다: {raw!r}", f"{MAX_AMOUNT:,} 이하로 입력하세요.")
    return value


def normalize_category(raw: str) -> str:
    """카테고리 이름: 앞뒤 공백 제거 + 소문자. 쉼표/줄바꿈 불가."""
    name = str(raw).strip().lower()
    if not name:
        raise ValidationError("카테고리를 입력하세요.", "예: food")
    if len(name) > MAX_CATEGORY_LENGTH or any(ch in name for ch in ",\r\n\t"):
        raise ValidationError(
            f"카테고리 이름이 올바르지 않습니다: {raw!r}",
            f"쉼표/줄바꿈 없이 {MAX_CATEGORY_LENGTH}자 이내로 입력하세요.",
        )
    return name


def parse_memo(raw: str | None) -> str:
    """메모(선택). 줄바꿈은 공백으로 바꾸고 길이를 제한한다."""
    value = " ".join(str(raw or "").splitlines()).strip()
    if len(value) > MAX_MEMO_LENGTH:
        raise ValidationError(
            f"메모가 너무 깁니다 ({len(value)}자).", f"{MAX_MEMO_LENGTH}자 이내로 입력하세요."
        )
    return value


def parse_tags(raw: str | Iterable[str] | None) -> tuple[str, ...]:
    """쉼표 구분 문자열(또는 문자열 목록)을 태그 튜플로. 중복/빈 값 제거, '#' 접두사 제거."""
    if raw is None:
        return ()
    parts: Iterable[str] = raw.split(",") if isinstance(raw, str) else (str(p) for p in raw)
    seen: dict[str, None] = {}
    for part in parts:
        tag = part.strip().lstrip("#").strip()
        if tag and tag.casefold() not in {t.casefold() for t in seen}:
            seen[tag] = None
    return tuple(seen)


def format_tx_id(seq: int) -> str:
    return f"TX-{seq:06d}"


def parse_tx_id(raw: str) -> str:
    """'TX-000012', 'tx-12', '12' 모두 'TX-000012'로 정규화한다."""
    m = _TX_ID_RE.fullmatch(str(raw).strip())
    if not m:
        raise ValidationError(f"거래 id 형식이 올바르지 않습니다: {raw!r}", "예: TX-000012 (또는 숫자만 12)")
    return format_tx_id(int(m.group(1)))


def format_rule_id(seq: int) -> str:
    return f"RC-{seq:04d}"


def parse_rule_id(raw: str) -> str:
    m = _RULE_ID_RE.fullmatch(str(raw).strip())
    if not m:
        raise ValidationError(f"반복 규칙 id 형식이 올바르지 않습니다: {raw!r}", "예: RC-0001 (또는 숫자만 1)")
    return format_rule_id(int(m.group(1)))


def parse_day(raw: str | int) -> int:
    """반복 내역의 일(1~31). 해당 월에 없는 날짜는 말일로 맞춘다."""
    text = str(raw).strip()
    if _INT_RE.fullmatch(text) and 1 <= int(text) <= 31:
        return int(text)
    raise ValidationError(f"일(day)은 1~31 사이의 정수여야 합니다: {raw!r}", "예: 25 (31을 넣으면 매월 말일)")


def id_seq(identifier: str) -> int:
    """'TX-000012' -> 12. 형식이 다르면 0."""
    digits = identifier.rsplit("-", 1)[-1]
    return int(digits) if digits.isdigit() else 0


# ---------------------------------------------------------------------------
# 데이터 구조
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Transaction:
    """거래 내역 1건."""

    id: str
    type: TxType
    date: str  # YYYY-MM-DD
    amount: int  # 항상 양수
    category: str
    memo: str = ""
    tags: tuple[str, ...] = ()
    recurring_id: str | None = None  # 반복 규칙으로 생성된 경우 규칙 id

    @property
    def month(self) -> str:
        return self.date[:7]

    @property
    def seq(self) -> int:
        return id_seq(self.id)

    def sort_key(self) -> tuple[str, int]:
        """최신순 정렬 기준: 날짜, 같은 날짜면 나중에 등록된 것(id 순번)."""
        return (self.date, self.seq)

    def with_changes(self, **changes: Any) -> Transaction:
        return replace(self, **changes)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "type": self.type,
            "date": self.date,
            "amount": self.amount,
            "category": self.category,
            "memo": self.memo,
            "tags": list(self.tags),
        }
        if self.recurring_id:
            data["recurring_id"] = self.recurring_id
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Transaction:
        """저장 파일의 레코드를 검증하며 복원한다. 잘못된 레코드면 ValidationError/KeyError."""
        recurring = data.get("recurring_id")
        return cls(
            id=parse_tx_id(str(data["id"])),
            type=parse_type(data["type"]),
            date=parse_date(data["date"]),
            amount=parse_amount(data["amount"]),
            category=normalize_category(data["category"]),
            memo=parse_memo(data.get("memo")),
            tags=parse_tags(data.get("tags")),
            recurring_id=parse_rule_id(recurring) if recurring else None,
        )


@dataclass(frozen=True, slots=True)
class Budget:
    """월 예산."""

    month: str  # YYYY-MM
    amount: int

    def to_dict(self) -> dict[str, Any]:
        return {"month": self.month, "amount": self.amount}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Budget:
        return cls(month=parse_month(data["month"]), amount=parse_amount(data["amount"]))


@dataclass(frozen=True, slots=True)
class RecurringRule:
    """매월 반복되는 거래 규칙(월급, 월세 등)."""

    id: str
    day: int
    type: TxType
    category: str
    amount: int
    memo: str = ""
    tags: tuple[str, ...] = ()

    def date_in(self, month: str) -> str:
        """해당 월의 실제 날짜. 31일 규칙은 2월이면 28/29일이 된다."""
        year, mon = int(month[:4]), int(month[5:7])
        last_day = calendar.monthrange(year, mon)[1]
        return f"{month}-{min(self.day, last_day):02d}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "day": self.day,
            "type": self.type,
            "category": self.category,
            "amount": self.amount,
            "memo": self.memo,
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RecurringRule:
        return cls(
            id=parse_rule_id(str(data["id"])),
            day=parse_day(data["day"]),
            type=parse_type(data["type"]),
            category=normalize_category(data["category"]),
            amount=parse_amount(data["amount"]),
            memo=parse_memo(data.get("memo")),
            tags=parse_tags(data.get("tags")),
        )


@dataclass(frozen=True, slots=True)
class TransactionFilter:
    """search/export 조건. 지정하지 않은 조건(None)은 검사하지 않는다."""

    date_from: str | None = None
    date_to: str | None = None
    month: str | None = None
    category: str | None = None
    type: TxType | None = None
    query: str | None = None
    tag: str | None = None

    @classmethod
    def from_raw(
        cls,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        month: str | None = None,
        category: str | None = None,
        type: str | None = None,
        query: str | None = None,
        tag: str | None = None,
    ) -> TransactionFilter:
        """CLI 문자열 인자를 검증해 필터를 만든다. 빈 문자열은 '조건 없음'."""
        flt = cls(
            date_from=parse_date(date_from) if date_from else None,
            date_to=parse_date(date_to) if date_to else None,
            month=parse_month(month) if month else None,
            category=normalize_category(category) if category else None,
            type=parse_type(type) if type else None,
            query=query.strip() or None if query else None,
            tag=tag.strip().lstrip("#").strip() or None if tag else None,
        )
        if flt.date_from and flt.date_to and flt.date_from > flt.date_to:
            raise ValidationError(
                f"시작일({flt.date_from})이 종료일({flt.date_to})보다 늦습니다.",
                "예: -from 2024-01-01 -to 2024-01-31",
            )
        return flt

    @property
    def has_period(self) -> bool:
        return bool(self.month or self.date_from or self.date_to)

    def matches(self, tx: Transaction) -> bool:
        if self.type and tx.type != self.type:
            return False
        if self.category and tx.category != self.category:
            return False
        if self.month and tx.month != self.month:
            return False
        if self.date_from and tx.date < self.date_from:
            return False
        if self.date_to and tx.date > self.date_to:
            return False
        if self.query and self.query.casefold() not in tx.memo.casefold():
            return False
        if self.tag and self.tag.casefold() not in {t.casefold() for t in tx.tags}:
            return False
        return True


@dataclass(frozen=True, slots=True)
class MonthlySummary:
    """월별 요약 결과."""

    month: str
    income: int
    expense: int
    count: int
    top_categories: tuple[tuple[str, int], ...]
    budget: int | None = None

    @property
    def balance(self) -> int:
        return self.income - self.expense

    @property
    def has_data(self) -> bool:
        return self.count > 0

    @property
    def usage_rate(self) -> float | None:
        """예산 대비 지출 비율(%). 예산 미설정이면 None."""
        if not self.budget:
            return None
        return self.expense / self.budget * 100

    @property
    def over_amount(self) -> int:
        return max(0, self.expense - self.budget) if self.budget else 0

