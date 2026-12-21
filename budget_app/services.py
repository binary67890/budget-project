"""서비스 계층: 비즈니스 규칙.

CLI(입출력)와 저장소(파일)를 모르는 상태로 규칙만 담당한다.
- 입력 검증은 models 의 parse_* 함수로 위임
- 목록/검색/요약/내보내기는 저장소의 제너레이터를 그대로 흘려 보내며 처리(스트리밍)
"""

from __future__ import annotations

import csv
import heapq
import shutil
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Final, Iterable, Iterator, Mapping, Sequence

from .errors import BudgetAppError, ConflictError, NotFoundError, StorageError, ValidationError
from .models import (
    Budget,
    MonthlySummary,
    RecurringRule,
    Transaction,
    TransactionFilter,
    normalize_category,
    parse_amount,
    parse_date,
    parse_day,
    parse_memo,
    parse_month,
    parse_rule_id,
    parse_tags,
    parse_tx_id,
    parse_type,
)
from .storage import (
    BudgetStore,
    CategoryStore,
    RecurringStore,
    Storage,
    TransactionRepository,
    atomic_open,
)

CSV_COLUMNS: Final[tuple[str, ...]] = ("date", "type", "category", "amount", "memo", "tags")
CSV_REQUIRED: Final[tuple[str, ...]] = ("date", "type", "category", "amount")
UPDATABLE_FIELDS: Final[tuple[str, ...]] = ("date", "type", "category", "amount", "memo", "tags")


def newest_first(transactions: Iterable[Transaction], limit: int | None = None) -> list[Transaction]:
    """최신순 정렬.

    limit 이 있으면 heapq.nlargest 로 '상위 limit 개만' 유지하므로
    거래가 아무리 많아도 메모리는 O(limit) 만 쓴다.
    """
    if limit is not None:
        return heapq.nlargest(limit, transactions, key=Transaction.sort_key)
    return sorted(transactions, key=Transaction.sort_key, reverse=True)


class CategoryService:
    def __init__(self, store: CategoryStore, transactions: TransactionRepository, recurring: RecurringStore) -> None:
        self.store = store
        self.transactions = transactions
        self.recurring = recurring

    def list(self) -> list[str]:
        return self.store.list()

    def usage(self) -> Counter[str]:
        return self.transactions.count_by_category()

    def require(self, raw: str) -> str:
        """등록된 카테고리인지 확인하고 정규화된 이름을 돌려준다."""
        name = normalize_category(raw)
        names = self.store.list()
        if name in names:
            return name
        if not names:
            raise NotFoundError(
                "등록된 카테고리가 없습니다.",
                "먼저 'python -m budget_app category add' 로 카테고리를 등록하세요.",
            )
        raise NotFoundError(
            f"등록되지 않은 카테고리입니다: {name}",
            f"등록된 카테고리: {', '.join(names)} / 새로 등록: python -m budget_app category add -name {name}",
        )

    def add(self, raw: str) -> str:
        name = normalize_category(raw)
        if self.store.exists(name):
            raise ConflictError(f"이미 등록된 카테고리입니다: {name}", "'category list' 로 목록을 확인하세요.")
        self.store.add_many([name])
        return name

    def remove(self, raw: str, replace_with: str | None = None) -> tuple[str, str | None, int, int]:
        """카테고리 삭제. (이름, 대체 카테고리, 옮긴 거래 수, 옮긴 반복 규칙 수)

        사용 중인 카테고리는 대체 카테고리를 지정하지 않으면 삭제를 막는다.
        대체 지정 시: 거래/반복규칙을 먼저 옮기고(원자적 재작성) 마지막에 카테고리를 지운다.
        중간에 실패해도 '카테고리가 남아 있는' 안전한 상태가 된다.
        """
        name = normalize_category(raw)
        if not self.store.exists(name):
            raise NotFoundError(f"등록되지 않은 카테고리입니다: {name}", "'category list' 로 목록을 확인하세요.")
        tx_count = self.transactions.count_by_category().get(name, 0)
        rule_count = sum(1 for r in self.recurring.iter_all() if r.category == name)

        replacement: str | None = None
        if replace_with:
            replacement = self.require(replace_with)
            if replacement == name:
                raise ValidationError("대체 카테고리가 삭제할 카테고리와 같습니다.", "다른 카테고리를 지정하세요.")

        if (tx_count or rule_count) and replacement is None:
            candidates = [c for c in self.store.list() if c != name]
            example = "etc" if "etc" in candidates else (candidates[0] if candidates else "<새 카테고리>")
            choice = f"대체 후보: {', '.join(candidates)}. " if candidates else "먼저 'category add' 로 대체 카테고리를 만드세요. "
            raise ConflictError(
                f"'{name}' 카테고리를 사용하는 거래 {tx_count}건, 반복 규칙 {rule_count}건이 있어 삭제할 수 없습니다.",
                f"{choice}예: category remove -name {name} -replace {example}",
            )

        moved_tx = moved_rules = 0
        if replacement is not None:
            moved_tx = self.transactions.reassign_category(name, replacement)
            moved_rules = self.recurring.reassign_category(name, replacement)
        self.store.remove(name)
        return name, replacement, moved_tx, moved_rules


