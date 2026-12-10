# BizRadar

[English](README.md)

공공 IT 입찰, 정부지원사업, 공식 공모전을 모아 회사 프로필과의 적합도를 점수로 보여주는
자체 설치형 도구다. 5~50인 IT/SI 기업을 대상으로 만든 MVP다.

**상태:** 공개 서비스는 없다. 웹과 워커를 직접 실행해야 한다. 데이터 제공기관의 공식
서비스가 아니다. 아직 안 되는 것은 [KNOWN_ISSUES.md](KNOWN_ISSUES.md)에 있다.

## 구현된 것

| 영역 | 비고 |
|---|---|
| 나라장터 입찰·낙찰 수집 | data.go.kr 인증키 필요 |
| 지원사업: K-Startup, 기업마당 | 출처 간 같은 공고는 한 줄로 묶음 |
| 공모전: 공공데이터포털 공지 | HTML 파싱, 한계 있음 |
| 공모전 AI 활용 규정 | 규칙 기반, 불분명하면 `UNKNOWN` |
| 로컬 LLM(Ollama) 분석 | 추출 값은 원문과 대조. 요약문은 대조하지 않음 |
| 매칭 점수 | 결정적 규칙, LLM 미사용 |
| 웹: 승인제 가입, 검색, 저장, Watch 조건, 검토 Queue | |
| Watch 텔레그램 다이제스트 | 본인 봇 필요 |

미구현: 지원사업 자격 판정, 시장 추이 분석, 개인 신청 대상 분류
([설계만](docs/INDIVIDUAL_APPLICANTS.md)).

테스트는 fixtures와 mock으로 오프라인에서 돈다. 실서비스 연동 성공을 뜻하지 않는다.

## 구조

```
apps/web/     Next.js - DB만 읽고 LLM을 호출하지 않음
worker/       Python - 수집, 분석, 매칭, 스케줄러 (PM2)
supabase/     SQL 마이그레이션(RLS 포함), 연결된 프로젝트용 RLS 스크립트
fixtures/     DATA_MODE=mock 용 샘플 응답 (식별 정보 가명 처리)
docs/         아키텍처, DB, 파이프라인, 데이터 출처, 테스트
```

웹과 워커는 DB(Supabase Postgres + Auth)만 공유한다.
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) 참고.

## 설치와 검증

명령은 [영문 README](README.md#setup)와 같다. 요약:

1. 본인 Supabase 프로젝트에 `npx supabase db push --dry-run`으로 확인한 뒤 마이그레이션 적용
2. `apps/web`: `npm ci`, `.env.local` 작성, `npm run dev`
3. 루트: 가상환경 생성, `pip install -e ".[dev]"`, 워커 환경 파일 작성, `pm2 start ecosystem.config.cjs`

새 회사는 승인 대기 상태다. 웹에 `ADMIN_EMAILS`를 설정하면 `/admin`에서 승인한다.
공모전 기능은 `FEATURE_CHALLENGE=false`가 아니면 켜진다. 공개 설치에서 켜기 전에
[docs/DATA_SOURCES.md](docs/DATA_SOURCES.md)를 읽는다.

## 데이터와 보안

- 출처·이용 조건·미확인 항목: [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md)
- 취약점 제보: [SECURITY.md](SECURITY.md)

## 라이선스

Copyright 2026 bsjuuny. 이 저장소의 코드는 [AGPL-3.0-only](LICENSE)로 배포한다. 수정한 버전을
네트워크 서비스로 운영하면 이용자에게 그 소스를 제공해야 한다.

라이선스는 **이 저장소의 코드에만** 적용된다. 수집한 공공데이터, 공고 본문, `fixtures/` 속 원본
데이터는 제외이며 각 제공처의 조건을 따른다([docs/DATA_SOURCES.md](docs/DATA_SOURCES.md)).
제3자 구성요소는 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)에 있다.
