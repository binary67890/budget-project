# 나만의 용돈 기입장 (budget_app)

파일(JSONL) 기반 콘솔 가계부입니다. 표준 라이브러리만 사용하며 Python 3.10 이상에서 동작합니다.

- 거래 추가/목록/검색/수정/삭제, 월별 요약, 예산, 카테고리 관리, CSV 가져오기/내보내기
- 보너스: 백업(`backup`), 반복 내역(`recurring`), 테이블 정렬 출력, 원자적 저장(임시 파일 → rename)

## 1. 실행 방법

```bash
# 프로젝트 루트(budget_app 폴더가 있는 곳)에서
python -m budget_app <command> [options]

python -m budget_app -help            # 전체 명령 목록
python -m budget_app <command> -help  # 명령별 사용법 (예: summary -help)
```

설치할 패키지는 없습니다. 테스트 실행:

```bash
python -m unittest discover -s tests -v
```

### 옵션 표기 규칙

- 모든 옵션은 `-` 하나로 씁니다: `-help`, `-limit`, `-from`, `-to`, `-month`, `-data-dir` …
- 호환을 위해 `--limit` 처럼 써도 `-limit` 으로 처리됩니다.

### 공통 옵션 (명령 앞/뒤 어디든 가능)

| 옵션 | 설명 |
| --- | --- |
| `-data-dir DIR` | 데이터 폴더 (기본 `./data`, 환경변수 `BUDGET_APP_DATA_DIR` 로도 지정 가능) |
| `-verbose` | 실행 로그와 실행 시간을 화면(stderr)에 출력 |
| `-help`, `-h` | 사용법 출력 |

## 2. 저장 파일 위치 / 형식

기본 위치는 **현재 디렉터리의 `./data`** 이며, 형식은 **JSON Lines(UTF-8, 한 줄 = 레코드 1개)** 입니다.

| 파일 | 내용 | 레코드 예시 |
| --- | --- | --- |
| `transactions.jsonl` | 거래 내역 | `{"id":"TX-000012","type":"expense","date":"2024-01-15","amount":15000,"category":"food","memo":"점심","tags":["meal"]}` |
| `categories.jsonl` | 카테고리 | `{"name":"food"}` |
| `budgets.jsonl` | 월 예산 (월당 1건) | `{"month":"2024-01","amount":500000}` |
| `recurring.jsonl` | 반복 내역 규칙 | `{"id":"RC-0001","day":25,"type":"income","category":"salary","amount":3000000,"memo":"월급","tags":[]}` |
| `meta.json` | 마지막 발급 id 순번 (id 재사용 방지) | `{"last_tx_seq": 12}` |
| `app.log` | 실행 로그 (1MB × 3개 순환) | |
| `backups/backup-YYYYmmdd-HHMMSS/` | `backup` 명령으로 만든 사본 | |

거래 필드: `id`(유일, `TX-000001` 형식), `type`(`income`/`expense`), `date`(`YYYY-MM-DD`), `amount`(양의 정수),
`category`(등록된 카테고리), `memo`(선택), `tags`(선택, 목록), `recurring_id`(반복 규칙으로 생성된 경우만).

### 초기 실행 정책

- 데이터 폴더/파일이 없으면 자동으로 만들고 `[안내]` 메시지를 출력합니다.
- `categories.jsonl` 이 **처음 생성될 때** 기본 카테고리 `food, transport, rent, shopping, salary, etc` 를 등록합니다(안 A).
- 이후 사용자가 카테고리를 모두 지워 비어 있으면 `add` 를 막고 `category add` 를 먼저 하도록 안내합니다(안 B).

### 데이터 안전 장치

- **스트리밍 읽기**: 모든 조회(list/search/summary/export)는 제너레이터로 한 줄씩 읽습니다.
  `list -limit N` 은 `heapq.nlargest` 로 상위 N개만 메모리에 유지합니다.
- **추가**: 파일 끝에 append 후 `fsync`. 직전 쓰기가 중간에 끊겨 마지막 줄에 줄바꿈이 없으면 먼저 보정합니다.
- **수정/삭제**: 같은 폴더의 임시 파일에 전체를 다시 쓰고 `os.replace` 로 **원자적 교체**합니다.
  도중에 실패해도 원본은 그대로입니다.
- **손상된 줄**: `[경고]` 를 출력하고 건너뜁니다. 재작성할 때도 원문 그대로 보존합니다(데이터 유실 방지).
- **id**: `meta.json` 을 먼저 갱신한 뒤 저장하므로 중복되지 않으며, 삭제된 id 도 재사용하지 않습니다.
- 동시에 여러 프로세스가 같은 데이터 폴더에 쓰는 상황(파일 잠금)은 지원하지 않습니다.

## 3. 명령 요약