class TransactionService:
    def __init__(self, repo: TransactionRepository, categories: CategoryService) -> None:
        self.repo = repo
        self.categories = categories

    # --- 생성 -----------------------------------------------------------
    def build(
        self,
        *,
        date: str,
        type: str,
        category: str,
        amount: str | int,
        memo: str | None = "",
        tags: str | Iterable[str] | None = None,
        known_categories: set[str] | None = None,
        recurring_id: str | None = None,
    ) -> Transaction:
        """검증된 (아직 id 없는) 거래를 만든다."""
        cat = normalize_category(category)
        if known_categories is not None:
            if cat not in known_categories:
                raise NotFoundError(f"등록되지 않은 카테고리입니다: {cat}", "category add 로 먼저 등록하세요.")
        else:
            cat = self.categories.require(cat)
        return Transaction(
            id="",
            type=parse_type(type),
            date=parse_date(date),
            amount=parse_amount(amount),
            category=cat,
            memo=parse_memo(memo),
            tags=parse_tags(tags),
            recurring_id=recurring_id,
        )

    def save_new(self, drafts: Sequence[Transaction]) -> list[Transaction]:
        """id 를 발급하고 한 번에 append 한다."""
        if not drafts:
            return []
        ids = self.repo.reserve_ids(len(drafts))
        saved = [d.with_changes(id=i) for d, i in zip(drafts, ids)]
        self.repo.add_many(saved)
        return saved

    def create(self, **fields: str | int | Iterable[str] | None) -> Transaction:
        draft = self.build(**fields)  # type: ignore[arg-type]
        return self.save_new([draft])[0]

    # --- 조회 (스트리밍) -------------------------------------------------
    def iter_matching(self, flt: TransactionFilter) -> Iterator[Transaction]:
        """조건에 맞는 거래만 흘려 보내는 제너레이터."""
        return (tx for tx in self.repo.iter_all() if flt.matches(tx))

    def recent(self, limit: int) -> list[Transaction]:
        return newest_first(self.repo.iter_all(), limit)

    def search(self, flt: TransactionFilter, limit: int | None = None) -> list[Transaction]:
        return newest_first(self.iter_matching(flt), limit)

    def get(self, raw_id: str) -> Transaction:
        tx_id = parse_tx_id(raw_id)
        tx = self.repo.find(tx_id)
        if tx is None:
            raise _tx_not_found(tx_id)
        return tx

    # --- 수정/삭제 -------------------------------------------------------
    def update(self, raw_id: str, changes: Mapping[str, str]) -> tuple[Transaction, Transaction]:
        """옵션으로 받은 필드만 수정한다. 빈 문자열 memo/tags 는 '지우기'."""
        tx_id = parse_tx_id(raw_id)
        unknown = set(changes) - set(UPDATABLE_FIELDS)
        if unknown:
            raise ValidationError(f"수정할 수 없는 필드입니다: {', '.join(sorted(unknown))}")
        if not changes:
            raise ValidationError(
                "수정할 필드를 하나 이상 지정하세요.",
                "예: update -id TX-000012 -amount 12000 -memo 저녁",
            )
        parsed: dict[str, object] = {}
        if "date" in changes:
            parsed["date"] = parse_date(changes["date"])
        if "type" in changes:
            parsed["type"] = parse_type(changes["type"])
        if "category" in changes:
            parsed["category"] = self.categories.require(changes["category"])
        if "amount" in changes:
            parsed["amount"] = parse_amount(changes["amount"])
        if "memo" in changes:
            parsed["memo"] = parse_memo(changes["memo"])
        if "tags" in changes:
            parsed["tags"] = parse_tags(changes["tags"])

        result = self.repo.update(tx_id, lambda tx: tx.with_changes(**parsed))
        if result is None:
            raise _tx_not_found(tx_id)
        return result

    def delete(self, raw_id: str) -> Transaction:
        tx_id = parse_tx_id(raw_id)
        deleted = self.repo.delete(tx_id)
        if deleted is None:
            raise _tx_not_found(tx_id)
        return deleted


