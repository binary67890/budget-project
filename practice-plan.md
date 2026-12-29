# 용돈 기입장 실습 계획

Python 함수와 클래스를 읽을 수 있는 학습자를 기준으로 6회, 총 5시간 30분을 잡았다. 목표는 한 건의 거래가 저장되고 월별 요약에 반영되는 과정을 설명하고, 예산 경계값을 자동 테스트로 검증하는 것이다.

## 시작 전

- [요구사항](requirements.md) 4장에서 예상 동작을 먼저 찾고 [README](README.md) 3~6장에서 실제 명령과 오류 정책을 확인한다.
- [개념 요약](budget-summary.md)은 각 회차에서 막힌 개념을 찾아보고 마지막에 8장의 질문으로 복습한다.
- 프로젝트 루트에서 Python 3.10 이상과 Bash를 사용한다. 외부 패키지는 필요 없다. 아래 함수는 같은 터미널에서 유지된다. 다시 시작할 때는 기존 경로를 쓰거나 1회차부터 새로 진행한다.

## 1회차 · 거래 한 건으로 결과 예측하기 (40분)

```bash
python3 -m unittest discover -s tests -v
practice_dir=$(mktemp -d)
echo "$practice_dir"
practice_budget() { python3 -m budget_app -data-dir "${practice_dir:?}" "$@"; }
practice_budget budget set -month 2026-12 -amount 10000
practice_budget add -date 2026-12-01 -type expense -category food -amount 8000 -memo 점심
practice_budget summary -month 2026-12
cat "$practice_dir/transactions.jsonl"
```

- [ ] 기존 테스트 22개가 통과하고, 새 폴더에서 첫 거래 ID가 TX-000001인지 확인한다.
- [ ] 수입이 0원일 때 잔액은 −8,000원이고 남은 예산은 2,000원인 이유를 두 식으로 적는다.
- [ ] 프로세스가 바뀌어도 거래가 남는 이유를 JSONL 한 줄과 연결해 설명한다. data/.gitkeep은 빈 폴더를 Git에 유지하는 파일이다.

## 2회차 · 입력 검증과 오류 추적 (45분)

- [ ] budget_app/__main__.py에서 cli.py의 main과 cmd_add를 거쳐 services.py의 TransactionService로 이동한다. models.py의 날짜·금액 검증과 CategoryService.require가 각각 무엇을 검사하는지 적는다.
- [ ] 1회차 add 명령에서 날짜를 2026-02-30, 금액을 0, 카테고리를 nope로 한 번에 하나씩 바꾼다. 매번 바로 `echo $?`로 종료 코드를 기록하고 거래가 여전히 한 줄인지 확인한다.
- [ ] errors.py와 decorators.py의 handle_errors, log_execution, timed를 읽고 오류 메시지와 app.log에 남는 정보를 비교한다. tests/test_budget_app.py의 TestModels에 2000-02-29와 1900-02-29를 비교하는 테스트를 추가한다.

## 3회차 · 수정과 삭제가 파일에 미치는 영향 (55분)

```bash
practice_budget add -date 2026-12-02 -type expense -category transport -amount 1500 -memo 버스
practice_budget list -limit 1
practice_budget update -id 2 -amount 1800
practice_budget delete -id 2
practice_budget add -date 2026-12-03 -type income -category salary -amount 30000 -memo 용돈
```

- [ ] 각 명령 사이에 transactions.jsonl과 meta.json을 열어 바뀐 값을 기록한다.
- [ ] storage.py에서 reserve_ids, append, _rewrite_matching, atomic_open을 찾아 추가와 수정의 파일 쓰기 과정을 그린다.
- [ ] 마지막 ID가 3인 이유를 설명하고 TestStorageSafety의 두 테스트에서 손상된 줄과 쓰기 실패를 어떻게 재현하는지 찾는다.

## 4회차 · 월별 집계와 예산 경계값 테스트 (60분)

services.py의 iter_matching과 BudgetService.summarize를 따라가며 models.py의 TransactionFilter, formatters.py의 출력 처리를 확인한다. 예산 10,000원을 유지하고 아래 금액마다 `practice_budget update -id 1 -amount 7999`의 금액을 바꾼 뒤 `practice_budget summary -month 2026-12`를 실행한다.

| 지출 | 예상 상태 | 남은 예산 |
| ---: | --- | ---: |
| 7,999원 | 정상 | 2,001원 |
| 8,000원 | 주의 | 2,000원 |
| 10,000원 | 주의 | 0원 |
| 10,001원 | 초과 경고 | 0원 |

- [ ] 사용률 표시가 반올림될 수 있으므로 경고 문구와 실제 금액을 함께 확인한다. 수입 30,000원이 사용률 계산에서 제외되는지도 확인한다.
- [ ] TestCommands의 test_summary_budget_and_no_data를 참고해 네 경우를 subTest로 검증한다. 각 경우에 기존 거래를 수정해 지출이 누적되지 않게 한다.

## 5회차 · 데이터 이동과 중복 처리 (60분)

```bash
practice_budget backup
practice_budget export -out "$practice_dir/dec.csv" -month 2026-12
copy_dir=$(mktemp -d)
python3 -m budget_app -data-dir "$copy_dir" import -from "$practice_dir/dec.csv"
python3 -m budget_app -data-dir "$copy_dir" summary -month 2026-12
practice_budget recurring add -day 25 -type income -category salary -amount 5000 -memo 정기용돈
practice_budget recurring apply -month 2026-12
practice_budget recurring apply -month 2026-12
```

- [ ] CSV 복사본에서 거래 2건, 수입 30,000원, 지출 10,001원을 확인한다. 백업 파일 목록과 CSV 열을 비교해 예산을 복원하려면 무엇이 필요한지 적는다.
- [ ] CSV 사본에 금액이 잘못된 행을 추가해 새 임시 폴더로 가져온다. 정상 2건과 건너뛴 1건을 확인한다.
- [ ] 두 번째 반복 적용에서 추가 거래가 0건인지 확인하고 RecurringService.apply의 중복 판정 조건을 설명한다.

## 6회차 · 성능 측정과 마무리 (70분)

```bash
python3 tools/bench.py -n 10000
python3 tools/bench.py -n 100000
python3 -m unittest discover -s tests -v
```

- [ ] tools/bench.py가 생성한 임시 데이터로 전체 로드, 최근 목록, 월별 요약의 실행 시간과 최대 Python 힙 사용량을 표로 비교한다.
- [ ] JsonlFile.iter_parsed와 TransactionService.recent를 읽고 목록 출력 건수를 제한해도 파일을 얼마나 읽는지 설명한다. README 8장의 측정 환경과 차이를 기록한다.
- [ ] 추가한 테스트까지 모두 통과시키고 거래 처리 흐름도, 예산 검증표, 성능 비교표를 한 페이지로 정리한다. 마지막으로 가장 느린 작업 하나를 골라 개선 아이디어와 그 비용을 적는다.
