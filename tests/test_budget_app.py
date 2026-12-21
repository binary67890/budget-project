"""표준 라이브러리 unittest 기반 테스트.  실행: python -m unittest discover -s tests -v"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from budget_app.cli import main, normalize_argv
from budget_app.errors import ValidationError
from budget_app.models import Transaction, TransactionFilter, parse_amount, parse_date, parse_tags, parse_tx_id
from budget_app.storage import JsonlFile


class CliTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.data = self.tmp / "data"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_cli(self, *args: str, inputs: list[str] | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch("builtins.input", side_effect=inputs or []):
            code = main(["-data-dir", str(self.data), *args])
        return code, out.getvalue(), err.getvalue()

    def add(self, date: str, type_: str, category: str, amount: int, memo: str = "", tags: str = "") -> str:
        code, out, _ = self.run_cli(
            "add", "-date", date, "-type", type_, "-category", category, "-amount", str(amount),
            "-memo", memo, "-tags", tags,
        )
        self.assertEqual(code, 0, out)
        return out.split("id=")[1].split()[0]


class TestModels(unittest.TestCase):
    def test_parse_date(self) -> None:
        self.assertEqual(parse_date(" 2024-02-29 "), "2024-02-29")
        for bad in ("2024-13-40", "2023-02-29", "2024/01/01", "24-01-01", ""):
            with self.assertRaises(ValidationError):
                parse_date(bad)

    def test_parse_amount(self) -> None:
        self.assertEqual(parse_amount("15,000원"), 15000)
        for bad in ("0", "-1", "1.5", "abc", ""):
            with self.assertRaises(ValidationError):
                parse_amount(bad)

    def test_parse_tags_and_id(self) -> None:
        self.assertEqual(parse_tags(" a, #b ,a,, A"), ("a", "b"))
        self.assertEqual(parse_tx_id("12"), "TX-000012")
        self.assertEqual(parse_tx_id("tx-000012"), "TX-000012")

    def test_filter(self) -> None:
        tx = Transaction("TX-000001", "expense", "2024-01-15", 100, "food", "점심 Lunch", ("meal",))
        self.assertTrue(TransactionFilter.from_raw(month="2024-01", query="lunch", tag="MEAL").matches(tx))
        self.assertFalse(TransactionFilter.from_raw(date_from="2024-01-16").matches(tx))
        with self.assertRaises(ValidationError):
            TransactionFilter.from_raw(date_from="2024-02-01", date_to="2024-01-01")


class TestCommands(CliTestCase):
    def test_first_run_creates_three_plus_files_and_default_categories(self) -> None:
        code, _, err = self.run_cli("category", "list")
        self.assertEqual(code, 0)
        for name in ("transactions.jsonl", "categories.jsonl", "budgets.jsonl"):
            self.assertTrue((self.data / name).exists())
        self.assertIn("기본 카테고리", err)

    def test_interactive_add_with_reprompt(self) -> None:
        inputs = ["2024-13-40", "2024-01-15", "spend", "expense", "nope", "n", "food", "-5", "15000", "점심", "meal"]
        code, out, err = self.run_cli("add", inputs=inputs)
        self.assertEqual(code, 0)
        self.assertIn("[저장 완료] id=TX-000001", out)
        self.assertIn("날짜 형식이 올바르지 않습니다", err)
        self.assertIn("등록되지 않은 카테고리", err)
        record = json.loads((self.data / "transactions.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(record["amount"], 15000)
        self.assertEqual(record["tags"], ["meal"])

    def test_list_is_newest_first_with_limit(self) -> None:
        self.add("2024-01-12", "expense", "transport", 20000)
        self.add("2024-01-15", "expense", "food", 15000)
        self.add("2024-01-14", "income", "salary", 3000000)
        code, out, _ = self.run_cli("list", "-limit", "2")
        self.assertEqual(code, 0)
        rows = [line for line in out.splitlines() if line.startswith("TX-")]
        self.assertEqual([r.split()[0] for r in rows], ["TX-000002", "TX-000003"])

    def test_double_dash_options_are_accepted(self) -> None:
        self.assertEqual(normalize_argv(["--limit", "3", "--month=2024-01", "-x", "--"]),
                         ["-limit", "3", "-month=2024-01", "-x", "--"])
        self.add("2024-01-12", "expense", "food", 1)
        code, _, _ = self.run_cli("list", "--limit", "1")
        self.assertEqual(code, 0)

    def test_search(self) -> None:
        self.add("2024-01-15", "expense", "food", 15000, memo="점심", tags="meal")
        self.add("2024-02-01", "expense", "food", 9000, memo="저녁")
        _, out, _ = self.run_cli("search", "-from", "2024-01-01", "-to", "2024-01-31", "-q", "점심", "-tag", "meal")
        self.assertIn("TX-000001", out)
        self.assertNotIn("TX-000002", out)

    def test_summary_budget_and_no_data(self) -> None:
        self.add("2024-01-14", "income", "salary", 3000000)
        self.add("2024-01-15", "expense", "food", 45000)
        self.add("2024-01-20", "expense", "rent", 150000)
        self.assertEqual(self.run_cli("budget", "set", "-month", "2024-01", "-amount", "100000")[0], 0)
        code, out, _ = self.run_cli("summary", "-month", "2024-01", "-top", "1")
        self.assertEqual(code, 0)
        self.assertIn("2,805,000원", out)  # 잔액
        self.assertIn("사용률 195.0%", out)
        self.assertIn("[경고]", out)
        self.assertIn("1) rent", out)
        self.assertNotIn("2) food", out)
        _, out, _ = self.run_cli("summary", "-month", "2023-01")
        self.assertIn("데이터 없음", out)

    def test_update_delete_and_missing_id(self) -> None:
        tx_id = self.add("2024-01-15", "expense", "food", 15000, memo="점심")
        code, out, _ = self.run_cli("update", "-id", tx_id, "-amount", "12000", "-memo", "")
        self.assertEqual(code, 0, out)
        record = json.loads((self.data / "transactions.jsonl").read_text(encoding="utf-8"))
        self.assertEqual((record["amount"], record["memo"]), (12000, ""))
        self.assertEqual(self.run_cli("delete", "-id", tx_id)[0], 0)
        code, _, err = self.run_cli("delete", "-id", tx_id)
        self.assertNotEqual(code, 0)
        self.assertIn("존재하지 않는 거래 id", err)
        code, _, err = self.run_cli("update", "-id", "TX-000999", "-amount", "1")
        self.assertNotEqual(code, 0)

    def test_ids_are_not_reused_after_delete(self) -> None:
        tx_id = self.add("2024-01-15", "expense", "food", 1)
        self.run_cli("delete", "-id", tx_id)
        self.assertEqual(self.add("2024-01-15", "expense", "food", 1), "TX-000002")

    def test_category_remove_in_use_requires_replacement(self) -> None:
        self.add("2024-01-15", "expense", "food", 1)
        code, _, err = self.run_cli("category", "remove", "-name", "food")
        self.assertNotEqual(code, 0)
        self.assertIn("-replace", err)
        code, _, _ = self.run_cli("category", "remove", "-name", "food", "-replace", "etc")
        self.assertEqual(code, 0)
        _, out, _ = self.run_cli("search", "-category", "etc")
        self.assertIn("TX-000001", out)
        self.assertIn("대체 후보:", err)  # 힌트에 고를 수 있는 카테고리 목록을 보여 준다

    def test_category_remove_interactive_asks_replacement(self) -> None:
        self.add("2024-01-15", "expense", "food", 1)
        code, out, _ = self.run_cli("category", "remove", inputs=["food", ""])  # 엔터 = 취소
        self.assertEqual(code, 0)
        self.assertIn("[취소]", out)
        code, out, _ = self.run_cli("category", "remove", inputs=["food", "etc"])
        self.assertEqual(code, 0)
        self.assertIn("'etc' 로 옮겼습니다", out)

    def test_command_help_shows_examples(self) -> None:
        for argv in (["update", "-help"], ["category", "remove", "-help"], ["export", "-help"]):
            with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()) as out:
                main(argv)
            self.assertIn("예시:", out.getvalue(), argv)

    def test_export_import_roundtrip(self) -> None:
        self.add("2024-01-15", "expense", "food", 15000, memo="커피, 빵", tags="a,b")
        self.add("2024-02-15", "expense", "food", 1)
        out_csv = self.tmp / "out.csv"
        code, _, err = self.run_cli("export", "-out", str(out_csv))
        self.assertNotEqual(code, 0)  # 기간 조건 필수
        code, out, _ = self.run_cli("export", "-out", str(out_csv), "-month", "2024-01")
        self.assertEqual(code, 0)
        self.assertIn("(1 records)", out)
        self.assertEqual(out_csv.read_text(encoding="utf-8").splitlines()[0], "date,type,category,amount,memo,tags")

        self.data = self.tmp / "other"
        code, out, err = self.run_cli("import", "-from", str(out_csv))
        self.assertEqual(code, 0)
        self.assertIn("imported=1, skipped=0", out)
        _, out, _ = self.run_cli("search", "-tag", "b")
        self.assertIn("커피, 빵", out)

    def test_import_skips_invalid_rows(self) -> None:
        src = self.tmp / "in.csv"
        src.write_text(
            "date,type,category,amount,memo,tags\n"
            "2024-01-01,expense,food,100,,\n"
            "2024-02-30,expense,food,100,,\n"
            "2024-01-02,expense,unknown,100,,\n",
            encoding="utf-8",
        )
        code, out, err = self.run_cli("import", "-from", str(src))
        self.assertEqual(code, 0)
        self.assertIn("imported=1, skipped=2", out)
        self.assertIn("3행", err)

    def test_recurring_apply_is_idempotent(self) -> None:
        self.run_cli("recurring", "add", "-day", "31", "-type", "expense", "-category", "rent", "-amount", "500000")
        _, out, _ = self.run_cli("recurring", "apply", "-month", "2024-02")
        self.assertIn("created=1", out)
        self.assertIn("2024-02-29", out)
        _, out, _ = self.run_cli("recurring", "apply", "-month", "2024-02")
        self.assertIn("created=0", out)

    def test_backup(self) -> None:
        self.add("2024-01-15", "expense", "food", 1)
        code, out, _ = self.run_cli("backup")
        self.assertEqual(code, 0)
        backups = list((self.data / "backups").iterdir())
        self.assertEqual(len(backups), 1)
        self.assertTrue((backups[0] / "transactions.jsonl").exists())

    def test_usage_error_exit_code_and_help(self) -> None:
        with self.assertRaises(SystemExit) as ctx, redirect_stderr(io.StringIO()):
            main(["list", "-limit", "0"])
        self.assertEqual(ctx.exception.code, 2)
        with self.assertRaises(SystemExit) as ctx, redirect_stdout(io.StringIO()) as out:
            main(["summary", "-help"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("-month", out.getvalue())


class TestStorageSafety(CliTestCase):
    def test_corrupt_line_is_skipped_and_preserved(self) -> None:
        self.add("2024-01-15", "expense", "food", 1)
        path = self.data / "transactions.jsonl"
        with path.open("a", encoding="utf-8") as fh:
            fh.write('{"id": "TX-0000\n')
        tx_id = self.add("2024-01-16", "expense", "food", 2)
        code, out, err = self.run_cli("list")
        self.assertEqual(code, 0)
        self.assertIn("건너뜁니다", err)
        self.run_cli("delete", "-id", tx_id)
        self.assertIn('{"id": "TX-0000', path.read_text(encoding="utf-8"))  # 재작성 후에도 원문 보존

    def test_rewrite_failure_keeps_original(self) -> None:
        path = self.tmp / "x.jsonl"
        f = JsonlFile(path)
        f.append([{"a": 1}, {"a": 2}])
        before = path.read_text(encoding="utf-8")

        def boom(record: dict) -> dict:
            raise RuntimeError("fail mid-write")

        with self.assertRaises(RuntimeError):
            f.rewrite(boom)
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["x.jsonl"])  # 임시 파일 정리됨


if __name__ == "__main__":
    unittest.main()
