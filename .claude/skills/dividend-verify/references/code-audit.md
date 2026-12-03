# 코드 감사 방법

## 1. 구조 지도 먼저
`docs/배당예측-워크플로우.md` 2부(구조·정책 줄·현금 몫·금액 단계)를 읽고, 코드에서 각 단계 함수를 찾아 표로 만든다:
수집(ingest) → 사실(facts: slot_of·paid·annual_dps·final_of·last_annual·shares·cons_of·net_income·owner_ni) →
재료(inputs: contexts·view·policy·cash_share·evidence·for_date·for_amount·samples) → 일정(predict.upcoming) →
날짜(date.judge·predict) · 금액(amount: SIGNALS 신호 표 → this_round → 단위·바닥 → select, 회사 정책은 policy_levels(x, 해석)·stated, 해석 표 INTERPRET·범위 RANGE·단계 STEPS)
→ 붙이기(predict.one) → 장부(book, amount_logic 내보냄) → points·check·review·verify · 화면·엑셀(web/dividend/index.html).

## 2. 중복 계산 찾기
같은 사실(이미 준 배당, 작년 DPS, 사업연도, 주식 수, 특별배당, 컨센, 단위 맞추기, 바닥)을 facts 조회 말고 직접 계산하는 곳을 grep 으로 찾는다.
값이 같아도 "두 곳"이면 적는다.

## 3. 경계면 교차 비교 (실제 데이터로)
`from derive.dividend.inputs import contexts, view` 로 재료 묶음을 만들고 종목 몇 개를 골라 손으로 따라간다:
- 결산 몫 + 그해 분기·중간 합 = 사업보고서 연간 DPS 인가 (final_of·paid·annual_dps 일관성)
- slot_of: 분기·중간은 결의일이 든 사업연도, 결산은 직전 결산기말, 예고는 다음 분기말 — 3분기보고서 q3_dps 와 공시 회차 합 대조
- shares: 배당결정 총액÷주당 vs 보고서 유통주식 수 — 우선주 포함 여부가 총액 기준과 맞는가
- stated: policy_levels 의 role(exact/level/range) → 고르기 → this_round 에서 이미 준 배당을 두 번 빼거나 안 빼는 경로가 없는가 (연간·회차 per 가 값의 뜻과 맞나)
- estimate: 단위 맞추기(올림/반올림)와 바닥이 신호 값을 원래 뜻과 다르게 바꾸는 경우
- predict.upcoming: 결산 근거(evidence)로 만든 예측 건과 과거 회차 건이 겹치거나 빠지는가

## 4. 미래 정보 누설 (백테스트)
`view(ctx, cut)` 이 cut 뒤에 안 정보를 걸러내는지 칸마다 확인: rounds·notices·agms·statements·policies·cons·years(보고서 제출 기한)·share_counts·cash_flow·splits.
특히 policies 의 date(공시일) vs 사람 장부 줄, 사업연도 None → 공시한 해부터 규칙. verify 가 view 밖 ctx 를 쓰는 곳이 있는지.

## 5. 점검(check)이 독립인가
check 의 검사가 계산과 같은 함수로 같은 값을 다시 확인하는 "자기 검사"인지, 독립 출처(3분기보고서·컨센·원문)와 비교하는지 구분.

## 6. 돈 영향 매기기
결함마다 영향 종목의 지수배당포인트(`data/out/divpoints.json`의 items.points)와 DPS 차이를 적는다. 영향 0이면 낮은 순위.

## 쓰는 법 요령
- Windows Git Bash, `PYTHONIOENCODING=utf-8`, 작업 폴더 `D:\공시캘린더`(경로에 한글).
- 스크립트는 `_workspace/scripts/` 에. 원본 파일·data/store 수정 금지.

## 7. 깔끔한가 (구조 원칙 — 값이 맞아도 어기면 결함)
설계 정본 2부의 원칙을 코드가 지키는지 본다. 결함마다 "무엇이 두 곳·박힘인가, 원천은 어디여야 하나"를 적는다.
- 한 곳 원칙: 사실은 inputs 에서만(amount 가 공시 회차 원본을 읽지 않음), 이미 정한 배당 빼기는 this_round 하나, 고르기는 select 하나(금액 구분 순서 = 고르는 순서), 배당 종류 판정은 SIGNALS 표 하나, 애매한 해석은 INTERPRET 하나.
- 중복: 같은 계산·같은 순회·같은 표 읽기가 두 번 이상(모듈 안·모듈 사이·화면). 남의 신호 결과를 다시 계산하지 않고 받아 쓰나.
- 하드코딩: 원천(구분표·INTERPRET·RANGE·STEPS·facts.GROUP·설정)에서 읽거나 유추할 수 있는 이름·값·글을 소비자(장부·verify·check·review·화면·엑셀·문서)가 박아 두었나. 설명 글 속 숫자가 상수와 따로 노나.
- 분기 모양: 같은 성격의 판정이 흩어진 if·삼항 체인·플래그로 되어 있나(규칙이 표·구조로 보이나). 회사·연도 이름으로 갈리는 곳이 있나.
- 죽은 코드: 아무도 안 읽는 출력 칸·함수·상수·재료 칸, 옛 이름을 가리키는 주석·문서.
- 소비자는 읽기만: 화면·엑셀·points·check 가 구분·금액을 다시 계산하나.
도구: 같은 줄 찾기(정규화한 줄이 두 번 이상), grep 으로 원천 이름(구분 키·규칙 이름·"보수"·"공격" 등)이 원천 밖에 박힌 곳, 출력 칸마다 읽는 곳 grep.