def _tx_not_found(tx_id: str) -> NotFoundError:
    return NotFoundError(
        f"존재하지 않는 거래 id입니다: {tx_id}",
        "'list' 또는 'search' 명령으로 id를 확인하세요.",
    )


class BudgetService:
    def __init__(self, store: BudgetStore, repo: TransactionRepository) -> None:
        self.store = store
        self.repo = repo

    def set(self, month: str, amount: str | int) -> tuple[Budget, Budget | None]:
        budget = Budget(month=parse_month(month), amount=parse_amount(amount))
        previous = self.store.set(budget)
        return budget, previous

    def get(self, month: str) -> Budget | None:
        return self.store.get(parse_month(month))

    def remove(self, month: str) -> Budget:
        m = parse_month(month)
        removed = self.store.remove(m)
        if removed is None:
            raise NotFoundError(f"{m} 예산이 설정되어 있지 않습니다.", "'budget list' 로 설정된 예산을 확인하세요.")
        return removed

    def monthly_expense(self, month: str) -> int:
        return sum(tx.amount for tx in self.repo.iter_all() if tx.type == "expense" and tx.month == month)

    def list_with_usage(self) -> list[tuple[Budget, int]]:
        budgets = self.store.list()
        months = {b.month for b in budgets}
        spent: Counter[str] = Counter()
        for tx in self.repo.iter_all():  # 한 번의 스트리밍으로 모든 월 지출 집계
            if tx.type == "expense" and tx.month in months:
                spent[tx.month] += tx.amount
        return [(b, spent[b.month]) for b in budgets]

    def summarize(self, month: str, top: int) -> MonthlySummary:
        """해당 월 거래를 스트리밍하며 합계를 누적한다(전체 로드 없음)."""
        m = parse_month(month)
        if top <= 0:
            raise ValidationError("-top 은 1 이상이어야 합니다.", "예: -top 3")
        income = expense = count = 0
        by_category: Counter[str] = Counter()
        for tx in self.repo.iter_all():
            if tx.month != m:
                continue
            count += 1
            if tx.type == "income":
                income += tx.amount
            else:
                expense += tx.amount
                by_category[tx.category] += tx.amount
        budget = self.store.get(m)
        top_items = sorted(by_category.items(), key=lambda kv: (-kv[1], kv[0]))[:top]
        return MonthlySummary(
            month=m,
            income=income,
            expense=expense,
            count=count,
            top_categories=tuple(top_items),
            budget=budget.amount if budget else None,
        )