| 명령 | 사용법 | 입력 방식 |
| --- | --- | --- |
| add | `add` 또는 `add -date D -type T -category C -amount N [-memo M] [-tags a,b]` | 대화형(기본) / 옵션 |
| list | `list [-limit N]` (기본 20) | 옵션 |
| search | `search [-from D] [-to D] [-category C] [-type T] [-q 키워드] [-tag 태그] [-limit N]` | 옵션 |
| summary | `summary [-month YYYY-MM] [-top N]` (기본: 이번 달, TOP 5) | 옵션 |
| budget | `budget set -month M -amount N` / `budget get [-month M]` / `budget list` / `budget remove -month M` | 옵션 |
| category | `category add [-name C]` / `category list` / `category remove [-name C] [-replace C2]` | 대화형 / 옵션 |
| update | `update -id ID [-date] [-type] [-category] [-amount] [-memo] [-tags]` | **옵션 방식으로 고정** |
| delete | `delete -id ID` | 옵션 |
| import | `import -from FILE.csv [-create-categories]` | 옵션 |
| export | `export -out FILE.csv (-month M \| -from D -to D) [-category C] [-type T] [-force]` | 옵션 |
| backup | `backup` / `backup -list` | 옵션 |
| recurring | `recurring add` / `list` / `remove -id RC-0001` / `apply [-month M]` | 대화형 / 옵션 |

### update 방식 (고정: 옵션 기반, 안 A)

```bash
python -m budget_app update -id TX-000012 -amount 12000 -memo "저녁"
```

- 지정한 필드만 바뀌고 나머지는 유지됩니다. 하나도 지정하지 않으면 오류입니다.
- `-memo ""`, `-tags ""` 처럼 빈 문자열을 주면 해당 값을 비웁니다.
- id 는 `TX-000012`, `tx-12`, `12` 모두 같은 거래를 가리킵니다.
- 없는 id 는 `[오류] 존재하지 않는 거래 id입니다` 를 출력하고 종료 코드 3으로 끝납니다.

## 4. 주요 명령 예시

```text
$ python -m budget_app add
날짜(YYYY-MM-DD, 엔터=2024-01-15): 2024-01-15
타입(income/expense): expense
  (등록된 카테고리: food, transport, rent, shopping, salary, etc)
카테고리: food
금액(양수): 15000
메모(선택): 점심
태그(쉼표로 구분, 없으면 엔터): meal
[저장 완료] id=TX-000012

$ python -m budget_app add
날짜(YYYY-MM-DD, 엔터=2024-01-15): 2024-13-40
[오류] 날짜 형식이 올바르지 않습니다 (YYYY-MM-DD): '2024-13-40'
[힌트] 예: 2024-01-15
날짜(YYYY-MM-DD, 엔터=2024-01-15):          ← 올바른 값이 들어올 때까지 재입력

$ python -m budget_app list -limit 3
ID        | 날짜       | 타입    | 카테고리  |      금액 | 메모 | 태그
----------+------------+---------+-----------+-----------+------+-----
TX-000012 | 2024-01-15 | expense | food      |    15,000 | 점심 | meal
TX-000011 | 2024-01-14 | income  | salary    | 3,000,000 |      |
TX-000010 | 2024-01-12 | expense | transport |    20,000 |      |
(최신순 3건 표시, -limit 으로 개수 조절)

$ python -m budget_app search -from 2024-01-01 -to 2024-01-31 -category food -q 점심

$ python -m budget_app budget set -month 2024-01 -amount 500000
[저장 완료] 2024-01 예산 500,000원

$ python -m budget_app summary -month 2024-01 -top 3
[2024-01 월별 요약]
총 수입 : 3,000,000원
총 지출 :   215,000원
잔액    : 2,785,000원
거래 건수: 6건
예산: 500,000원 (사용률 43.0%, 남은 예산 285,000원)

지출 TOP 3
1) rent       150,000원  (69.8%)
2) food        45,000원  (20.9%)
3) transport   20,000원  (9.3%)

$ python -m budget_app category add
카테고리명: hobby
[저장 완료] category=hobby

$ python -m budget_app category remove -name food
[오류] 'food' 카테고리를 사용하는 거래 3건, 반복 규칙 0건이 있어 삭제할 수 없습니다.
[힌트] 대체 카테고리를 지정하세요. 예: category remove -name food -replace etc

$ python -m budget_app category remove -name food -replace etc
[삭제 완료] category=food
  거래 3건, 반복 규칙 0건을 'etc' 로 옮겼습니다.

$ python -m budget_app delete -id TX-000099
[오류] 존재하지 않는 거래 id입니다: TX-000099
[힌트] 'list' 또는 'search' 명령으로 id를 확인하세요.

$ python -m budget_app export -out export.csv -month 2024-01
[완료] export.csv (12 records)

$ python -m budget_app import -from import.csv
[완료] imported=5, skipped=0

$ python -m budget_app recurring add -day 25 -type income -category salary -amount 3000000 -memo 월급
$ python -m budget_app recurring apply -month 2024-02     # 같은 월에 다시 실행해도 중복 생성 안 됨

$ python -m budget_app backup
[백업 완료] data/backups/backup-20240115-213000
```

