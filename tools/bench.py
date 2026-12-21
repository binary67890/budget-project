"""대용량(기본 10만 건) 성능 측정 스크립트.

사용법 (프로젝트 루트에서):
    python tools/bench.py            # 100,000건
    python tools/bench.py -n 300000  # 건수 지정

임시 폴더에 거래 N건을 만든 뒤 주요 작업의 실행 시간과 파이썬 힙 최대 사용량(tracemalloc)을 측정한다.
'전체 로드(list)' 는 스트리밍을 쓰지 않았을 때와 비교하기 위한 기준선이다.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from budget_app.cli import App  # noqa: E402
from budget_app.models import TransactionFilter, format_tx_id  # noqa: E402

CATEGORIES = ["food", "transport", "rent", "shopping", "etc"]


def generate(data_dir: Path, n: int) -> None:
    rnd = random.Random(42)
    with (data_dir / "transactions.jsonl").open("w", encoding="utf-8") as fh:
        for i in range(1, n + 1):
            month = 1 + (i * 12 // (n + 1))
            rec = {
                "id": format_tx_id(i),
                "type": "income" if i % 20 == 0 else "expense",
                "date": f"2024-{month:02d}-{rnd.randint(1, 28):02d}",
                "amount": rnd.randint(1, 500) * 100,
                "category": "salary" if i % 20 == 0 else rnd.choice(CATEGORIES),
                "memo": rnd.choice(["점심", "버스", "월세", "", "커피"]),
                "tags": [],
            }
            fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
    (data_dir / "meta.json").write_text(json.dumps({"last_tx_seq": n}), encoding="utf-8")


def measure(label: str, fn: Callable[[int], object]) -> None:
    """1회차는 시간만(tracemalloc 오버헤드 제외), 2회차는 메모리만 잰다. fn 인자는 회차(0/1)."""
    t0 = time.perf_counter()
    fn(0)
    elapsed = time.perf_counter() - t0
    tracemalloc.start()
    fn(1)
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print(f"| {label} | {elapsed:.2f}s | {peak / 1024 / 1024:.1f} MB |")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=100_000)
    n = ap.parse_args().n

    with tempfile.TemporaryDirectory() as tmp:
        data_dir = Path(tmp)
        App.open(data_dir)  # 기본 파일/카테고리 생성
        generate(data_dir, n)
        app, _ = App.open(data_dir)
        size = (data_dir / "transactions.jsonl").stat().st_size / 1024 / 1024
        print(f"거래 {n:,}건, transactions.jsonl {size:.1f} MB, Python {sys.version.split()[0]}\n")
        print("| 작업 | 시간 | 최대 메모리(파이썬 힙) |")
        print("| --- | ---: | ---: |")

        repo = app.storage.transactions
        measure("기준선: 전체 로드 `list(iter_all())`", lambda _i: list(repo.iter_all()))
        measure("list -limit 20 (heapq 상위 N)", lambda _i: app.transactions.recent(20))
        measure("search -category food -limit 20", lambda _i: app.transactions.search(TransactionFilter(category="food"), 20))
        measure("summary -month 2024-06", lambda _i: app.budgets.summarize("2024-06", 5))
        measure("export -month 2024-06", lambda _i: app.csv.export_csv(data_dir / "out.csv", TransactionFilter(month="2024-06"), overwrite=True))
        measure(
            "add 1건 (append)",
            lambda _i: app.transactions.create(date="2024-12-31", type="expense", category="food", amount=1000),
        )
        measure("update -id (끝쪽 id, 찾기 + 전체 재작성)", lambda i: app.transactions.update(format_tx_id(n - i), {"amount": "999"}))
        measure("delete -id (끝쪽 id, 찾기 + 전체 재작성)", lambda i: app.transactions.delete(format_tx_id(n - i)))


if __name__ == "__main__":
    main()