@dataclass
class ImportResult:
    imported: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    created_categories: list[str] = field(default_factory=list)
    first_id: str | None = None
    last_id: str | None = None


class CsvService:
    """CSV 가져오기/내보내기. 스키마: date,type,category,amount,memo,tags (UTF-8, 헤더 포함)."""

    def __init__(self, transactions: TransactionService, categories: CategoryService) -> None:
        self.transactions = transactions
        self.categories = categories

    def import_csv(self, path: Path, *, create_categories: bool = False) -> ImportResult:
        """CSV 를 한 행씩 읽어 검증한다. 오류 행은 건너뛰고(사유 기록), 유효한 행만 한 번에 저장한다."""
        if not path.is_file():
            raise NotFoundError(f"가져올 CSV 파일이 없습니다: {path}", "경로를 확인하세요. 예: import -from ./import.csv")
        result = ImportResult()
        known = set(self.categories.list())
        new_categories: dict[str, None] = {}
        drafts: list[Transaction] = []
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as fh:  # utf-8-sig: BOM 이 있어도 허용
                reader = csv.DictReader(fh)
                header = [h.strip().lower() for h in (reader.fieldnames or []) if h]
                missing = [c for c in CSV_REQUIRED if c not in header]
                if not header or missing:
                    raise ValidationError(
                        f"CSV 헤더가 올바르지 않습니다 (누락: {', '.join(missing) or '헤더 없음'}).",
                        f"첫 줄에 헤더가 필요합니다: {','.join(CSV_COLUMNS)}",
                    )
                for row in reader:
                    values = {(k or "").strip().lower(): (v or "") for k, v in row.items() if isinstance(v, str)}
                    if not any(v.strip() for v in values.values()):
                        continue  # 빈 행
                    try:
                        category = normalize_category(values.get("category", ""))
                        allowed = known | {category} if create_categories else known
                        draft = self.transactions.build(
                            date=values.get("date", ""),
                            type=values.get("type", ""),
                            category=category,
                            amount=values.get("amount", ""),
                            memo=values.get("memo", ""),
                            tags=values.get("tags", ""),
                            known_categories=allowed,
                        )
                        drafts.append(draft)
                        if category not in known:  # 행 전체가 유효할 때만 새 카테고리 등록
                            known.add(category)
                            new_categories[category] = None
                    except BudgetAppError as exc:
                        result.skipped += 1
                        result.errors.append(f"{reader.line_num}행: {exc.message}")
        except UnicodeDecodeError:
            raise StorageError(  # 종료 코드 4: 인코딩 오류
                f"CSV 파일이 UTF-8 인코딩이 아닙니다: {path}",
                "UTF-8로 다시 저장하세요 (엑셀: 'CSV UTF-8(쉼표로 분리)' 형식).",
            ) from None
        except csv.Error as exc:
            raise ValidationError(f"CSV 형식 오류: {exc}", "따옴표/쉼표가 올바르게 짝지어졌는지 확인하세요.") from None

        if new_categories:
            self.categories.store.add_many(new_categories)
            result.created_categories = list(new_categories)
        saved = self.transactions.save_new(drafts)
        result.imported = len(saved)
        if saved:
            result.first_id, result.last_id = saved[0].id, saved[-1].id
        return result

    def export_csv(self, path: Path, flt: TransactionFilter, *, overwrite: bool = False) -> int:
        """조건에 맞는 거래를 스트리밍으로 CSV 에 쓴다(저장 순서). 임시 파일 → 교체로 원자적 생성."""
        if not flt.has_period:
            raise ValidationError(
                "export 에는 기간 조건이 필요합니다.",
                "-month YYYY-MM 또는 -from YYYY-MM-DD -to YYYY-MM-DD 중 하나 이상을 지정하세요.",
            )
        if path.is_dir():
            raise ValidationError(f"출력 경로가 폴더입니다: {path}", "파일 이름까지 지정하세요. 예: -out ./export.csv")
        if path.exists() and not overwrite:
            raise ConflictError(f"이미 파일이 존재합니다: {path}", "덮어쓰려면 -force 옵션을 추가하세요.")
        if not path.parent.exists():
            raise NotFoundError(f"출력 폴더가 없습니다: {path.parent}", "폴더를 먼저 만들거나 경로를 확인하세요.")
        count = 0
        with atomic_open(path) as fh:
            writer = csv.writer(fh)
            writer.writerow(CSV_COLUMNS)
            for tx in self.transactions.iter_matching(flt):
                writer.writerow([tx.date, tx.type, tx.category, tx.amount, tx.memo, ",".join(tx.tags)])
                count += 1
        return count


