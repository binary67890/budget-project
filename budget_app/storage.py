"""저장소 계층: JSONL 파일 입출력.

설계 원칙
---------
- 읽기는 항상 제너레이터로 한 줄씩 스트리밍한다(파일 전체를 메모리에 올리지 않음).
- 추가(add/import)는 append + fsync. 마지막 줄이 깨져 있으면 줄바꿈을 먼저 보정한다.
- 수정/삭제는 임시 파일에 전체를 다시 쓴 뒤 os.replace 로 원자적으로 교체한다.
  쓰는 도중 프로그램이 죽어도 원본 파일은 그대로 남는다.
- 손상된 줄(JSON 오류, 필드 오류)은 경고 후 건너뛰고, 재작성 시에도 원문 그대로 보존한다.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
from collections import Counter
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Final, Iterable, Iterator, TextIO

from .errors import BudgetAppError, StorageError
from .models import (
    DEFAULT_CATEGORIES,
    Budget,
    RecurringRule,
    Transaction,
    format_rule_id,
    format_tx_id,
    id_seq,
    normalize_category,
)

logger = logging.getLogger("budget_app.storage")

Record = dict[str, Any]

TRANSACTIONS_FILE: Final = "transactions.jsonl"
CATEGORIES_FILE: Final = "categories.jsonl"
BUDGETS_FILE: Final = "budgets.jsonl"
RECURRING_FILE: Final = "recurring.jsonl"
META_FILE: Final = "meta.json"

_warned_lines: set[tuple[str, int]] = set()


def _dumps(record: Record) -> str:
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"


@contextmanager
def atomic_open(path: Path) -> Iterator[TextIO]:
    """같은 폴더의 임시 파일에 쓰고, 성공했을 때만 대상 파일과 교체한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            yield fh
            fh.flush()
            os.fsync(fh.fileno())
        if path.exists():
            with suppress(OSError):
                shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        with suppress(OSError):
            tmp.unlink()
        raise


class JsonlFile:
    """JSON Lines 파일 1개(한 줄 = 레코드 1개)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def ensure(self) -> bool:
        """파일이 없으면 빈 파일을 만든다. 새로 만들었으면 True."""
        if self.path.exists():
            if not self.path.is_file():
                raise StorageError(
                    f"저장 파일 경로가 파일이 아닙니다: {self.path}",
                    "해당 경로의 폴더를 옮기거나 -data-dir 로 다른 폴더를 지정하세요.",
                )
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch()
        return True

    def iter_lines(self) -> Iterator[tuple[int, str, Record | None]]:
        """(줄번호, 원문, 파싱 결과) 를 한 줄씩 yield. JSON 오류면 파싱 결과는 None."""
        if not self.path.exists():
            return
        with self.path.open("r", encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, 1):
                text = line.strip()
                if not text:
                    continue
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError:
                    parsed = None
                yield lineno, line, parsed if isinstance(parsed, dict) else None

    def warn_corrupt(self, lineno: int, reason: str) -> None:
        key = (str(self.path), lineno)
        if key in _warned_lines:
            return
        _warned_lines.add(key)
        logger.warning(
            "%s %d번째 줄을 읽을 수 없어 건너뜁니다 (%s). 파일을 확인하거나 백업에서 복구하세요.",
            self.path.name,
            lineno,
            reason,
        )

    def iter_parsed(self, parse: Callable[[Record], Any]) -> Iterator[Any]:
        """레코드를 parse 함수로 객체화하며 스트리밍. 손상된 줄은 경고 후 건너뛴다."""
        for lineno, _line, record in self.iter_lines():
            if record is None:
                self.warn_corrupt(lineno, "JSON 형식 오류")
                continue
            try:
                obj = parse(record)
            except (BudgetAppError, KeyError, TypeError, ValueError) as exc:
                reason = exc.message if isinstance(exc, BudgetAppError) else f"필드 누락/오류: {exc}"
                self.warn_corrupt(lineno, reason)
                continue
            yield obj

    def append(self, records: Iterable[Record]) -> int:
        """레코드를 파일 끝에 추가하고 디스크에 반영(fsync)한다."""
        payload = "".join(_dumps(r) for r in records)
        if not payload:
            return 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a+b") as fh:
            fh.seek(0, os.SEEK_END)
            if fh.tell() > 0:
                fh.seek(-1, os.SEEK_END)
                if fh.read(1) != b"\n":  # 이전 쓰기가 중간에 끊긴 경우 줄 경계 보정
                    fh.write(b"\n")
            fh.write(payload.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        return payload.count("\n")

    def rewrite(
        self,
        transform: Callable[[Record], Record | None],
        extra: Iterable[Record] = (),
    ) -> None:
        """모든 레코드에 transform 을 적용해 원자적으로 다시 쓴다.

        transform 이 None 을 돌려주면 그 레코드는 삭제된다.
        손상된 줄은 데이터 유실을 막기 위해 원문 그대로 보존한다.
        """
        with atomic_open(self.path) as out:
            for _lineno, line, record in self.iter_lines():
                if record is None:
                    out.write(line if line.endswith("\n") else line + "\n")
                    continue
                new = transform(record)
                if new is not None:
                    out.write(_dumps(new))
            for record in extra:
                out.write(_dumps(record))


class MetaStore:
    """메타 정보(meta.json). 마지막으로 발급한 거래 id 순번을 기록해 id 재사용을 막는다."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> Record:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            logger.warning("%s 파일이 손상되어 무시합니다(자동 복구됨).", self.path.name)
            return {}
        return data if isinstance(data, dict) else {}

    def save(self, data: Record) -> None:
        with atomic_open(self.path) as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")


