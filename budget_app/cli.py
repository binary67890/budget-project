"""CLI 계층: 명령행 인자 파싱, 대화형 입력, 결과 출력.

- 옵션 표기는 '-' 하나로 통일한다 (예: -help, -limit, -from).
  호환을 위해 '--limit' 처럼 입력해도 '-limit' 으로 바꿔 처리한다.
- 핸들러는 (App, Namespace) -> 종료코드 형태이며, 로그/시간 측정은 데코레이터로 분리했다.
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import re
import sys
from dataclasses import dataclass
from datetime import date as _date
from pathlib import Path
from typing import Callable, NoReturn, Sequence, TypeVar

from . import __version__
from .decorators import handle_errors, log_execution, timed
from .errors import EXIT_OK, EXIT_USAGE, BudgetAppError, ConflictError, ValidationError
from .formatters import (
    budget_lines,
    format_budgets,
    format_rules,
    format_summary,
    format_transaction_detail,
    format_transactions,
    money,
    print_error,
    print_notice,
)
from .models import (
    TransactionFilter,
    normalize_category,
    parse_amount,
    parse_date,
    parse_day,
    parse_memo,
    parse_tags,
    parse_type,
)
from .services import (
    CSV_COLUMNS,
    BackupService,
    BudgetService,
    CategoryService,
    CsvService,
    RecurringService,
    TransactionService,
)
from .storage import InitReport, Storage

T = TypeVar("T")

PROG = "python -m budget_app"
DEFAULT_DATA_DIR = "./data"
ENV_DATA_DIR = "BUDGET_APP_DATA_DIR"
DEFAULT_LIST_LIMIT = 20
DEFAULT_TOP = 5

logger = logging.getLogger("budget_app")


# ---------------------------------------------------------------------------
# 애플리케이션 조립
# ---------------------------------------------------------------------------


@dataclass
class App:
    """저장소와 서비스를 묶은 실행 컨텍스트(간단한 의존성 주입)."""

    storage: Storage
    categories: CategoryService
    transactions: TransactionService
    budgets: BudgetService
    csv: CsvService
    recurring: RecurringService
    backups: BackupService

    @classmethod
    def open(cls, data_dir: Path) -> tuple[App, InitReport]:
        storage, report = Storage.open(data_dir)
        categories = CategoryService(storage.categories, storage.transactions, storage.recurring)
        transactions = TransactionService(storage.transactions, categories)
        app = cls(
            storage=storage,
            categories=categories,
            transactions=transactions,
            budgets=BudgetService(storage.budgets, storage.transactions),
            csv=CsvService(transactions, categories),
            recurring=RecurringService(storage.recurring, transactions, categories),
            backups=BackupService(storage),
        )
        return app, report


# ---------------------------------------------------------------------------
# 대화형 입력 도우미
# ---------------------------------------------------------------------------


def _read(label: str) -> str:
    try:
        return input(label)
    except EOFError:
        print(file=sys.stderr)
        raise BudgetAppError(
            "입력이 중단되었습니다(EOF).",
            "대화형 입력이 필요한 명령입니다. 터미널에서 직접 실행하거나 옵션으로 값을 지정하세요.",
        ) from None


def ask(label: str, parse: Callable[[str], T], *, default: str | None = None) -> T:
    """검증에 통과할 때까지 다시 입력받는다."""
    while True:
        raw = _read(label).strip()
        if raw == "" and default is not None:
            raw = default
        try:
            return parse(raw)
        except ValidationError as exc:
            print_error(exc.message, exc.hint)


def confirm(label: str) -> bool:
    return _read(label).strip().lower() in ("y", "yes", "ㅛ", "예", "네")


def ask_category(app: App) -> str:
    """등록된 카테고리를 입력받는다. 없는 이름이면 안내 후 재입력 또는 즉석 등록."""
    names = app.categories.list()
    if not names:
        raise BudgetAppError(
            "등록된 카테고리가 없어 거래를 추가할 수 없습니다.",
            "먼저 'python -m budget_app category add' 로 카테고리를 등록하세요.",
        )
    print(f"  (등록된 카테고리: {', '.join(names)})")
    while True:
        name = ask("카테고리: ", normalize_category)
        if name in names:
            return name
        print_error(f"등록되지 않은 카테고리입니다: {name}", f"다음 중에서 입력하세요: {', '.join(names)}")
        if confirm(f"'{name}' 을(를) 새 카테고리로 등록할까요? (y/N): "):
            app.categories.add(name)
            print(f"[저장 완료] category={name}")
            return name


def warn_budget(app: App, month: str) -> None:
    """지출 추가 후 해당 월 예산을 넘었거나 80% 이상이면 알려준다."""
    budget = app.budgets.get(month)
    if budget is None:
        return
    lines = budget_lines(budget.amount, app.budgets.monthly_expense(month))
    if len(lines) > 1:  # 경고/주의 문구가 붙은 경우만
        print(f"[{month}] " + lines[0])
        print(lines[1])


# ---------------------------------------------------------------------------
# 명령 핸들러
# ---------------------------------------------------------------------------


@log_execution
@timed
def cmd_add(app: App, args: argparse.Namespace) -> int:
    """옵션이 하나도 없으면 전체 대화형, 일부만 있으면 빠진 필수 항목만 물어본다."""
    opts = (args.date, args.type, args.category, args.amount, args.memo, args.tags)
    interactive = all(v is None for v in opts)
    today = _date.today().isoformat()

    date = parse_date(args.date) if args.date is not None else ask(
        f"날짜(YYYY-MM-DD, 엔터={today}): ", parse_date, default=today
    )
    tx_type = parse_type(args.type) if args.type is not None else ask("타입(income/expense): ", parse_type)
    category = app.categories.require(args.category) if args.category is not None else ask_category(app)
    amount = parse_amount(args.amount) if args.amount is not None else ask("금액(양수): ", parse_amount)
    if args.memo is not None:
        memo = parse_memo(args.memo)
    else:
        memo = ask("메모(선택): ", parse_memo, default="") if interactive else ""
    if args.tags is not None:
        tags = parse_tags(args.tags)
    else:
        tags = ask("태그(쉼표로 구분, 없으면 엔터): ", parse_tags, default="") if interactive else ()

    tx = app.transactions.create(date=date, type=tx_type, category=category, amount=amount, memo=memo, tags=tags)
    print(f"[저장 완료] id={tx.id}")
    if tx.type == "expense":
        warn_budget(app, tx.month)
    return EXIT_OK


@log_execution
@timed
def cmd_list(app: App, args: argparse.Namespace) -> int:
    txs = app.transactions.recent(args.limit)
    if not txs:
        print("[데이터 없음] 저장된 거래가 없습니다. 'add' 명령으로 추가하세요.")
        return EXIT_OK
    print(format_transactions(txs))
    print(f"(최신순 {len(txs)}건 표시, -limit 으로 개수 조절)")
    return EXIT_OK


def _filter_from_args(args: argparse.Namespace) -> TransactionFilter:
    return TransactionFilter.from_raw(
        date_from=args.date_from,
        date_to=args.date_to,
        month=getattr(args, "month", None),
        category=args.category,
        type=args.type,
        query=getattr(args, "query", None),
        tag=getattr(args, "tag", None),
    )


@log_execution
@timed
def cmd_search(app: App, args: argparse.Namespace) -> int:
    flt = _filter_from_args(args)
    txs = app.transactions.search(flt, args.limit)
    if not txs:
        print("[검색 결과 없음] 조건에 맞는 거래가 없습니다.")
        return EXIT_OK
    print(format_transactions(txs))
    print(f"(검색 결과 {len(txs)}건, 최신순)")
    return EXIT_OK


@log_execution
@timed
def cmd_summary(app: App, args: argparse.Namespace) -> int:
    month = args.month or _date.today().strftime("%Y-%m")
    summary = app.budgets.summarize(month, args.top)
    print(format_summary(summary, args.top))
    return EXIT_OK


@log_execution
@timed
def cmd_update(app: App, args: argparse.Namespace) -> int:
    fields = ("date", "type", "category", "amount", "memo", "tags")
    changes = {f: getattr(args, f) for f in fields if getattr(args, f) is not None}
    old, new = app.transactions.update(args.id, changes)
    print(f"[수정 완료] id={new.id}")
    print(f"  이전: {format_transaction_detail(old)}")
    print(f"  이후: {format_transaction_detail(new)}")
    if new.type == "expense":
        warn_budget(app, new.month)
    return EXIT_OK


@log_execution
@timed
def cmd_delete(app: App, args: argparse.Namespace) -> int:
    tx = app.transactions.delete(args.id)
    print(f"[삭제 완료] id={tx.id}")
    print(f"  {format_transaction_detail(tx)}")
    return EXIT_OK


@log_execution
@timed
def cmd_budget_set(app: App, args: argparse.Namespace) -> int:
    budget, previous = app.budgets.set(args.month, args.amount)
    print(f"[저장 완료] {budget.month} 예산 {money(budget.amount)}")
    if previous is not None:
        print(f"  (이전 예산 {money(previous.amount)} 을 교체했습니다)")
    warn_budget(app, budget.month)
    return EXIT_OK


@log_execution
@timed
def cmd_budget_get(app: App, args: argparse.Namespace) -> int:
    month = args.month or _date.today().strftime("%Y-%m")
    budget = app.budgets.get(month)
    if budget is None:
        print(f"[데이터 없음] {month} 예산이 설정되어 있지 않습니다. (budget set -month {month} -amount 금액)")
        return EXIT_OK
    print(f"[{budget.month}]")
    for line in budget_lines(budget.amount, app.budgets.monthly_expense(budget.month)):
        print(line)
    return EXIT_OK


@log_execution
@timed
def cmd_budget_list(app: App, args: argparse.Namespace) -> int:
    items = app.budgets.list_with_usage()
    if not items:
        print("[데이터 없음] 설정된 예산이 없습니다.")
        return EXIT_OK
    print(format_budgets(items))
    return EXIT_OK


@log_execution
@timed
def cmd_budget_remove(app: App, args: argparse.Namespace) -> int:
    removed = app.budgets.remove(args.month)
    print(f"[삭제 완료] {removed.month} 예산 ({money(removed.amount)})")
    return EXIT_OK


@log_execution
@timed
def cmd_category_add(app: App, args: argparse.Namespace) -> int:
    name = args.name if args.name is not None else ask("카테고리명: ", normalize_category)
    added = app.categories.add(name)
    print(f"[저장 완료] category={added}")
    return EXIT_OK


@log_execution
@timed
def cmd_category_list(app: App, args: argparse.Namespace) -> int:
    names = app.categories.list()
    if not names:
        print("[데이터 없음] 등록된 카테고리가 없습니다. 'category add' 로 등록하세요.")
        return EXIT_OK
    usage = app.categories.usage()
    for name in names:
        print(f"- {name} ({usage.get(name, 0)}건)")
    return EXIT_OK


@log_execution
@timed
def cmd_category_remove(app: App, args: argparse.Namespace) -> int:
    interactive = args.name is None
    name = args.name if not interactive else ask("삭제할 카테고리명: ", normalize_category)
    try:
        removed, replacement, moved_tx, moved_rules = app.categories.remove(name, args.replace)
    except ConflictError as exc:
        if not interactive or args.replace:
            raise
        # 대화형: 사용 중이면 그 자리에서 대체 카테고리를 고르게 한다(Enter = 취소)
        print_error(exc.message, exc.hint)
        target = _read("대체 카테고리(엔터=취소): ").strip()
        if not target:
            print("[취소] 삭제하지 않았습니다.")
            return EXIT_OK
        removed, replacement, moved_tx, moved_rules = app.categories.remove(name, target)
    print(f"[삭제 완료] category={removed}")
    if replacement:
        print(f"  거래 {moved_tx}건, 반복 규칙 {moved_rules}건을 '{replacement}' 로 옮겼습니다.")
    return EXIT_OK


@log_execution
@timed
def cmd_import(app: App, args: argparse.Namespace) -> int:
    result = app.csv.import_csv(Path(args.src), create_categories=args.create_categories)
    if result.created_categories:
        print(f"[카테고리 추가] {', '.join(result.created_categories)}")
    print(f"[완료] imported={result.imported}, skipped={result.skipped}")
    if result.first_id:
        print(f"  생성된 id: {result.first_id} ~ {result.last_id}")
    if result.errors:
        shown = result.errors[:10]
        print("[건너뛴 행]", file=sys.stderr)
        for err in shown:
            print(f"  - {err}", file=sys.stderr)
        if len(result.errors) > len(shown):
            print(f"  ... 외 {len(result.errors) - len(shown)}건", file=sys.stderr)
        if any("카테고리" in e for e in result.errors) and not args.create_categories:
            print("[힌트] 없는 카테고리를 자동 등록하려면 -create-categories 옵션을 사용하세요.", file=sys.stderr)
    return EXIT_OK


@log_execution
@timed
def cmd_export(app: App, args: argparse.Namespace) -> int:
    flt = _filter_from_args(args)
    out = Path(args.out)
    count = app.csv.export_csv(out, flt, overwrite=args.force)
    print(f"[완료] {out} ({count} records)")
    return EXIT_OK


@log_execution
@timed
def cmd_backup(app: App, args: argparse.Namespace) -> int:
    if args.list:
        backups = app.backups.list()
        if not backups:
            print("[데이터 없음] 백업이 없습니다.")
        for path in backups:
            print(f"- {path}")
        return EXIT_OK
    dest, copied = app.backups.create()
    print(f"[백업 완료] {dest}")
    print(f"  파일: {', '.join(copied)}")
    return EXIT_OK


@log_execution
@timed
def cmd_recurring_add(app: App, args: argparse.Namespace) -> int:
    opts = (args.day, args.type, args.category, args.amount, args.memo, args.tags)
    interactive = all(v is None for v in opts)
    day = parse_day(args.day) if args.day is not None else ask("매월 며칠(1~31, 말일보다 크면 말일): ", parse_day)
    tx_type = parse_type(args.type) if args.type is not None else ask("타입(income/expense): ", parse_type)
    category = app.categories.require(args.category) if args.category is not None else ask_category(app)
    amount = parse_amount(args.amount) if args.amount is not None else ask("금액(양수): ", parse_amount)
    if args.memo is not None:
        memo = parse_memo(args.memo)
    else:
        memo = ask("메모(선택): ", parse_memo, default="") if interactive else ""
    if args.tags is not None:
        tags = parse_tags(args.tags)
    else:
        tags = ask("태그(쉼표로 구분, 없으면 엔터): ", parse_tags, default="") if interactive else ()
    rule = app.recurring.add(day=day, type=tx_type, category=category, amount=amount, memo=memo, tags=tags)
    print(f"[저장 완료] 반복 규칙 id={rule.id} (매월 {rule.day}일 {rule.type} {rule.category} {money(rule.amount)})")
    return EXIT_OK


@log_execution
@timed
def cmd_recurring_list(app: App, args: argparse.Namespace) -> int:
    rules = app.recurring.list()
    if not rules:
        print("[데이터 없음] 등록된 반복 규칙이 없습니다. 'recurring add' 로 등록하세요.")
        return EXIT_OK
    print(format_rules(rules))
    return EXIT_OK


@log_execution
@timed
def cmd_recurring_remove(app: App, args: argparse.Namespace) -> int:
    rule = app.recurring.remove(args.id)
    print(f"[삭제 완료] 반복 규칙 id={rule.id} (이미 생성된 거래는 유지됩니다)")
    return EXIT_OK


@log_execution
@timed
def cmd_recurring_apply(app: App, args: argparse.Namespace) -> int:
    month = args.month or _date.today().strftime("%Y-%m")
    created, skipped = app.recurring.apply(month)
    print(f"[완료] {month} 반복 거래 created={len(created)}, skipped(이미 생성됨)={skipped}")
    if created:
        print(format_transactions(created))
        if any(tx.type == "expense" for tx in created):
            warn_budget(app, created[0].month)
    return EXIT_OK


# ---------------------------------------------------------------------------
# 인자 파서
# ---------------------------------------------------------------------------


class KoArgumentParser(argparse.ArgumentParser):
    """'-help' 지원 + 사용법 오류를 '[오류]/[힌트]' 형식으로 출력하는 파서."""

    def __init__(self, *args, **kwargs) -> None:  # type: ignore[no-untyped-def]
        kwargs.setdefault("add_help", False)
        kwargs.setdefault("allow_abbrev", False)
        kwargs.setdefault("formatter_class", argparse.RawDescriptionHelpFormatter)
        super().__init__(*args, **kwargs)
        self.add_argument("-help", "-h", action="help", help="이 도움말을 출력합니다")

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print_error(f"명령 인자가 올바르지 않습니다: {message}", f"'{self.prog} -help' 로 사용법을 확인하세요.")
        sys.exit(EXIT_USAGE)


def _positive_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(f"양의 정수가 필요합니다: {raw!r}") from None
    if value <= 0:
        raise argparse.ArgumentTypeError(f"1 이상이어야 합니다: {raw!r}")
    return value


def _common_parent() -> argparse.ArgumentParser:
    """하위 명령 뒤에서도 -data-dir / -verbose 를 쓸 수 있게 하는 공통 옵션."""
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("-data-dir", dest="data_dir", metavar="DIR", default=argparse.SUPPRESS, help="데이터 폴더")
    parent.add_argument(
        "-verbose", dest="verbose", action="store_true", default=argparse.SUPPRESS, help="실행 로그를 화면에 출력"
    )
    return parent


def _tx_field_options(p: argparse.ArgumentParser, *, day: bool = False) -> None:
    if day:
        p.add_argument("-day", metavar="1-31", help="매월 반복할 날짜")
    else:
        p.add_argument("-date", metavar="YYYY-MM-DD", help="거래 날짜")
    p.add_argument("-type", metavar="income|expense", help="거래 타입")
    p.add_argument("-category", metavar="NAME", help="등록된 카테고리")
    p.add_argument("-amount", metavar="N", help="양의 정수 금액")
    p.add_argument("-memo", metavar="TEXT", help="메모 (빈 문자열이면 비움)")
    p.add_argument("-tags", metavar="a,b", help="쉼표 구분 태그 (빈 문자열이면 비움)")


def _period_options(p: argparse.ArgumentParser, *, month: bool) -> None:
    if month:
        p.add_argument("-month", metavar="YYYY-MM", help="대상 월")
    p.add_argument("-from", dest="date_from", metavar="YYYY-MM-DD", help="시작일(포함)")
    p.add_argument("-to", dest="date_to", metavar="YYYY-MM-DD", help="종료일(포함)")


# 명령별 '-help' 하단에 보여 줄 자주 쓰는 입력 예시 (키: "명령" 또는 "명령 하위명령")
COMMAND_EXAMPLES: dict[str, tuple[str, ...]] = {
    "add": (
        "add                                   (대화형: 날짜는 엔터=오늘)",
        "add -date 2024-01-15 -type expense -category food -amount 15000 -memo 점심 -tags meal",
    ),
    "list": ("list", "list -limit 50"),
    "search": (
        "search -from 2024-01-01 -to 2024-01-31",
        "search -category food -q 점심 -limit 10",
        "search -type income -tag bonus",
    ),
    "summary": ("summary", "summary -month 2024-01 -top 3"),
    "update": (
        "update -id TX-000012 -amount 12000 -memo 저녁",
        "update -id 12 -tags \"\"                 (태그 비우기, id 는 12 / tx-12 도 가능)",
    ),
    "delete": ("delete -id TX-000012",),
    "budget set": ("budget set -month 2024-01 -amount 500000",),
    "budget get": ("budget get", "budget get -month 2024-01"),
    "budget remove": ("budget remove -month 2024-01",),
    "category add": ("category add -name hobby",),
    "category remove": (
        "category remove -name hobby                (사용 중이 아니면 바로 삭제)",
        "category remove -name food -replace etc    (사용 중이면 대체 카테고리로 옮긴 뒤 삭제)",
    ),
    "import": ("import -from import.csv", "import -from bank.csv -create-categories"),
    "export": (
        "export -out jan.csv -month 2024-01",
        "export -out q1-food.csv -from 2024-01-01 -to 2024-03-31 -category food -force",
    ),
    "backup": ("backup", "backup -list"),
    "recurring add": ("recurring add -day 25 -type income -category salary -amount 3000000 -memo 월급",),
    "recurring remove": ("recurring remove -id RC-0001",),
    "recurring apply": ("recurring apply -month 2024-02     (다시 실행해도 중복 생성 안 됨)",),
}


def _examples_epilog(key: str, extra: str | None = None) -> str | None:
    lines = [f"  {PROG} {ex}" for ex in COMMAND_EXAMPLES.get(key, ())]
    parts = [extra] if extra else []
    if lines:
        parts.append("예시:\n" + "\n".join(lines))
    return "\n\n".join(parts) or None


def build_parser() -> KoArgumentParser:
    common = _common_parent()
    parser = KoArgumentParser(
        prog=PROG,
        description="나만의 용돈 기입장 - 파일 기반 콘솔 가계부",
        epilog=(
            "예시:\n"
            f"  {PROG} add\n"
            f"  {PROG} list -limit 10\n"
            f"  {PROG} search -from 2024-01-01 -to 2024-01-31 -category food\n"
            f"  {PROG} summary -month 2024-01 -top 3\n"
            f"  {PROG} <command> -help   (명령별 도움말)"
        ),
    )
    parser.add_argument(
        "-data-dir",
        dest="data_dir",
        metavar="DIR",
        default=os.environ.get(ENV_DATA_DIR, DEFAULT_DATA_DIR),
        help=f"데이터 폴더 (기본: {DEFAULT_DATA_DIR}, 환경변수 {ENV_DATA_DIR})",
    )
    parser.add_argument("-verbose", action="store_true", help="실행 로그/실행 시간을 화면에 출력")
    parser.add_argument("-version", action="version", version=f"%(prog)s {__version__}", help="버전을 출력합니다")

    sub = parser.add_subparsers(title="명령", metavar="<command>", dest="command")

    def command(name: str, help_text: str, handler: Callable[[App, argparse.Namespace], int] | None = None,
                parent_sub: argparse._SubParsersAction | None = None,  # type: ignore[type-arg]
                group: str | None = None) -> KoArgumentParser:
        target = parent_sub if parent_sub is not None else sub
        key = f"{group} {name}" if group else name
        p: KoArgumentParser = target.add_parser(
            name, help=help_text, description=help_text, parents=[common], epilog=_examples_epilog(key)
        )
        if handler is not None:
            p.set_defaults(handler=handler)
        return p

    # add
    p = command("add", "거래 추가 (기본: 대화형 입력, 옵션으로 값 지정 가능)", cmd_add)
    _tx_field_options(p)

    # list
    p = command("list", "최신순 거래 목록", cmd_list)
    p.add_argument("-limit", type=_positive_int, default=DEFAULT_LIST_LIMIT, metavar="N",
                   help=f"출력 개수 (기본 {DEFAULT_LIST_LIMIT})")

    # search
    p = command("search", "조건 검색 (최신순)", cmd_search)
    _period_options(p, month=False)
    p.add_argument("-category", metavar="NAME", help="카테고리")
    p.add_argument("-type", metavar="income|expense", help="타입")
    p.add_argument("-q", dest="query", metavar="KEYWORD", help="메모 키워드(부분 일치, 대소문자 무시)")
    p.add_argument("-tag", metavar="TAG", help="태그(정확히 일치)")
    p.add_argument("-limit", type=_positive_int, default=None, metavar="N", help="최대 출력 개수 (기본: 전체)")

    # summary
    p = command("summary", "월별 요약 (총수입/총지출/잔액/지출 TOP N/예산 사용률)", cmd_summary)
    p.add_argument("-month", metavar="YYYY-MM", help="대상 월 (기본: 이번 달)")
    p.add_argument("-top", type=_positive_int, default=DEFAULT_TOP, metavar="N",
                   help=f"카테고리별 지출 TOP N (기본 {DEFAULT_TOP})")

    # update (옵션 방식으로 고정)
    p = command("update", "거래 수정 (옵션 방식: 지정한 필드만 변경)", cmd_update)
    p.add_argument("-id", required=True, metavar="ID", help="수정할 거래 id (예: TX-000012)")
    _tx_field_options(p)

    # delete
    p = command("delete", "거래 삭제", cmd_delete)
    p.add_argument("-id", required=True, metavar="ID", help="삭제할 거래 id")

    # budget
    p = command("budget", "월 예산 관리 (set/get/list/remove)")
    bsub = p.add_subparsers(title="하위 명령", metavar="<action>", dest="action", required=True)
    bp = command("set", "월 예산 설정(있으면 교체)", cmd_budget_set, bsub, "budget")
    bp.add_argument("-month", required=True, metavar="YYYY-MM")
    bp.add_argument("-amount", required=True, metavar="N")
    bp = command("get", "월 예산 및 사용률 조회", cmd_budget_get, bsub, "budget")
    bp.add_argument("-month", metavar="YYYY-MM", help="대상 월 (기본: 이번 달)")
    command("list", "전체 예산 목록과 사용률", cmd_budget_list, bsub, "budget")
    bp = command("remove", "월 예산 삭제", cmd_budget_remove, bsub, "budget")
    bp.add_argument("-month", required=True, metavar="YYYY-MM")

    # category
    p = command("category", "카테고리 관리 (add/list/remove)")
    csub = p.add_subparsers(title="하위 명령", metavar="<action>", dest="action", required=True)
    cp = command("add", "카테고리 추가 (-name 없으면 대화형)", cmd_category_add, csub, "category")
    cp.add_argument("-name", metavar="NAME")
    command("list", "카테고리 목록(사용 건수 포함)", cmd_category_list, csub, "category")
    cp = command("remove", "카테고리 삭제 (사용 중이면 -replace 필요)", cmd_category_remove, csub, "category")
    cp.add_argument("-name", metavar="NAME")
    cp.add_argument("-replace", metavar="NAME", help="사용 중인 거래/반복규칙을 옮길 대체 카테고리")

    # import / export
    p = command("import", "CSV 가져오기", cmd_import)
    p.add_argument("-from", dest="src", required=True, metavar="CSV", help="가져올 CSV 파일")
    p.add_argument("-create-categories", dest="create_categories", action="store_true",
                   help="없는 카테고리를 자동 등록")
    p.epilog = _examples_epilog("import", f"CSV 스키마(UTF-8, 헤더 필수): {','.join(CSV_COLUMNS)}")

    p = command("export", "CSV 내보내기 (-month 또는 -from/-to 필수)", cmd_export)
    p.add_argument("-out", required=True, metavar="CSV", help="저장할 CSV 경로")
    _period_options(p, month=True)
    p.add_argument("-category", metavar="NAME", help="카테고리(선택)")
    p.add_argument("-type", metavar="income|expense", help="타입(선택)")
    p.add_argument("-force", action="store_true", help="같은 이름의 파일이 있으면 덮어쓰기")
    p.epilog = _examples_epilog("export", f"CSV 스키마(UTF-8, 헤더 포함): {','.join(CSV_COLUMNS)}")

    # backup
    p = command("backup", "데이터 파일 백업 (data/backups/backup-<timestamp>)", cmd_backup)
    p.add_argument("-list", action="store_true", help="백업 목록 보기")

    # recurring
    p = command("recurring", "반복 내역 관리 (add/list/remove/apply)")
    rsub = p.add_subparsers(title="하위 명령", metavar="<action>", dest="action", required=True)
    rp = command("add", "반복 규칙 추가 (옵션 없으면 대화형)", cmd_recurring_add, rsub, "recurring")
    _tx_field_options(rp, day=True)
    command("list", "반복 규칙 목록", cmd_recurring_list, rsub, "recurring")
    rp = command("remove", "반복 규칙 삭제", cmd_recurring_remove, rsub, "recurring")
    rp.add_argument("-id", required=True, metavar="ID", help="규칙 id (예: RC-0001)")
    rp = command("apply", "특정 월에 반복 거래 생성(중복 생성 안 함)", cmd_recurring_apply, rsub, "recurring")
    rp.add_argument("-month", metavar="YYYY-MM", help="대상 월 (기본: 이번 달)")

    return parser


_DOUBLE_DASH_OPT = re.compile(r"--([A-Za-z][\w-]*)(=.*)?", re.DOTALL)


def normalize_argv(argv: Sequence[str]) -> list[str]:
    """'--limit' 같은 GNU 스타일 입력을 '-limit' 으로 바꾼다('--' 단독 이후는 그대로)."""
    out: list[str] = []
    for i, token in enumerate(argv):
        if token == "--":
            out.extend(argv[i:])
            break
        out.append(token[1:] if _DOUBLE_DASH_OPT.fullmatch(token) else token)
    return out


# ---------------------------------------------------------------------------
# 로깅 설정
# ---------------------------------------------------------------------------


class _ConsoleFormatter(logging.Formatter):
    LABELS = {logging.WARNING: "경고", logging.ERROR: "오류", logging.INFO: "로그", logging.DEBUG: "디버그"}

    def format(self, record: logging.LogRecord) -> str:
        return f"[{self.LABELS.get(record.levelno, record.levelname)}] {record.getMessage()}"


def configure_logging(verbose: bool) -> None:
    root = logging.getLogger("budget_app")
    root.setLevel(logging.DEBUG)
    root.propagate = False
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    console = logging.StreamHandler(sys.stderr)
    console.setLevel(logging.INFO if verbose else logging.WARNING)
    console.setFormatter(_ConsoleFormatter())
    root.addHandler(console)


def attach_file_log(data_dir: Path) -> None:
    """실행 로그를 <data_dir>/app.log 에 남긴다(1MB x 3개 순환). 실패해도 실행은 계속."""
    try:
        handler = logging.handlers.RotatingFileHandler(
            data_dir / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
    except OSError:
        return
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger("budget_app").addHandler(handler)


def _print_init_report(report: InitReport) -> None:
    if not report.created_files:
        return
    print_notice(f"데이터 파일을 생성했습니다: {report.data_dir} ({', '.join(report.created_files)})")
    if report.seeded_categories:
        print_notice(f"기본 카테고리를 등록했습니다: {', '.join(report.seeded_categories)}")
        print_notice("카테고리 관리: category add / list / remove")


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------


@handle_errors
def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(normalize_argv(raw))
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return EXIT_USAGE

    configure_logging(bool(args.verbose))
    data_dir = Path(args.data_dir).expanduser()
    app, report = App.open(data_dir)
    attach_file_log(data_dir)
    logger.info("명령: %s (data_dir=%s)", " ".join(raw), data_dir)
    _print_init_report(report)
    return handler(app, args)