class RecurringService:
    """반복 내역(월급/월세 등) 규칙 관리와 특정 월 자동 생성."""

    def __init__(self, store: RecurringStore, transactions: TransactionService, categories: CategoryService) -> None:
        self.store = store
        self.transactions = transactions
        self.categories = categories

    def add(
        self,
        *,
        day: str | int,
        type: str,
        category: str,
        amount: str | int,
        memo: str | None = "",
        tags: str | Iterable[str] | None = None,
    ) -> RecurringRule:
        rule = RecurringRule(
            id=self.store.next_id(),
            day=parse_day(day),
            type=parse_type(type),
            category=self.categories.require(category),
            amount=parse_amount(amount),
            memo=parse_memo(memo),
            tags=parse_tags(tags),
        )
        self.store.add(rule)
        return rule

    def list(self) -> list[RecurringRule]:
        return self.store.list()

    def remove(self, raw_id: str) -> RecurringRule:
        rule_id = parse_rule_id(raw_id)
        removed = self.store.remove(rule_id)
        if removed is None:
            raise NotFoundError(f"존재하지 않는 반복 규칙 id입니다: {rule_id}", "'recurring list' 로 id를 확인하세요.")
        return removed

    def apply(self, month: str) -> tuple[list[Transaction], int]:
        """해당 월에 아직 생성되지 않은 반복 거래를 만든다. (생성 목록, 이미 있어 건너뛴 수)

        같은 월에 여러 번 실행해도 중복 생성되지 않는다(recurring_id 로 확인).
        """
        m = parse_month(month)
        rules = self.store.list()
        if not rules:
            raise NotFoundError("등록된 반복 규칙이 없습니다.", "'recurring add' 로 먼저 규칙을 등록하세요.")
        done = {tx.recurring_id for tx in self.transactions.repo.iter_all() if tx.month == m and tx.recurring_id}
        drafts = [
            self.transactions.build(
                date=rule.date_in(m),
                type=rule.type,
                category=rule.category,
                amount=rule.amount,
                memo=rule.memo,
                tags=rule.tags,
                recurring_id=rule.id,
            )
            for rule in rules
            if rule.id not in done
        ]
        return self.transactions.save_new(drafts), len(rules) - len(drafts)


class BackupService:
    """데이터 파일을 타임스탬프 폴더로 복사한다 (data/backups/backup-YYYYmmdd-HHMMSS)."""

    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    @property
    def root(self) -> Path:
        return self.storage.data_dir / "backups"

    def create(self) -> tuple[Path, list[str]]:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = self.root / f"backup-{stamp}"
        suffix = 1
        while dest.exists():
            dest = self.root / f"backup-{stamp}-{suffix}"
            suffix += 1
        dest.mkdir(parents=True)
        copied = []
        for src in self.storage.data_files():
            if src.exists():
                shutil.copy2(src, dest / src.name)
                copied.append(src.name)
        return dest, copied

    def list(self) -> list[Path]:
        if not self.root.is_dir():
            return []
        return sorted((p for p in self.root.iterdir() if p.is_dir() and p.name.startswith("backup-")), reverse=True)
