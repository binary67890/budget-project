"""출력 포맷 계층: 외부 라이브러리 없이 콘솔 테이블/금액/메시지를 만든다.

한글처럼 화면에서 2칸을 차지하는 문자(East Asian Wide)를 고려해 열을 정렬한다.
"""

from __future__ import annotations

import sys
import unicodedata
from typing import Final, Iterable, Literal, Sequence

from .models import Budget, MonthlySummary, RecurringRule, Transaction

Align = Literal["<", ">"]

BUDGET_WARN_RATE: Final = 80.0  # 사용률 80% 이상이면 주의 문구
MEMO_WIDTH: Final = 30


def char_width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def display_width(text: str) -> int:
    return sum(char_width(ch) for ch in text)


def truncate(text: str, width: int) -> str:
    if display_width(text) <= width:
        return text
    out: list[str] = []
    used = 0
    for ch in text:
        w = char_width(ch)
        if used + w > width - 1:
            break
        out.append(ch)
        used += w
    return "".join(out) + "…"


def pad(text: str, width: int, align: Align = "<") -> str:
    gap = " " * max(0, width - display_width(text))
    return text + gap if align == "<" else gap + text


def render_table(headers: Sequence[str], rows: Sequence[Sequence[str]], aligns: Sequence[Align]) -> str:
    widths = [display_width(h) for h in headers]
    for row in rows:
        widths = [max(w, display_width(cell)) for w, cell in zip(widths, row)]

    def line(cells: Sequence[str]) -> str:
        return " | ".join(pad(c, w, a) for c, w, a in zip(cells, widths, aligns)).rstrip()

    sep = "-+-".join("-" * w for w in widths)
    return "\n".join([line(headers), sep, *(line(r) for r in rows)])


def money(amount: int) -> str:
    return f"{amount:,}원"


def format_transactions(transactions: Sequence[Transaction]) -> str:
    headers = ("ID", "날짜", "타입", "카테고리", "금액", "메모", "태그")
    aligns: tuple[Align, ...] = ("<", "<", "<", "<", ">", "<", "<")
    rows = [
        (
            tx.id,
            tx.date,
            tx.type,
            tx.category,
            f"{tx.amount:,}",
            truncate(tx.memo, MEMO_WIDTH),
            ",".join(tx.tags),
        )
        for tx in transactions
    ]
    return render_table(headers, rows, aligns)


def format_transaction_detail(tx: Transaction) -> str:
    tags = ",".join(tx.tags) or "-"
    return (
        f"{tx.id} | {tx.date} | {tx.type} | {tx.category} | {money(tx.amount)} | "
        f"메모: {tx.memo or '-'} | 태그: {tags}"
    )


def budget_lines(budget: int, expense: int) -> list[str]:
    """예산 사용률 + 초과/주의 문구."""
    rate = expense / budget * 100
    lines = [f"예산: {money(budget)} (사용률 {rate:.1f}%, 남은 예산 {money(max(0, budget - expense))})"]
    if expense > budget:
        lines.append(f"[경고] 예산을 {money(expense - budget)} 초과했습니다! 지출을 점검하세요.")
    elif rate >= BUDGET_WARN_RATE:
        lines.append(f"[주의] 예산의 {rate:.1f}%를 사용했습니다.")
    return lines


def format_summary(summary: MonthlySummary, top: int) -> str:
    lines = [f"[{summary.month} 월별 요약]"]
    if not summary.has_data:
        lines.append(f"[데이터 없음] {summary.month}에 등록된 거래가 없습니다.")
        if summary.budget:
            lines.extend(budget_lines(summary.budget, 0))
        return "\n".join(lines)

    labels = ("총 수입", "총 지출", "잔액")
    values = (money(summary.income), money(summary.expense), money(summary.balance))
    label_w = max(display_width(x) for x in labels)
    value_w = max(display_width(x) for x in values)
    for label, value in zip(labels, values):
        lines.append(f"{pad(label, label_w)} : {pad(value, value_w, '>')}")
    lines.append(f"거래 건수: {summary.count}건")
    if summary.budget:
        lines.extend(budget_lines(summary.budget, summary.expense))
    else:
        lines.append("예산: 미설정 (budget set -month YYYY-MM -amount 금액)")

    lines.append("")
    lines.append(f"지출 TOP {top}")
    if not summary.top_categories:
        lines.append("  (지출 내역 없음)")
    else:
        name_w = max(display_width(n) for n, _ in summary.top_categories)
        amt_w = max(display_width(money(a)) for _, a in summary.top_categories)
        for rank, (name, amount) in enumerate(summary.top_categories, 1):
            share = amount / summary.expense * 100 if summary.expense else 0.0
            lines.append(f"{rank}) {pad(name, name_w)}  {pad(money(amount), amt_w, '>')}  ({share:.1f}%)")
    return "\n".join(lines)


def format_budgets(items: Iterable[tuple[Budget, int]]) -> str:
    headers = ("월", "예산", "지출", "사용률", "상태")
    aligns: tuple[Align, ...] = ("<", ">", ">", ">", "<")
    rows = []
    for budget, expense in items:
        rate = expense / budget.amount * 100
        status = "초과" if expense > budget.amount else ("주의" if rate >= BUDGET_WARN_RATE else "정상")
        rows.append((budget.month, money(budget.amount), money(expense), f"{rate:.1f}%", status))
    return render_table(headers, rows, aligns)


def format_rules(rules: Sequence[RecurringRule]) -> str:
    headers = ("ID", "매월", "타입", "카테고리", "금액", "메모", "태그")
    aligns: tuple[Align, ...] = ("<", ">", "<", "<", ">", "<", "<")
    rows = [
        (r.id, f"{r.day}일", r.type, r.category, f"{r.amount:,}", truncate(r.memo, MEMO_WIDTH), ",".join(r.tags))
        for r in rules
    ]
    return render_table(headers, rows, aligns)


def print_error(message: str, hint: str | None = None) -> None:
    print(f"[오류] {message}", file=sys.stderr)
    if hint:
        print(f"[힌트] {hint}", file=sys.stderr)


def print_notice(message: str) -> None:
    print(f"[안내] {message}", file=sys.stderr)
