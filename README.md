# 나만의 용돈 기입장 (budget_app)

파일(JSONL) 기반 콘솔 가계부입니다. 표준 라이브러리만 사용하며 Python 3.10 이상에서 동작합니다.

- 거래 추가/목록/검색/수정/삭제, 월별 요약, 예산, 카테고리 관리, CSV 가져오기/내보내기
- 보너스: 백업(`backup`), 반복 내역(`recurring`), 테이블 정렬 출력, 원자적 저장(임시 파일 → rename)

## 1. 실행 방법

```bash
# 프로젝트 루트(budget_app 폴더가 있는 곳)에서
python -m budget_app <command> [options]

python -m budget_app -help            # 전체 명령 목록
python -m budget_app <command> -help  # 명령별 사용법 + 자주 쓰는 입력 예시 (예: update -help)
```

```text
$ python -m budget_app update -help
...
예시:
  python -m budget_app update -id TX-000012 -amount 12000 -memo 저녁
  python -m budget_app update -id 12 -tags ""                 (태그 비우기, id 는 12 / tx-12 도 가능)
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

### 저장 포맷 선택: 왜 CSV 가 아니라 JSONL 인가

요구사항은 "JSONL 또는 CSV 중 1개" 입니다. 두 포맷 모두 **한 줄 = 레코드 1개** 라서 append·스트리밍이 가능하다는 공통점이 있고,
차이는 아래와 같습니다.

| 기준 | JSONL | CSV | 이 앱에서의 판단 |
| --- | --- | --- | --- |
| 자료형 | 숫자/문자열/목록/null 을 구분해 저장 (`"amount":15000`, `"tags":["a","b"]`) | 모든 값이 문자열. `tags` 같은 목록은 `"a,b"` 처럼 별도 규칙으로 인코딩 | `tags`(목록), `recurring_id`(선택 필드)가 있어 **JSONL 유리** |
| 스키마 변경 | 키 이름으로 읽으므로 필드 추가가 자유롭고 옛 레코드도 그대로 읽힘 | 헤더/열 순서가 고정. 열을 추가하면 기존 파일 전체를 다시 써야 함 | `recurring_id` 를 나중에 추가했지만 마이그레이션이 필요 없었음 → **JSONL 유리** |
| 특수문자 | 쉼표·따옴표·줄바꿈이 JSON 이스케이프로 항상 **한 줄** 안에 들어감 | 따옴표 규칙이 필요하고, 메모의 줄바꿈은 레코드가 **여러 줄**로 쪼개짐 | "한 줄 = 1건" 이 깨지지 않아야 손상 줄 격리·append 보정이 단순 → **JSONL 유리** |
| 손상 감지 | 줄 단위 `json.loads` 실패 = 그 줄만 손상으로 판단하고 건너뜀 | 따옴표 하나가 깨지면 이후 줄 전체가 잘못 파싱될 수 있음 | **JSONL 유리** |
| 파일 크기 | 매 줄마다 키 이름·id 반복 → 10만 건 약 11.0MB | 헤더 1회 → 같은 데이터 export 시 약 3.7MB (id 열 없음) | CSV 유리 (가계부 규모에선 문제 아님) |
| 사람/엑셀 친화성 | 텍스트 편집기로는 읽히지만 엑셀로 바로 열긴 불편 | 엑셀/구글 시트로 바로 열림 | CSV 유리 → 그래서 **교환용은 CSV(import/export)** 로 제공 |
| 파싱 비용 | `json.loads` (C 구현) | `csv.reader` (C 구현) | 비슷함. 실제 병목은 파싱이 아니라 검증 (8절) |

**결론**: 내부 저장소는 "구조 보존·스키마 확장·줄 단위 손상 격리" 가 중요하므로 **JSONL**, 사람이 열어 보거나 다른 프로그램과
주고받는 용도는 **CSV(import/export)** 로 역할을 나눴습니다. 서비스 계층은 파일 형식을 모르기 때문에(7절) 저장 포맷을 바꾸려면
`storage.py` 의 `JsonlFile` 만 교체하면 됩니다.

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

### 손상 데이터·import 오류 처리 정책 (요약)

| 상황 | 동작 | 데이터 보존 |
| --- | --- | --- |
| 저장 파일의 깨진 줄 | `[경고] transactions.jsonl 3번째 줄을 읽을 수 없어 건너뜁니다 (JSON 형식 오류)...` 출력 후 나머지 정상 처리 | 수정/삭제로 파일을 다시 쓸 때도 그 줄은 **원문 그대로** 남김 |
| 재작성 도중 실패(전원 차단, 예외) | 임시 파일만 버려지고 명령은 오류로 종료 | 원본 파일은 **한 글자도 바뀌지 않음** (`os.replace` 전이므로) |
| import 의 잘못된 행 | 그 행만 건너뛰고 `n행: 사유` 를 최대 10건 출력, 유효한 행은 한 번의 append 로 저장 | 행 단위 부분 성공 정책 (전체 롤백 아님). 실패한 행만 고쳐서 다시 import |

```text
$ python -m budget_app import -from in.csv
[건너뛴 행]
  - 3행: 날짜 형식이 올바르지 않습니다 (YYYY-MM-DD): '2024-13-01'
  - 4행: 등록되지 않은 카테고리입니다: hobby
  - 5행: 금액은 0보다 커야 합니다: '-3'
