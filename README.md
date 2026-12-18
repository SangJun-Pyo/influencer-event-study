# 인플루언서가 종목을 말하면 주가는 움직일까

**미국 X 계정 2곳과 한국 유튜브 채널 2곳의 발언을 같은 규칙의 이벤트 스터디로 비교한 기말 팀 프로젝트의 재현 코드입니다.**

핀테크와 행동재무 기말 프로젝트 · 표상준 · 황재웅 · 박성훈

| 바로 보기 | |
|---|---|
| 발표 자료 (PDF, 14쪽) | [`slides/presentation.pdf`](slides/presentation.pdf) |
| 발표 자료 (PowerPoint, 발표자 노트 포함) | [`slides/presentation.pptx`](slides/presentation.pptx) |
| 결과를 보는 웹사이트 (읽기 전용) | https://tracker.markovgames.com → 연구 → 개요 · 결과 · 결론 |
| 다시 만든 결과 표 | [`outputs/tables/`](outputs/tables/) (미국 두 계정) |
| 방법과 데이터 흐름 자세히 | [`docs/details.md`](docs/details.md) |

---

## 1. 무엇을 했나

| 시장 | 출처 | 매체 | 분석에 들어간 긍정 투자 주장 이벤트 |
|---|---|---|---|
| 미국 | Serenity (@aleabitoreddit) | X 글 974개 | 82 |
| 미국 | KawzInvests | X 글 1,051개 | 94 |
| 한국 | 이세무사TV | 유튜브 영상 273개 (자동 자막) | 118 |
| 한국 | 이승조TV | 유튜브 영상 117개 (자동 자막) | 224 |

기간은 네 출처 모두 2026-06-04 ~ 2026-12-06입니다.

1. 글과 자막을 모아 해시로 동결합니다.
2. 문장마다 **본인의 투자 주장인지 단순 언급인지**, 주장이라면 긍정인지 부정인지 분류합니다. 분류는 Claude 초안 → 2차 판정 → 사람 검토 순서입니다.
3. 종목을 거래소+티커로 확정합니다.
4. **시장모형 이벤트 스터디**를 돌립니다.
   - 추정 구간 [−120, −21]에서 α, β를 구합니다.
   - 사건 구간 [−5, +10]에서 비정상 가격 변화를 구합니다: AR = 실제 − (α + β × 시장).
   - 0일은 글·영상이 공개된 뒤 첫 종가입니다. 미국은 뉴욕 16:00, 한국은 15:30이 기준입니다.

## 2. 결과 한눈에

| 긍정 투자 주장 | 언급 전 5일 | 당일 | 0~10일 | 모양 |
|---|---|---|---|---|
| Serenity | −0.4% | **+2.1%*** | −2.2% | 당일 반응 뒤 10일에 걸쳐 하락 |
| KawzInvests | −1.9% | **+2.1%*** | **−4.2%*** | 당일 반응 뒤 더 크게 하락 |
| 이세무사TV | **+7.3%*** | **−1.9%*** | **−3.4%*** | 이미 오른 종목을 다룬 뒤 하락 |
| 이승조TV | **+2.6%*** | **+1.2%*** | +1.2% | 조용한 종목을 골라 당일 소폭 반응 후 유지 |

\* 5% 수준에서 유의 (t검정). 누적 비정상 가격 변화(CAR)의 평균입니다.

- 한국 두 채널에는 투자자별 순매수 분석이 하나 더 있습니다. 이세무사 긍정 의견 날 개인 순매수는 평소보다 +5.7%p*, 외국인은 −7.0%p*였습니다.
- 따라 사는 단순한 가상 매매 규칙은 네 출처 모두 표본 밖(뒤 기간)에서 유지되지 않았습니다.
- **고른 걸까, 움직인 걸까** (긍정 투자 주장, 자세한 내용은 [`docs/2026-12-13-follow-up-analyses.md`](docs/2026-12-13-follow-up-analyses.md)):
  - 언급 전 5일에 비슷하게 움직인 종목(같은 날·같은 시장, 차이 2%p 이내, 그 출처가 말하지 않은 종목)과 비교해도 당일 반응이 남습니다: Serenity +2.1%p*, KawzInvests +2.2%p*, 이승조TV +1.4%p*.
  - 이세무사는 언급 전에 똑같이 오른 종목이 10일 동안 거의 그대로인데 3.1%p 더 내렸습니다 (t검정 p = 0.078, Wilcoxon p = 0.023, 경계선).
  - 이승조TV의 당일 반응은 장중에 올린 영상에서만 나타납니다 (+1.9%*, 장 마감 뒤 영상의 다음 거래일 −0.7%). 그날 움직이는 종목을 고른 쪽의 근거입니다.
  - 조회수가 많은 영상일수록 반응이 크다는 근거는 두 채널 모두 없었습니다.
