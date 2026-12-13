# 자세한 설명: 데이터 흐름, 방법, 출처

저장소 첫 화면은 [../README.md](../README.md)입니다. 이 문서는 연구 저장소의 `study/README.md`를 그대로 옮긴 것입니다.

핀테크와 행동재무 기말 팀 프로젝트입니다. 네 출처가 언급한 종목의 가격·거래량 반응을 같은 규칙의 시장모형 이벤트 스터디로 분석하고, 규칙 기반 가상 매매 시뮬레이션을 덧붙였습니다.

| 시장 | 출처 | 매체 | 기간 |
|---|---|---|---|
| 미국 | Serenity(@aleabitoreddit), KawzInvests | X 글 | 2026-06-04 ~ 2026-12-06 |
| 한국 | 이세무사TV, 이승조TV | 유튜브 영상 (자동 자막) | 2026-06-04 ~ 2026-12-06 |

한국 두 채널에는 투자자별 순매수(개인·외국인·기관) 분석이 하나 더 있습니다.

## 같은 결과 재현 (인터넷 불필요)

준비물: [uv](https://docs.astral.sh/uv/) (Python 3.13과 고정된 패키지 버전을 `uv.lock`에서 자동 설치)

```bash
uv run python -m study run      # data/ 의 동결 자료로 표와 그림을 모두 다시 만든다
uv run python -m study verify   # 입력 파일과 결과 표의 해시를 제출본과 비교한다
```

`verify`는 두 가지 중 하나를 출력합니다.

- 연구 저장소(비공개, 모든 자료 있음): `OK: all inputs and 58 output tables match the submitted hashes`
- **공개 저장소(DataGuide 자료 없음)**: `OK: all checked inputs and 26 output tables match the submitted hashes. Korean part not run: DataGuide prices are not in this repository (README), 32 Korean tables not checked`

둘 다 검사한 표가 제출본과 똑같다는 뜻입니다. 공개 저장소에서는 미국 결과 26개 표만 검사하고, 한국 결과 32개 표는 검사하지 않았다고 따로 밝힙니다. 한국 자료가 없는 이유가 아니면(예: 미국 표 하나가 다름, 가격은 있는데 한국 표가 빠짐) `MISMATCH`로 멈춥니다 (`src/study/verify.py`).

## 공개 저장소와 연구 저장소의 차이

이 코드는 비공개 연구 저장소의 `study/` 폴더를 떼어 낸 것입니다. 아래 자료는 공개 저장소에 넣지 않았습니다. 그래서 공개 저장소에서는 **미국 분석 전체가 재현되고, 한국 분석은 자료를 직접 받아야 재현됩니다.**

| 빠진 것 | 이유 | 영향 | 재현하려면 |
|---|---|---|---|
| 한국 가격·투자자별 순매수 (`data/prices/kr_dg/`, `data/flows/kr_dg/`, 원본 엑셀 `data/raw/dataguide/`) | FnGuide DataGuide는 학교 계정으로 받은 유료 라이선스 자료라 다시 배포할 수 없다 | `run`이 한국 두 채널을 건너뛴다 (`run_manifest.json`의 `kr_skipped`). 한국 표 32개를 만들지 않고 `verify`는 검사 안 함으로 표시한다 | DataGuide 6에서 같은 항목·기간을 받아 `data/raw/dataguide/`에 두고 `python -m study collect dataguide` → `run` → `verify`. 받는 항목: 수정주가(종가)·수정시가·거래량·거래대금·시가총액·개인·외국인·기관계 순매수대금·원 종가, KOSPI·KOSDAQ 지수, 2025-10-01 ~ 2026-12-08, 종목 579개. 파일 해시가 `data/expected_hashes.json`의 `prices_kr_dg_manifest`·`flows_kr_dg_manifest`와 같아야 결과도 같다 |
| 유튜브 자막 원문 (`data/raw/youtube/<채널>/panel/`, `transcripts/`, `asr/`) | 유튜브 공식 API가 아닌 방법으로 모은 자동 자막이라 연구용으로만 쓰고 공개하지 않는다 | 한국 분석은 위 이유로 어차피 실행되지 않는다. 분류 결과(`data/manual/<채널>/`)와 영상 정보는 들어 있다 | 연구 저장소 열람 요청 |
| 출처별 신뢰도 (방향 일치율) | 계산이 이 코드가 아니라 웹 트래커(`tracker.markovgames.com`) 쪽에 있다 | 발표의 신뢰도 숫자는 이 코드로 재현되지 않는다 | 웹 사이트 연구 → 결과 화면 |
| 웹 트래커 코드, 주간 보고서 원본 | 과제와 무관한 제품 코드·자료다 | 없음 | 해당 없음 |

`data/prices/kr/`(Yahoo 한국 가격)는 DataGuide로 바꾸기 전 자료로, 기록용으로 남겨 두었고 `run`은 쓰지 않습니다. Yahoo 한국 가격은 2026-03-27에 많은 종목이 전날 종가를 그대로 갖고 있었고(직전 값 채우기), 2025-10-02·2026-04-01에는 수백 종목이 공식 종가와 달랐습니다. 그래서 공식 종가인 DataGuide로 바꿨고, 바꿔도 결론은 같았습니다 (가격 변화율 0.1%p 안팎 차이).

결과물 (`<source>` = `serenity`, `kawz`, `leesemusa`, `leeseungjo`; 네 출처에 같은 규칙을 적용):
- `outputs/tables/<source>/car_tests.csv`: 그룹 × 구간별 CAR 평균, 중앙값, t검정, Wilcoxon 부호순위 검정
- `outputs/tables/<source>/abnormal_volume_tests.csv`: 같은 구성의 비정상 거래량 검정
- `outputs/tables/<source>/caar_by_day.csv`: 일별 AAR, CAAR, 비정상 거래량
- `outputs/tables/<source>/events/*.csv`: 이벤트 목록 (포함 여부와 제외 사유)
- `outputs/tables/<한국 채널>/flows_tests.csv`, `flows_by_day.csv`: 투자자별 순매수 (DataGuide)
- `outputs/tables/compare_sources.csv`(미국), `compare_sources_kr.csv`(한국): 같은 그룹 × 시장 × 구간의 두 출처 결과를 나란히 (n, CAR 평균, t검정 p, Wilcoxon p). 그룹 비교이며 순위표가 아니다.
- `outputs/tables/strategy/`(미국), `strategy_kr/`(한국): 가상 매매 시뮬레이션 (가상 시뮬레이션, 투자 권유 아님)
  - `trades.csv`: 출처 × 규칙별 모든 가상 거래 (진입·청산일, 비용 차감 수익률, 같은 날 시장 지수)
  - `summary.csv`: 출처 × 규칙 × 기간(train/test) 지표와 위약(placebo) 분포
  - `selection.csv`: 출처별로 train에서 고른 규칙의 train·test 결과
- `outputs/figures/<source>/*.png`: CAAR 곡선, 비정상 거래량 곡선; `outputs/figures/strategy/equity_<source>.png`: 고른 규칙의 누적 수익률 (train vs test). 그림은 OS마다 바이트가 달라 해시 비교 대상이 아님
- `outputs/run_manifest.json`: 출처별 단계 표본 수, 제외 사유별 수, 건너뛴 한국 출처(`kr_skipped`), 매개변수, 시뮬레이션 설정, 패키지 버전

## 데이터 흐름

| 단계 | 명령 (팀이 실행, 인터넷 필요) | 동결된 결과 (`data/`) |
|---|---|---|
| 1. 원문 수집 | `python -m study collect serenity --since 2026-06-04 --until 2026-12-06` | `raw/serenity/trackserenity/` 일별 HTML 165개 + `MANIFEST.json`(파일별 SHA-256) |
| 1b. 비교 원문 (미국) | `python -m study collect kawz --since 2026-06-04 --until 2026-12-06` | `raw/kawz/teapaw/pages/NNNN.html` (타임라인+답글 페이지, 커서는 `MANIFEST.json`) |
| 1c. 비교 원문 (한국) | `python -m study collect youtube --channel leesemusaTV --since 2026-06-04 --until 2026-12-06` (leeseungjotv도 같음): 영상 목록·정보. 자막은 `collect youtube-panel --downloads <폴더>` (아래 출처 참고) | `raw/youtube/<채널>/listing/`, `info/`, `panel/`(공개 저장소에는 없음) + `MANIFEST.json` |
| 2. 정형화 | (분류: Claude 초안 → 2차 판정 → 사람 검토) `python -m study labels consolidate` | `manual/serenity_labels_draft.jsonl`, `manual/serenity_review_decisions.jsonl` |
| 2b. 정형화 (Kawz, 한국) | `python -m study labels consolidate --source kawz` (한국: `labels prepare`로 후보 묶음 → 1차 분류 → 2차 판정 → `consolidate --source leesemusa` 등) | `manual/<source>/labels_draft.jsonl`, `review_decisions.jsonl`, `review_questions.jsonl` |
| 3. 종목 매핑 | 미국: `python -m study collect meta` (Kawz: `--source kawz`). 한국: `python -m study collect krx` | `raw/yahoo_meta.json`, `raw/yahoo_meta_kawz.json` (Yahoo 상장 거래소·법인명), `raw/krx/` (KRX KIND 상장사 목록) |
| 4. 가격 | `python -m study collect prices --start 2025-10-01 --end 2026-12-08` | `prices/us/*.csv` (시가·원종가·수정종가·거래량) + `MANIFEST.json` |
| 4b. 가격 (Kawz 추가분) | `python -m study collect prices --source kawz --start 2025-10-01 --end 2026-12-08` | `prices/us_kawz/*.csv` + `MANIFEST.json`: `prices/us`에 없는 Kawz 종목만 (Serenity 동결본은 그대로) |
| 4c. 가격·순매수 (한국) | DataGuide 6에서 엑셀로 받아 `raw/dataguide/`에 둔 뒤 `python -m study collect dataguide` (인터넷 불필요) | `prices/kr_dg/`, `flows/kr_dg/` + `MANIFEST.json` (공개 저장소에는 없음) |
| 5. 분석 | `python -m study run` (인터넷 불필요) | `outputs/` |

수집 명령은 이미 받은 파일을 다시 받지 않습니다. 그래서 동결 자료는 바뀌지 않습니다. `run`은 시작할 때 원본 파일의 해시를 확인하고, 하나라도 다르면 멈춥니다.

## 방법 요약
- **이벤트일 t0:** 게시 후 첫 종가가 나오는 거래일. 뉴욕 16:00 이전 게시면 당일, 이후·휴장일이면 다음 거래일.
- **본 표본:**
  - 작성자 본인의 투자 주장(`thesis`)이고 미국 거래소 상장 종목.
  - 같은 종목에 대한 직전 투자 주장이 15거래일 안에 없을 것. 같은 종목의 사건 기간이 겹치지 않는 간격.
- **시장모형:** 추정 기간 [-120, -21], 사건 기간 [-5, +10]. 시장 지수는 S&P 500 (강건성 확인은 QQQ).
- **수익률과 결측 처리:**
  - 수익률은 수정종가로만 계산하고 원종가와 섞지 않는다.
  - 결측 가격은 보간하지 않는다. 거래량이 0인 날은 거래가 없던 날로 보고 결측 처리한다.
  - 추정 기간 자료가 60일 미만이거나 사건 기간에 결측이 있으면 그 이벤트를 제외하고 사유를 기록한다.
- **비정상 거래량:** log(1+거래량) − 추정 기간 평균.
- **강건성 분석:**
  - 엄격한 첫 언급: 20거래일 안에 어떤 형태로든 언급이 없을 것
  - 모든 투자 주장 날짜: 겹침 허용
  - 확신도 높은 분류만
  - 시장 지수를 QQQ로 바꿈
- **두 번째 출처 (KawzInvests):** 위와 같은 규칙. 답글·인용도 작성자 본인 글이면 Serenity와 같이 포함한다.
- **가상 매매 시뮬레이션 (`strategy.py`, 가상 시뮬레이션, 투자 권유 아님):**
  - 신호: 본 표본의 긍정 투자 주장 첫 언급 이벤트 중 이벤트 스터디에 포함된 것 (출처별).
  - 진입: 게시 시각 이후 첫 정규장 시가. 뉴욕 09:30 전 게시 → 당일 시가, 09:30 이후·장 마감 후·휴장일 → 다음 거래일 시가.
  - 가격: 수정 가격만 쓴다. 수정 시가 = 시가 × (그날 수정종가 / 원종가). 거래량 0이거나 가격이 없는 날에는 진입·청산하지 않는다.
  - 규칙: R1 매수 후 1·5·10거래일 보유(마지막 날 종가 청산). R2 같은 보유이되 t0 비정상 거래량(추정 기간 평균 기준, t0 종가에 알 수 있음) > 기준값일 때만, t0+1 시가 진입. R3 가상 공매도: t0 비정상 수익률 > 기준값이면 t0+1 시가에 공매도, 5거래일 뒤 종가에 상환.
  - 비용: 미국 한쪽 10bp (매수·매도 각각 차감). 한국은 아래 한국 절.
  - 기간: t0 기준 train 2026-06-04~09-30, test 2026-10-01~끝. 규칙·보유기간·기준값은 train에서만 고른다 (train 평균 순수익률 최대, 거래 20건 이상). test는 표본 외 결과다. 모든 규칙의 두 기간 결과도 함께 낸다.
  - 비교: 같은 진입일·보유기간의 시장 지수 수익률 (미국 ^GSPC, 한국 상장 시장 지수), 그리고 위약 검정(같은 종목, 투자 주장 전후 [-5,+10]일을 뺀 같은 기간의 무작위 진입일, 시드 20261210, 1,000회 → 평균 거래 수익률 분포에서 실제 평균의 백분위).
  - 지표: 거래 수, 평균·중앙값 순수익률, 이익 거래 비율, 지수 대비 초과, t값, 단순 합계와 복리 누적(청산일 순서, 거래별 동일 비중, 거래 기간이 겹침), 복리 곡선의 최대 낙폭.
- **한국 두 채널 (미국과 다른 점만):**
  - 표본: 일반 업로드 영상 (이세무사TV 273개, 이승조TV 117개). 라이브 다시보기는 뺀다. 자막이 있는 영상은 352/390개.
  - 이벤트일 t0: 거래일 15:30 KST 이전 공개면 그날, 이후·휴장일이면 다음 거래일.
  - 시장모형: 종목이 상장된 시장의 지수 (KOSPI, KOSDAQ). 거래일은 KOSPI 지수가 있는 날.
  - 이세무사는 채널 소속 연구원·출연자의 의견도 채널 의견으로 센다. 진행자 본인 의견만 따로 본 강건성 그룹이 `robust_host_only_positive`다.
  - 이승조TV에서 "오른 종목을 팔고 갈아타라"고 할 때 파는 쪽 종목은 중립으로 분류했다. 하락 근거를 함께 말하면 부정이다.
  - 가상 매매 비용: 매수 0bp, 매도 25bp (`KR_COSTS`, 거래세·수수료 근사).
  - 투자자별 순매수 (`flows.py`): 그날 투자자 유형별 순매수대금 ÷ 그 종목의 그날 거래대금에서 추정 기간 [-120, -21] 평균을 뺀 값. 가격 분석과 같은 이벤트·같은 0일이고, 빠진 날은 채우지 않고 그 이벤트를 뺀다. 투자자 유형 전체의 매매이며, 시청자가 샀다는 증거는 아니다.
- **분류 신뢰도:** 출처마다 무작위 100행을 독립 재분류해 일치도(κ)를 쟀다 (역할 / 투자 주장 여부 / 의견 방향).
  - Serenity 0.79 / 0.83 / 0.78, KawzInvests 0.87 / 0.91 / 0.89
  - 이세무사 0.74 / 0.74 / 0.71, 이승조TV 0.69 / 0.70 / 0.71 (약한 권유를 투자 주장으로 넓게 센 쪽으로 쏠림)

자세한 경과와 결정 근거: [progress.md](progress.md), 분류 기준: [codebook.md](codebook.md), 한국 결과: [2026-12-12-korea-results.md](2026-12-12-korea-results.md), 미국 중간 결론: [2026-12-11-interim-conclusion.md](2026-12-11-interim-conclusion.md), 설계: [2026-12-09-study-design.md](2026-12-09-study-design.md).

## 데이터 출처와 한계
- 원문은 공개 아카이브 trackserenity.com에서 수집했다 (robots.txt 허용). 구독자 전용 글과 아카이브가 놓친 글은 포함되지 않는다.
- KawzInvests(X)는 공개 미러 teapaw.org의 `with_replies` 타임라인에서 수집했다 (robots.txt 허용 경로만, /search·/hashtag 접근 안 함). 구독자 전용 글은 보이지 않는다.
- 유튜브 영상 정보(한국어 제목, 공개 시각)는 yt-dlp로 받았다. 자막은 처음에 youtube-transcript-api로 받다가 요청이 막혀(IpBlocked) 이세무사 48개만 받았고, 나머지는 크롬에서 영상마다 유튜브의 "스크립트 표시" 화면을 열어 보이는 자동 자막을 그대로 저장했다 (사람이 옮겨 적지 않음, `collect youtube-panel`). 두 경우 모두 유튜브 자동 자막이라 글은 같고 줄 나눔만 다르다. 채널 회원 전용 영상과 자막이 없는 영상은 `MANIFEST.json`에 실패로 기록한다. 기간은 UTC 업로드 날짜 기준이다. 로컬 받아쓰기(Whisper, `collect youtube-asr`) 코드는 예비용으로 남겼고 결과에는 쓰지 않았다.
- 미국 가격은 Yahoo Finance(yfinance)에서 받았다. 공급자 자료의 오류 가능성이 있다 (예: 거래 정지 종목의 가격).
- 한국 가격·거래량·투자자별 순매수는 FnGuide DataGuide 6의 수정주가 기준 일별 자료다 (유료 라이선스, 공개 저장소에는 없음). 한국 종목 매핑은 KRX KIND 상장사 목록을 썼다.
- 유튜브는 공개와 시청 사이 시차가 있다. 장 마감 뒤 영상은 다음 거래일을 t0로 잡았지만, 시청은 며칠에 걸쳐 일어날 수 있다.
- 이세무사 장 마감 시황 영상은 그날 오른 종목을 읽어 주는 구조라, 단순 언급 결과는 반응으로 해석하지 않는다.
- 결과는 연관이며 인과를 주장하지 않는다.