- 예산 사용률 80% 이상이면 `[주의]`, 초과하면 `[경고]` 를 출력합니다(summary, budget get/set, 지출 add/update 직후).
- 데이터가 없는 달의 summary 는 `[데이터 없음]` 을 출력합니다.
- 백업 복구: 원하는 `backups/backup-*/` 폴더의 파일을 데이터 폴더로 복사하면 됩니다.

## 5. import / export CSV 스키마

UTF-8(BOM 있어도 허용), **헤더 포함**, 쉼표 구분.

| column | required | 설명 |
| --- | --- | --- |
| date | Y | `YYYY-MM-DD` |
| type | Y | `income` / `expense` |
| category | Y | 등록된 카테고리 (`-create-categories` 사용 시 자동 등록) |
| amount | Y | 양의 정수 (`15,000` 처럼 따옴표로 감싼 쉼표 표기 허용) |
| memo | N | 문자열 |
| tags | N | 쉼표(,) 구분 문자열 — 필드 안에 쉼표가 있으므로 `"a,b"` 처럼 따옴표로 감쌉니다 |

```csv
date,type,category,amount,memo,tags
2024-01-15,expense,food,15000,점심,meal
2024-01-20,expense,rent,150000,월세,"고정비,house"
2024-01-25,income,salary,3000000,,
```

- **import**: 한 행씩 검증하고, 오류 행은 건너뛰며 `n행: 사유` 를 출력합니다. 유효한 행만 한 번에 저장합니다.
  같은 파일을 두 번 가져오면 중복으로 등록되니 주의하세요.
- **export**: `-month` 또는 `-from`/`-to` 중 하나 이상이 필수입니다. 저장 순서(추가 순)로 스트리밍하여 씁니다.
  대상 파일이 이미 있으면 `-force` 없이는 덮어쓰지 않습니다. export 결과는 그대로 import 할 수 있습니다.

## 6. 오류 처리와 종료 코드

오류는 스택트레이스 없이 `[오류] 원인` + `[힌트] 해결 방법` 으로 stderr 에 출력합니다.

| 코드 | 의미 |
| --- | --- |
| 0 | 정상 종료 |
| 1 | 입력 검증 실패, 중복/충돌 등 일반 오류 |
| 2 | 명령/옵션 사용법 오류 |
| 3 | 없는 데이터 (id, 카테고리, 파일, 예산) |
| 4 | 파일 입출력/권한/인코딩 오류 |
| 130 | Ctrl+C 로 중단 |

## 7. 구조

```
budget_app/
├── __main__.py    # python -m budget_app 진입점
├── cli.py         # CLI 계층: argparse(-옵션), 대화형 입력, 출력, 명령 디스패치
├── services.py    # 서비스 계층: 거래/카테고리/예산/CSV/반복내역/백업 비즈니스 규칙
├── storage.py     # 저장소 계층: JSONL 스트리밍 읽기, append, 원자적 재작성
├── models.py      # 모델 계층: dataclass(Transaction, Budget, RecurringRule, TransactionFilter, MonthlySummary) + 검증
├── formatters.py  # 출력 포맷: 한글 폭을 고려한 테이블 정렬, 금액 표기
├── decorators.py  # 공통 관심사: handle_errors / log_execution / timed
└── errors.py      # 예외 계층(원인 + 힌트)과 종료 코드
tests/
└── test_budget_app.py
```

- **CLI** 는 입력/출력만, **서비스** 는 규칙만, **저장소** 는 파일만 다룹니다. 서비스는 파일 형식을 모르고,
  저장소는 비즈니스 규칙을 모릅니다.
- **제너레이터**: `TransactionRepository.iter_all()` 이 한 줄씩 `yield` 하고, `TransactionService.iter_matching()`
  이 그 위에 조건 필터를 겹칩니다. summary/export 는 이 흐름을 그대로 소비하므로 거래가 많아도 메모리는 일정합니다.
- **데코레이터**: 명령 핸들러는 `@log_execution @timed` 로 실행 로그/시간을 남기고, `main()` 은 `@handle_errors`
  로 모든 예외를 메시지 + 종료 코드로 바꿉니다. 핸들러 본문에는 try/except 나 로그 코드가 없습니다.
- **타입 힌트**: `TxType = Literal["income", "expense"]`, `parse_* (str) -> 정규화된 값`,
  `TransactionRepository.update(...) -> tuple[Transaction, Transaction] | None` 처럼 입출력 계약을 명시했습니다.