class TransactionRepository:
    """거래 내역 저장소 (transactions.jsonl)."""

    def __init__(self, file: JsonlFile, meta: MetaStore) -> None:
        self.file = file
        self.meta = meta

    def iter_all(self) -> Iterator[Transaction]:
        """저장된 순서대로 거래를 하나씩 yield (스트리밍)."""
        yield from self.file.iter_parsed(Transaction.from_dict)

    def find(self, tx_id: str) -> Transaction | None:
        return next((tx for tx in self.iter_all() if tx.id == tx_id), None)

    def reserve_ids(self, count: int) -> list[str]:
        """새 id 를 count 개 발급한다.

        meta 를 먼저 갱신한 뒤 데이터를 쓰므로, 중간에 실패해도 id 가 중복되지 않는다
        (최악의 경우 번호가 하나 비는 것뿐). 삭제된 id 도 재사용하지 않는다.
        """
        meta = self.meta.load()
        last = meta.get("last_tx_seq")
        scanned = max((tx.seq for tx in self.iter_all()), default=0) if not isinstance(last, int) else 0
        start = max(last if isinstance(last, int) else 0, scanned)
        meta["last_tx_seq"] = start + count
        self.meta.save(meta)
        return [format_tx_id(start + i) for i in range(1, count + 1)]

    def add_many(self, transactions: Iterable[Transaction]) -> int:
        return self.file.append(tx.to_dict() for tx in transactions)

    def _rewrite_matching(
        self, predicate: Callable[[Transaction], bool], change: Callable[[Transaction], Transaction | None]
    ) -> list[tuple[Transaction, Transaction | None]]:
        changed: list[tuple[Transaction, Transaction | None]] = []

        def transform(record: Record) -> Record | None:
            try:
                tx = Transaction.from_dict(record)
            except (BudgetAppError, KeyError, TypeError, ValueError):
                return record  # 손상된 레코드는 건드리지 않는다
            if not predicate(tx):
                return record
            new = change(tx)
            changed.append((tx, new))
            return new.to_dict() if new is not None else None

        self.file.rewrite(transform)
        return changed

    def update(self, tx_id: str, change: Callable[[Transaction], Transaction]) -> tuple[Transaction, Transaction] | None:
        """id 가 일치하는 거래를 수정한다. 없으면 None (파일은 건드리지 않음)."""
        if self.find(tx_id) is None:
            return None
        changed = self._rewrite_matching(lambda tx: tx.id == tx_id, change)
        if not changed:
            return None
        old, new = changed[0]
        assert new is not None
        return old, new

    def delete(self, tx_id: str) -> Transaction | None:
        if self.find(tx_id) is None:
            return None
        changed = self._rewrite_matching(lambda tx: tx.id == tx_id, lambda tx: None)
        return changed[0][0] if changed else None

    def count_by_category(self) -> Counter[str]:
        return Counter(tx.category for tx in self.iter_all())

    def reassign_category(self, old: str, new: str) -> int:
        if not any(tx.category == old for tx in self.iter_all()):
            return 0
        changed = self._rewrite_matching(lambda tx: tx.category == old, lambda tx: tx.with_changes(category=new))
        return len(changed)


class CategoryStore:
    """카테고리 저장소 (categories.jsonl, 레코드: {"name": ...})."""

    def __init__(self, file: JsonlFile) -> None:
        self.file = file

    def _parse(self, record: Record) -> str:
        return normalize_category(record["name"])

    def list(self) -> list[str]:
        names: dict[str, None] = {}
        for name in self.file.iter_parsed(self._parse):
            names[name] = None
        return list(names)

    def exists(self, name: str) -> bool:
        return any(n == name for n in self.file.iter_parsed(self._parse))

    def add_many(self, names: Iterable[str]) -> None:
        self.file.append({"name": n} for n in names)

    def remove(self, name: str) -> None:
        def transform(record: Record) -> Record | None:
            try:
                return None if self._parse(record) == name else record
            except (BudgetAppError, KeyError, TypeError):
                return record

        self.file.rewrite(transform)