[힌트] 없는 카테고리를 자동 등록하려면 -create-categories 옵션을 사용하세요.
[완료] imported=1, skipped=3
  생성된 id: TX-000002 ~ TX-000002
```

### 백업과 복구

`backup` 은 `transactions.jsonl, categories.jsonl, budgets.jsonl, recurring.jsonl, meta.json` 5개 파일을
`data/backups/backup-YYYYmmdd-HHMMSS/` 로 복사합니다. 자동 삭제는 하지 않으므로 오래된 백업은 직접 지우면 됩니다.
`app.log` 는 백업 대상이 아니며 1MB × 3개로 자동 순환합니다.

```bash
python -m budget_app backup                 # [백업 완료] data/backups/backup-20240115-213000
python -m budget_app backup -list           # 최신순 목록

# 복구: 현재 상태도 한 번 더 백업해 둔 뒤, 원하는 백업의 파일을 데이터 폴더로 덮어씁니다.
python -m budget_app backup
cp data/backups/backup-20240115-213000/*.jsonl data/backups/backup-20240115-213000/meta.json data/
python -m budget_app list -limit 5          # 복구 결과 확인
```

`meta.json` 까지 함께 복구해야 id 순번이 백업 시점과 맞습니다. (`meta.json` 이 없거나 깨져 있으면 거래 파일을 훑어 가장 큰
id 다음 번호부터 발급하므로 id 가 중복되지는 않습니다.)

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
[힌트] 대체 후보: transport, rent, shopping, salary, etc. 예: category remove -name food -replace etc

$ python -m budget_app category remove -name food -replace etc
[삭제 완료] category=food
  거래 3건, 반복 규칙 0건을 'etc' 로 옮겼습니다.

$ python -m budget_app category remove          # 대화형: 사용 중이면 그 자리에서 대체 카테고리를 묻는다
삭제할 카테고리명: food
[오류] 'food' 카테고리를 사용하는 거래 3건, 반복 규칙 0건이 있어 삭제할 수 없습니다.
[힌트] 대체 후보: transport, rent, shopping, salary, etc. 예: category remove -name food -replace etc
대체 카테고리(엔터=취소): etc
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

- 데이터가 없는 달의 summary 는 `[데이터 없음]` 을 출력합니다.
- 백업 복구 절차는 2절 "백업과 복구" 를 참고하세요.

### 예산 경고 기준

| 사용률 (해당 월 지출 ÷ 예산) | 출력 | 출력되는 곳 |
| --- | --- | --- |
| 80% 미만 | `예산: 500,000원 (사용률 43.0%, 남은 예산 285,000원)` | summary, budget get (budget list 는 상태 `정상`) |
| 80% 이상 ~ 100% 이하 | 위 줄 + `[주의] 예산의 85.0%를 사용했습니다.` | 위 + budget set, 지출 add/update, recurring apply 직후 (budget list 는 `주의`) |
| 100% 초과 | 위 줄 + `[경고] 예산을 10,000원 초과했습니다! 지출을 점검하세요.` | 위와 동일 (budget list 는 `초과`) |

```text
$ python -m budget_app budget set -month 2024-01 -amount 20000
[저장 완료] 2024-01 예산 20,000원
  (이전 예산 40,000원 을 교체했습니다)
[2024-01] 예산: 20,000원 (사용률 150.0%, 남은 예산 0원)
[경고] 예산을 10,000원 초과했습니다! 지출을 점검하세요.
```

기준값은 `formatters.py` 의 `BUDGET_WARN_RATE = 80.0` 상수 하나로 관리합니다.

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

**따옴표/특수문자 규칙** (표준 `csv` 모듈, RFC 4180 방식)

| 값 | CSV 에 쓰는 법 | 설명 |
| --- | --- | --- |
| `점심, "김밥"` (쉼표 + 따옴표) | `"점심, ""김밥"""` | 쉼표가 있으면 전체를 `"` 로 감싸고, 안의 `"` 는 `""` 로 두 번 씁니다 |
| `15,000` (금액) | `"15,000"` | 쉼표 표기 금액은 따옴표로 감싸면 허용 |
| 태그 `meal`, `lunch` | `"meal,lunch"` | 태그 목록은 쉼표로 이어 붙인 한 칸 |
| 빈 메모/태그 | (빈칸) | `...,3000000,,` |
| 엑셀에서 저장한 UTF-8 (BOM 포함) | 그대로 | 첫 헤더의 BOM(`\ufeff`)은 자동 제거 (`utf-8-sig` 로 읽음) |

```text
$ python -m budget_app export -out out.csv -month 2024-01
$ cat out.csv
date,type,category,amount,memo,tags
2024-01-15,expense,food,15000,"점심, ""김밥""","meal,lunch"
```

export 는 위 규칙대로 자동으로 따옴표를 붙이므로, export 한 파일을 import 하면 메모·태그가 그대로 복원됩니다.

- **import**: 한 행씩 검증하고, 오류 행은 건너뛰며 `n행: 사유` 를 출력합니다. 유효한 행만 한 번에 저장합니다.
  같은 파일을 두 번 가져오면 중복으로 등록되니 주의하세요.
- **export**: `-month` 또는 `-from`/`-to` 중 하나 이상이 필수입니다. 저장 순서(추가 순)로 스트리밍하여 씁니다.
  대상 파일이 이미 있으면 `-force` 없이는 덮어쓰지 않습니다. export 결과는 그대로 import 할 수 있습니다.

## 6. 오류 처리와 종료 코드

오류는 스택트레이스 없이 `[오류] 원인` + `[힌트] 해결 방법` 으로 stderr 에 출력합니다.

| 코드 | 의미 | 대표 사례 |
| --- | --- | --- |
| 0 | 정상 종료 | 모든 정상 실행, import 에서 일부 행만 건너뛴 경우 |
| 1 | 입력 검증 실패, 중복/충돌 등 일반 오류 | `export` 대상 파일이 이미 있음, 사용 중인 카테고리 삭제, 금액 0 |
| 2 | 명령/옵션 사용법 오류 | `list -limit 0`, 필수 옵션 누락, 모르는 명령 |
| 3 | 없는 데이터 (id, 카테고리, 파일, 예산) | `delete -id TX-000099`, 등록 안 된 카테고리, 없는 CSV |
| 4 | 파일 입출력/권한/인코딩 오류 | 데이터 폴더 권한 없음, UTF-8 이 아닌 CSV, 디스크 가득 참 |
| 130 | Ctrl+C 로 중단 | 대화형 입력 중 Ctrl+C |

자주 보는 오류 메시지 (실제 출력):

```text
$ python -m budget_app delete -id TX-000099                     # 종료 코드 3
[오류] 존재하지 않는 거래 id입니다: TX-000099
[힌트] 'list' 또는 'search' 명령으로 id를 확인하세요.

$ python -m budget_app add -date 2024-01-15 -type expense -category nope -amount 1   # 3
[오류] 등록되지 않은 카테고리입니다: nope
[힌트] 등록된 카테고리: food, transport, rent, shopping, salary, etc / 새로 등록: python -m budget_app category add -name nope

$ python -m budget_app export -out out.csv -month 2024-01        # 1
[오류] 이미 파일이 존재합니다: out.csv
[힌트] 덮어쓰려면 -force 옵션을 추가하세요.

$ python -m budget_app list -limit 0                             # 2
usage: python -m budget_app list [-data-dir DIR] [-verbose] [-help] [-limit N]
[오류] 명령 인자가 올바르지 않습니다: argument -limit: 1 이상이어야 합니다: '0'
[힌트] 'python -m budget_app list -help' 로 사용법을 확인하세요.

$ python -m budget_app import -from euc-kr.csv                   # 4
[오류] CSV 파일이 UTF-8 인코딩이 아닙니다: euc-kr.csv
[힌트] UTF-8로 다시 저장하세요 (엑셀: 'CSV UTF-8(쉼표로 분리)' 형식).
```

예상하지 못한 예외도 스택트레이스 대신 `[오류] 예기치 못한 오류가 발생했습니다 (타입: 내용)` 한 줄로 바꾸고 종료 코드 1을 돌려줍니다.
자세한 흐름은 `-verbose` 또는 `data/app.log` 로 확인합니다.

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
tools/
└── bench.py       # 대용량(기본 10만 건) 성능 측정 스크립트 (8절)
```

### 호출 흐름 (의존 방향은 항상 위 → 아래)

```text
 python -m budget_app summary -month 2024-01
        │
 __main__.py ── sys.exit(main())
        │
 cli.py   main()  ◀── @handle_errors : 예외 → [오류]/[힌트] + 종료 코드
        │  argparse 로 해석 → App.open() 으로 저장소·서비스 조립
        │  cmd_summary(app, args)  ◀── @log_execution → @timed
        ▼
 services.py   BudgetService.summarize("2024-01", 5)      ← 규칙: 월 필터, 합계, TOP N
        │  for tx in repo.iter_all():  (제너레이터 소비)
        ▼
 storage.py    TransactionRepository.iter_all() → JsonlFile.iter_parsed() → 한 줄씩 yield
        │                                             │
        ▼                                             ▼
 models.py     Transaction.from_dict() (검증)     data/transactions.jsonl
        │
        ▲ MonthlySummary 반환
 formatters.py  format_summary() → 문자열 → cli 가 print
```

- 모듈 의존 관계 (import 하는 대상, 순환 없음):

  | 모듈 | import 하는 내부 모듈 |
  | --- | --- |
  | `errors` | 없음 (바닥) |
  | `models` | `errors` |
  | `storage` | `models`, `errors` |
  | `formatters` | `models` |
  | `decorators` | `errors`, `formatters` |
  | `services` | `storage`, `models`, `errors` |
  | `cli` | 전체 (조립 담당) |

  아래 계층은 위 계층을 모르므로 역방향 import 가 없고, 저장소를 바꿔도 `services` 위쪽은 영향을 받지 않습니다.

### 클래스별 책임

| 계층 | 클래스 | 입력 → 출력 | 책임 |
| --- | --- | --- | --- |
| 모델 | `Transaction` | dict ↔ 불변 객체 | 거래 1건, `from_dict` 에서 모든 필드 검증 |
| 모델 | `Budget`, `RecurringRule` | dict ↔ 불변 객체 | 월 예산 / 반복 규칙 |
| 모델 | `TransactionFilter` | CLI 문자열 → 조건 객체, `matches(tx) -> bool` | search/export 조건 |
| 모델 | `MonthlySummary` | 집계 결과 값 객체 | summary 출력용 데이터 |
| 저장소 | `JsonlFile` | 경로 → 줄 단위 yield / append / 원자적 rewrite | 파일 형식(JSONL)을 아는 유일한 곳 |
| 저장소 | `TransactionRepository` | id·변경 함수 → 저장된 `Transaction` | 거래 CRUD, id 발급(`meta.json`) |
| 저장소 | `CategoryStore`, `BudgetStore`, `RecurringStore` | 이름/월/규칙 → 레코드 | 각 파일 CRUD |
| 저장소 | `Storage` | 데이터 폴더 → 저장소 묶음 + `InitReport` | 초기 파일·기본 카테고리 생성 |
| 서비스 | `TransactionService` | CLI 값 → 검증된 `Transaction` | 생성/조회/검색/수정/삭제 규칙 |
| 서비스 | `CategoryService` | 이름 → 이름 | 등록 확인, 사용 중 삭제 차단·대체 이동 |
| 서비스 | `BudgetService` | 월 → `Budget`, `MonthlySummary` | 예산, 월 지출 합계, 요약 |
| 서비스 | `CsvService` | CSV 경로 ↔ 거래 | import 행 검증·리포트, export 스트리밍 |
| 서비스 | `RecurringService` | 규칙·월 → 생성된 거래 | 반복 거래 생성(중복 방지) |
| 서비스 | `BackupService` | → 백업 폴더 경로 | 데이터 파일 복사/목록 |
| CLI | `App` | 데이터 폴더 → 서비스 묶음 | 의존성 조립(간단한 DI) |
| CLI | `KoArgumentParser` | argv → `Namespace` | `-옵션` 해석, 사용법 오류를 [오류]/[힌트] 로 |

- **CLI** 는 입력/출력만, **서비스** 는 규칙만, **저장소** 는 파일만 다룹니다. 서비스는 파일 형식을 모르고,
  저장소는 비즈니스 규칙을 모릅니다.
- **제너레이터**: `TransactionRepository.iter_all()` 이 한 줄씩 `yield` 하고, `TransactionService.iter_matching()`
  이 그 위에 조건 필터를 겹칩니다. summary/export 는 이 흐름을 그대로 소비하므로 거래가 많아도 메모리는 일정합니다.
- **데코레이터**: 명령 핸들러는 `@log_execution @timed` 로 실행 로그/시간을 남기고, `main()` 은 `@handle_errors`
  로 모든 예외를 메시지 + 종료 코드로 바꿉니다. 핸들러 본문에는 try/except 나 로그 코드가 없습니다.

  적용 순서 (데코레이터는 **아래쪽이 먼저 감싸고**, 실행은 **바깥쪽부터** 들어갑니다):

  ```text
  handle_errors( main( ... log_execution( timed( cmd_xxx ) ) ) )

  1. handle_errors  : main 전체를 try 로 감쌈 (가장 바깥)
  2. log_execution  : "실행 시작: cmd_add" 기록
  3. timed          : 타이머 시작
  4. cmd_add 본문 실행 ── 예외 발생 시 ─┐
  5. timed          : finally 에서 "실행 시간: cmd_add 3.21ms" 기록 (성공/실패 모두)
  6. log_execution  : "실행 완료 -> 0" 또는 "실행 실패 (NotFoundError)" 기록 후 예외를 그대로 다시 던짐
  7. handle_errors  : 예외를 [오류]/[힌트] 출력 + 종료 코드(예: 3)로 변환
  ```

  `log_execution`/`timed` 는 예외를 **삼키지 않고** 기록만 하므로, 실패한 명령도 로그와 실행 시간이 남고
  최종 처리는 한 곳(`handle_errors`)에서만 일어납니다.
- **타입 힌트**: `TxType = Literal["income", "expense"]`, `parse_* (str) -> 정규화된 값`,
  `TransactionRepository.update(...) -> tuple[Transaction, Transaction] | None` 처럼 입출력 계약을 명시했습니다.

  ```python
  # 타입 힌트 없이: "없으면 뭘 돌려주지?", "type 에 'Expense' 를 넣어도 되나?" 를 본문을 읽어야 안다
  def update(self, tx_id, change):
      ...

  # 타입 힌트 적용 (storage.py / models.py)
  TxType = Literal["income", "expense"]

  def update(
      self, tx_id: str, change: Callable[[Transaction], Transaction]
  ) -> tuple[Transaction, Transaction] | None:   # (수정 전, 수정 후), 없으면 None
      ...

  # 호출하는 쪽(services.py)은 None 처리를 잊으면 mypy 가 알려 준다
  result = self.repo.update(tx_id, lambda tx: tx.with_changes(**parsed))
  if result is None:
      raise _tx_not_found(tx_id)
  old, new = result
  ```

  `Literal` 덕분에 `Transaction(type="Expense", ...)` 같은 오타는 실행 전에 정적 검사기에서 잡히고,
  `ParamSpec` 을 쓴 데코레이터(`Callable[P, R] -> Callable[P, R]`)는 감싼 함수의 시그니처를 그대로 보존합니다.

## 8. 대용량 데이터(10만 건) 성능과 한계

### 측정 결과

`python tools/bench.py` (기본 10만 건, `-n 300000` 처럼 건수 지정 가능)로 직접 재현할 수 있습니다.
시간은 tracemalloc 을 끈 상태에서, 메모리는 tracemalloc 으로 따로 잰 파이썬 힙 최대치입니다.
(WSL2 / Python 3.10.12 기준, 장비에 따라 시간은 달라집니다)

| 작업 | 10만 건 (11MB) | 30만 건 (33MB) | 최대 메모리 |
| --- | ---: | ---: | ---: |
| 기준선: 전체를 리스트로 로드 `list(iter_all())` | 0.89s | 2.93s | **34.9MB → 104.9MB** (건수에 비례) |
| `list -limit 20` (heapq 상위 N) | 0.94s | 2.70s | 0.1MB (일정) |
| `search -category food -limit 20` | 0.90s | 2.72s | 0.1MB (일정) |
| `summary -month 2024-06` | 0.87s | 2.71s | 0.0MB (일정) |
| `export -month 2024-06` | 0.89s | 2.75s | 0.2MB (일정) |
| `add` 1건 (append + fsync) | 0.00s | 0.00s | 0.0MB |
| `update` / `delete` 1건 (찾기 + 전체 재작성) | 2.2s | 6.7s | 0.1MB (일정) |

**스트리밍의 효과**: 전체 로드 방식이면 메모리가 건수에 비례해 늘지만(10만 건 35MB, 100만 건이면 약 350MB 예상),
제너레이터 + `heapq.nlargest` 방식은 건수와 무관하게 **0.1MB 수준으로 일정**합니다. 대신 **시간은 두 방식 모두 O(N)** 입니다.

### 병목 분석

1. **모든 조회가 전체 스캔(O(N))**: 인덱스가 없어서 `summary -month` 처럼 한 달치만 필요해도 파일 전체를 읽습니다.
   10만 건에 약 0.9초, 건수에 정비례(30만 건 2.7초)합니다.
2. **스캔 시간의 약 70%는 검증**: 10만 건 기준 파일 읽기 0.02s, `json.loads` 0.28s, `Transaction.from_dict` 검증 0.69s.
   앱이 직접 쓴 레코드도 매번 날짜·금액·카테고리를 다시 검증합니다(손상 줄 감지를 위한 의도된 비용).
3. **update/delete 는 2회 스캔 + 전체 재작성**: `find()` 로 존재 확인(1회) → 임시 파일에 전체를 다시 씀(1회 + 11MB 쓰기).
   1건을 고쳐도 비용은 파일 전체 크기에 비례하고, 교체 순간 디스크를 2배 사용합니다.
4. **숨은 전체 스캔**: 예산이 설정된 달에 지출을 `add` 하면 경고 확인(`monthly_expense`)을 위해 한 번 더 전체 스캔합니다.
   append 자체는 0ms 지만 명령 전체는 약 0.9초가 됩니다. `category remove -replace` 도 사용 건수 집계 + 재작성 2회입니다.
5. **`search` 를 `-limit` 없이 쓰면** 일치하는 모든 거래를 리스트로 모아 출력하므로 메모리가 결과 건수에 비례합니다.

### 개선 방안 (비용이 작은 순)

| 단계 | 방법 | 기대 효과 | 대가 |
| --- | --- | --- | --- |
| 1 | update/delete 의 사전 `find()` 제거, 재작성 중 일치 여부만 기록 | update/delete 2.2s → 약 1.2s | 없는 id 일 때도 재작성 비용 발생(변경 없으면 교체 생략으로 해결) |
| 2 | 날짜 접두어로 먼저 거르기: 줄 문자열에 `"date":"2024-06` 이 없으면 `json.loads`/검증 생략 | 월 단위 summary/export 수 배 빨라짐 | 직렬화 형식(키 순서·공백)에 의존 |
| 3 | 월별 파일 분할 `transactions/2024-06.jsonl` | 월 조회가 1/12 크기만 읽음, 수정도 해당 월 파일만 재작성 | 기간 검색은 여러 파일 순회, 날짜 변경 시 파일 간 이동 |
| 4 | 보조 인덱스/캐시: `id → (파일, 바이트 오프셋)`, 월별 합계 캐시 | id 조회·summary O(1) | 쓰기마다 인덱스 갱신, 불일치 시 재구축 로직 필요 |
| 5 | 추가 전용 로그 + 툼스톤(수정/삭제도 append) + 주기적 compaction | update/delete O(1) | 읽을 때 최신 버전 병합, compaction 명령 필요 |
| 6 | 표준 라이브러리 `sqlite3` 로 전환 (date/category 인덱스) | 조회 ms 단위, 트랜잭션·잠금 제공 | "파일(JSONL/CSV) 기반 저장" 이라는 과제 조건에서 벗어남 |

서비스 계층은 `TransactionRepository` 의 메서드(`iter_all`, `update`, `delete` …)만 사용하므로 1~5 는 저장소 계층 안에서,
6 은 같은 인터페이스의 새 저장소 클래스로 교체할 수 있습니다.

### 현재 구조의 한계

- **시간 복잡도**: 조회 O(N), 수정/삭제 O(N) I/O. 개인 가계부(연 수천 건) 규모에선 체감이 없지만, 100만 건(약 110MB)이면
  조회 약 9초, 수정 약 22초로 예상되어 대화형 사용이 어렵습니다.
- **동시성**: 파일 잠금이 없어 두 프로세스가 동시에 쓰면 나중에 끝난 재작성이 먼저 쓴 내용을 덮을 수 있습니다.
- **디스크**: 재작성 중 원본 + 임시 파일로 일시적으로 2배 공간이 필요합니다.
- **반복 검증**: 신뢰성(손상 줄 격리)을 위해 매 조회마다 전 레코드를 검증하는 비용을 감수하고 있습니다.