- **모든 결과는 연관입니다.** 위 점검으로 선택과 영향을 일부만 나눴고, 인과를 주장하지 않습니다.

## 3. 직접 실행하기 (5분, 인터넷은 처음 설치 때만)

준비물은 [uv](https://docs.astral.sh/uv/getting-started/installation/) 하나입니다. Python 3.13과 고정된 패키지 버전을 `uv.lock`에서 자동으로 설치합니다.

```bash
# uv 설치 (한 번만)
#   Windows PowerShell:  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
#   macOS / Linux:       curl -LsSf https://astral.sh/uv/install.sh | sh

git clone https://github.com/SangJun-Pyo/influencer-event-study.git
cd influencer-event-study

uv run python -m study run      # data/ 의 동결 자료로 표와 그림을 모두 다시 만든다 (약 1분)
uv run python -m study verify   # 결과 표의 해시를 제출본과 비교한다
uv run pytest -q                # (선택) 테스트 155개
```

정상이면 `verify`가 아래처럼 출력합니다.

```
OK: all checked inputs and 34 output tables match the submitted hashes. Korean part not run: DataGuide prices are not in this repository (README), 44 Korean tables not checked
```

이 출력은 **미국 결과 표 34개가 제출본과 한 글자도 다르지 않게 다시 만들어졌다**는 뜻입니다. 한국 표 44개를 검사하지 않는 이유는 4절에 있습니다. 같은 확인(테스트 → `run` → `verify`)을 GitHub Actions가 push마다 실행합니다. [![reproduce](https://github.com/SangJun-Pyo/influencer-event-study/actions/workflows/reproduce.yml/badge.svg)](https://github.com/SangJun-Pyo/influencer-event-study/actions/workflows/reproduce.yml)

결과가 생기는 곳:

- `outputs/tables/<source>/car_tests.csv`: 그룹 × 구간별 CAR 평균, 중앙값, t검정, Wilcoxon 검정
- `outputs/tables/<source>/caar_by_day.csv`: 일별 AAR, CAAR, 비정상 거래량
- `outputs/tables/<source>/events/*.csv`: 이벤트 목록과 제외 사유
- `outputs/tables/compare_sources.csv`: 두 출처를 같은 그룹·구간에서 나란히 (순위표가 아님)
- `outputs/tables/strategy/`: 가상 매매 시뮬레이션 (투자 권유 아님)
- `outputs/figures/`: CAAR 곡선, 비정상 거래량 곡선

## 4. 원래 연구 저장소와 다른 점, 그리고 이유

이 저장소는 비공개 연구 저장소의 `study/` 폴더를 **이력 없이 한 번에 복사한 것**입니다. 아래 자료는 넣지 않았습니다.

| 빠진 것 | 이유 | 영향 |
|---|---|---|
| 한국 가격·거래량·투자자별 순매수 (FnGuide DataGuide) | 학교 계정으로 받은 유료 라이선스 자료라 다시 배포할 수 없습니다 | `run`이 한국 두 채널을 건너뛰고, `verify`가 한국 표 44개를 "검사 안 함"으로 밝힙니다 |
| 유튜브 자막 원문, 자막 발췌가 든 분류 입력 파일 | 유튜브 공식 API가 아닌 방법으로 모은 자동 자막이라 연구용으로만 씁니다 | 분류 결과(`data/manual/<채널>/labels_draft.jsonl`, `review_decisions.jsonl`)와 영상 정보(제목·공개 시각)는 들어 있습니다 |
| 웹 트래커 코드 | 과제와 무관한 제품 코드입니다 | 결과는 웹사이트에서 볼 수 있습니다 |

X 원문(공개 아카이브의 HTML)은 미국 분석을 처음부터 재현하는 데 필요해서 넣었습니다 (`data/raw/serenity/`, `data/raw/kawz/`).

**한국 분석까지 재현하려면** DataGuide 6에서 같은 항목·기간을 받아 `data/raw/dataguide/`에 두고 `uv run python -m study collect dataguide` → `run` → `verify` 순서로 실행합니다. 받을 항목과 종목 수는 [`docs/details.md`](docs/details.md)의 "공개 저장소와 연구 저장소의 차이"에 있습니다. 한국 결과의 숫자와 해석은 [`docs/2026-12-12-korea-results.md`](docs/2026-12-12-korea-results.md)와 웹사이트에서 볼 수 있습니다.

## 5. 신뢰도 (방향 일치율)는 어떻게 구했나

웹사이트 결과 화면의 "신뢰도"와 같은 값을 이 코드도 만듭니다: `outputs/tables/<출처>/credibility.csv` (미국 두 계정은 `verify`로 해시까지 확인). 계산은 다음과 같습니다.

```
대상    : 방향이 있는 투자 주장 이벤트 (긍정 + 부정), 사건 구간 [0, +10]
일치    : 긍정 의견이면 CAR[0,10] > 0, 부정 의견이면 CAR[0,10] < 0
p̂       = 일치한 이벤트 수 / n
95% 구간 (Wilson, z = 1.96):
          ( p̂ + z²/2n  ±  z·√( p̂(1−p̂)/n + z²/4n² ) ) / ( 1 + z²/n )
```

기준선은 50%가 아닙니다. 10일 비정상 가격 변화가 0보다 클 확률은 정확히 50%가 아니기 때문입니다. 같은 종목의 언급 없는 날(그 출처가 투자 주장을 한 날 앞뒤 −5~+10일 제외)에서 이벤트마다 하루씩 무작위로 뽑아 같은 계산을 1,000번 하고(시드 20261213), 그 평균을 기준선, 2.5~97.5%를 우연 범위로 씁니다.

| 출처 | 일치 / n | 방향 일치율 | 95% 구간 | 기준선 [우연 범위] | 읽기 |
|---|---|---|---|---|---|
| Serenity | 46 / 90 | 51% | 41–61% | 41% [30–51%] | 기준선보다 높지만 범위 끝 (경계선) |
| KawzInvests | 44 / 100 | 44% | 35–54% | 43% [33–53%] | 구별되지 않음 |
| 이세무사TV | 47 / 125 | 38% | 30–46% | 49% [41–58%] | **기준선보다 낮음** |
| 이승조TV | 148 / 287 | 52% | 46–57% | 55% [50–60%] | 구별되지 않음 |
- 표본 수가 30 미만이면 표시하지 않습니다. 표본 수가 서로 달라서 순위로 읽지 않습니다.
- 이 값은 지난 표본의 비율이며 예측이 아닙니다.

## 6. 폴더 구조

```
src/study/        분석 코드 (pipeline.py 이벤트 스터디, extensions.py 신뢰도·대조군·게시 시각·조회수, strategy.py 가상 매매, flows.py 순매수, verify.py 해시 비교)
tests/            테스트 155개
data/raw/         동결된 원문 (X HTML, 유튜브 영상 정보, KRX 상장사 목록) + MANIFEST.json (파일별 SHA-256)
data/manual/      분류 결과 (초안, 2차 판정, 사람 결정)
data/prices/      미국 가격 (Yahoo Finance)
data/expected_hashes.json   제출본 입력·결과 해시
outputs/          python -m study run 결과 (미국 두 계정)
docs/             설계, 분류 기준(codebook), 경과, 미국·한국 결과 정리
slides/           발표 자료 (PDF, PowerPoint)
```

## 7. 한계

- 선택과 영향은 대조군과 게시 시각으로 일부만 나눴습니다. 인과는 아닙니다. 대조군은 시장 전체가 아니라 가격 파일에 있는 종목에서 골랐습니다.
- 한국 분류의 일치도(κ 약 0.7)는 미국(0.8~0.9)보다 낮습니다.
- 투자자별 순매수는 그 유형 전체의 매매이며, 시청자가 샀다는 증거가 아닙니다.
- 6개월, 네 출처의 작은 표본입니다. 유튜브는 공개와 시청 사이에 시차도 있습니다.
- 가상 매매 시뮬레이션은 투자 권유가 아닙니다.
