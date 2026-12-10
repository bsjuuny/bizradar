# 개인 개발자·기업 신청 대상 분류 (설계, 미구현)

상태: **설계만.** 코드·DB 변경 없음. 지금 앱은 회사 계정을 전제로 한 B2B 도구다.

## 왜 바로 구현하지 않았나

- 분류를 넣으려면 두 지원사업 수집기의 정규화 코드와 저장 열, `list_support_programs` SQL,
  웹 필터가 함께 바뀐다.
- 정규화 코드가 바뀌면 `docs/SUPPORT_REFRESH.md`의 승인 게이트가 동작해, 운영자가 재분류
  계획을 검토·승인할 때까지 지원사업 수집이 멈춘다.
- 실제 공고에 라벨을 붙여 정밀도를 재기 전에는 "개인 신청 가능" 표시를 공개할 수 없다.
  틀린 표시는 자격 없는 신청으로 이어진다.

## 이미 있는 입력

| 출처 | 필드 (`raw_payload`에 보존) |
|---|---|
| K-Startup | `aply_trgt`, `aply_trgt_ctnt`, `aply_excl_trgt_ctnt`, `biz_enyy`, `biz_trgt_age` |
| 기업마당 | `trgetNm` (기업 유형 위주라 개인 식별력은 낮을 수 있음) |

## 설계

1. 새 마이그레이션: `support_programs.applicant_types text[] not null default '{}'`,
   `applicant_evidence text`, `applicant_needs_check boolean not null default false`.
   기존 열과 회사 테이블은 바꾸지 않는다.
2. LLM 없는 규칙 분류: `INDIVIDUAL` / `PRE_FOUNDER` / `SOLE_BUSINESS` / `SME`.
   근거가 없거나 모호하면 빈 배열(모름). 모름을 개인 가능으로 넓히지 않는다.
3. 제외 대상 문구가 있거나 연령·업력 조건이 있으면 `applicant_needs_check`를 켜고 화면에
   "원문 확인 필요"를 표시한다.
4. `/support`에 "개인 신청 가능" 필터(기본 꺼짐). RPC에는 기본값 있는 매개변수를 추가해
   기존 호출이 그대로 동작하게 한다.
5. 저장된 `raw_payload`를 `support_reclassify` 승인 절차로 채운다. 새 API 호출은 필요 없다.
6. 공개 조건: 실제 공고 100~200건 라벨로 `INDIVIDUAL` 정밀도를 측정해 기록한다.
   목표값은 측정 전에 정한다.

회사 없이 쓰는 1인 프로필은 별도 과제다. 지금 보호 화면은 모두 회사 가입과 승인을 전제한다.