class BudgetStore:
    """월 예산 저장소 (budgets.jsonl). 같은 월은 1건만 유지한다."""

    def __init__(self, file: JsonlFile) -> None:
        self.file = file

    def iter_all(self) -> Iterator[Budget]:
        yield from self.file.iter_parsed(Budget.from_dict)

    def get(self, month: str) -> Budget | None:
        found: Budget | None = None
        for budget in self.iter_all():
            if budget.month == month:
                found = budget  # 같은 월이 여러 줄이면 마지막 값이 유효
        return found

    def list(self) -> list[Budget]:
        latest = {b.month: b for b in self.iter_all()}
        return sorted(latest.values(), key=lambda b: b.month)

    def set(self, budget: Budget) -> Budget | None:
        """예산 저장(있으면 교체). 이전 예산을 돌려준다."""
        previous = self.get(budget.month)

        def transform(record: Record) -> Record | None:
            return None if record.get("month") == budget.month else record

        self.file.rewrite(transform, extra=[budget.to_dict()])
        return previous

    def remove(self, month: str) -> Budget | None:
        previous = self.get(month)
        if previous is not None:
            self.file.rewrite(lambda r: None if r.get("month") == month else r)
        return previous


class RecurringStore:
    """반복 내역 규칙 저장소 (recurring.jsonl)."""

    def __init__(self, file: JsonlFile) -> None:
        self.file = file

    def iter_all(self) -> Iterator[RecurringRule]:
        yield from self.file.iter_parsed(RecurringRule.from_dict)

    def list(self) -> list[RecurringRule]:
        return list(self.iter_all())

    def next_id(self) -> str:
        last = 0
        for _lineno, _line, record in self.file.iter_lines():
            if record and "id" in record:
                last = max(last, id_seq(str(record["id"])))
        return format_rule_id(last + 1)

    def add(self, rule: RecurringRule) -> None:
        self.file.append([rule.to_dict()])

    def remove(self, rule_id: str) -> RecurringRule | None:
        target = next((r for r in self.iter_all() if r.id == rule_id), None)
        if target is not None:
            self.file.rewrite(lambda rec: None if _safe_rule_id(rec) == rule_id else rec)
        return target

    def reassign_category(self, old: str, new: str) -> int:
        count = sum(1 for r in self.iter_all() if r.category == old)
        if count:

            def transform(record: Record) -> Record | None:
                try:
                    rule = RecurringRule.from_dict(record)
                except (BudgetAppError, KeyError, TypeError, ValueError):
                    return record
                if rule.category != old:
                    return record
                data = rule.to_dict()
                data["category"] = new
                return data

            self.file.rewrite(transform)
        return count


def _safe_rule_id(record: Record) -> str | None:
    try:
        return RecurringRule.from_dict(record).id
    except (BudgetAppError, KeyError, TypeError, ValueError):
        return None


@dataclass
class InitReport:
    """초기 실행 결과(새로 만든 파일, 자동 생성한 기본 카테고리)."""

    data_dir: Path
    created_files: list[str] = field(default_factory=list)
    seeded_categories: tuple[str, ...] = ()


@dataclass
class Storage:
    """데이터 폴더 하나에 속한 저장소 묶음."""

    data_dir: Path
    transactions: TransactionRepository
    categories: CategoryStore
    budgets: BudgetStore
    recurring: RecurringStore

    @classmethod
    def open(cls, data_dir: Path) -> tuple[Storage, InitReport]:
        """데이터 폴더를 열고, 없는 파일은 만든다.

        카테고리 정책: categories.jsonl 이 '처음 생성될 때'만 기본 카테고리를 넣는다(안 A).
        이후 사용자가 모두 지워 비어 있으면 add 를 막고 category add 를 안내한다(안 B).
        """
        if data_dir.exists() and not data_dir.is_dir():
            raise StorageError(
                f"데이터 폴더 경로가 폴더가 아닙니다: {data_dir}",
                "-data-dir 로 올바른 폴더를 지정하세요.",
            )
        data_dir.mkdir(parents=True, exist_ok=True)
        report = InitReport(data_dir=data_dir)

        files = {
            name: JsonlFile(data_dir / name)
            for name in (TRANSACTIONS_FILE, CATEGORIES_FILE, BUDGETS_FILE, RECURRING_FILE)
        }
        for name, f in files.items():
            if f.ensure():
                report.created_files.append(name)

        categories = CategoryStore(files[CATEGORIES_FILE])
        if CATEGORIES_FILE in report.created_files:
            categories.add_many(DEFAULT_CATEGORIES)
            report.seeded_categories = DEFAULT_CATEGORIES

        storage = cls(
            data_dir=data_dir,
            transactions=TransactionRepository(files[TRANSACTIONS_FILE], MetaStore(data_dir / META_FILE)),
            categories=categories,
            budgets=BudgetStore(files[BUDGETS_FILE]),
            recurring=RecurringStore(files[RECURRING_FILE]),
        )
        return storage, report

    def data_files(self) -> list[Path]:
        names = (TRANSACTIONS_FILE, CATEGORIES_FILE, BUDGETS_FILE, RECURRING_FILE, META_FILE)
        return [self.data_dir / n for n in names]
