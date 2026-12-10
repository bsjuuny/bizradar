# 데이터 출처와 이용 조건

확인일: **2026-12-10** (공식 페이지를 자동 도구로 읽어 확인. 법률 검토가 아님).
조건은 바뀔 수 있으므로 공개·상업 이용 전에 원문을 다시 확인한다.

저장소의 코드 라이선스는 아래 데이터에 적용되지 않는다. 수집한 데이터, 공고 본문,
`fixtures/`에 든 원본 형태의 데이터는 각 제공처의 조건을 따른다.

## 요약

| 출처 | 쓰는 곳 | 접근 방식 | 이용 조건 | 상태 |
|---|---|---|---|---|
| 조달청_나라장터 입찰공고정보서비스 | `worker/collectors/g2b.py` | 오픈API (서비스 키) | 이용허락범위 제한 없음, 무료 | 확인 |
| 조달청_나라장터 공공데이터개방표준서비스 (낙찰) | `worker/collectors/g2b_awards.py` | 오픈API | 이용허락범위 제한 없음 | 확인 |
| 창업진흥원_K-Startup 조회서비스 | `worker/collectors/kstartup.py` | 오픈API | 이용허락범위 제한 없음, 무료 | 확인 |
| 기업마당 지원사업 API | `worker/collectors/bizinfo.py` | 기업마당 인증키(crtfcKey) | **API 전용 이용 조건 미확인** | 미확인 |
| 공공데이터포털 공지 게시판 | `worker/collectors/data_go_kr_challenges.py` | 공개 HTML | **재이용 허락 근거 없음** | 미해결 |

## 확인한 근거

| 출처 | 데이터셋 / 문서 URL |
|---|---|
| 입찰공고 | https://www.data.go.kr/data/15129394/openapi.do |
| 개방표준(낙찰) | https://www.data.go.kr/data/15058815/openapi.do |
| K-Startup | https://www.data.go.kr/data/15125364/openapi.do |
| 기업마당 API 명세 | https://www.bizinfo.go.kr/apiDetail.do?id=bizinfoApi |
| 기업마당 저작권 정책 | https://www.bizinfo.go.kr/biz/bizd/selectBIZD120View.do |
| 공공데이터포털 이용정책 | https://www.data.go.kr/ugs/selectPortalPolicyView.do |
| 공공데이터포털 robots.txt | https://www.data.go.kr/robots.txt |

## 주의할 점

### 기업마당

- API 명세 페이지에는 이용 조건, 출처표시, 호출 한도에 관한 문구가 없었다.
- 사이트 저작권 정책(웹 콘텐츠 대상)은 출처를 밝힐 것을 요구하고, 콘텐츠로 직접 수익을 얻는
  것과 내용 변경을 제한한다. 이 정책이 API 응답에 적용되는지는 **미확인**이다.
- 할 일: 기업마당에 API 응답의 재게시·가공·상업 이용 가능 여부를 문의하고 답을 여기 기록한다.
  답을 받기 전에는 상업 서비스에 쓰지 않는다.

### 공공데이터포털 공지 게시판 (공모전)

- 오픈API로 제공 결정된 공공데이터가 아니라 포털의 게시물이다. 이용약관은 포털 서비스의
  지식재산을 사전 승인 없이 이용하지 않도록 정하고 있고, 게시물에는 다른 기관·제3자의
  저작물이 섞일 수 있다.
- robots.txt의 제한은 `Googlebot` 대상이며 수집기가 쓰는 `/bbs/ntc/`는 그 목록에 없다.
  robots.txt에 없다는 것이 재이용 허락은 아니다.
- 현재 수집기는 본문 전문(`original_text`)을 저장하고 상세 화면에 표시한다.
- 할 일: 허락을 받거나, 제목·기간·원문 링크만 남기도록 줄인다. 그 전에는 공개 서비스에서
  `FEATURE_CHALLENGE=false`로 끄는 것을 권장한다(설정이 없으면 켜진다).

### 개인정보

- 나라장터 응답에는 담당자 이름·전화번호, 낙찰업체 대표자·사업자번호가 포함된다. 워커는 원본
  응답(`raw_payload`)을 DB에 보존하므로 운영 DB의 접근 권한과 보존 기간을 관리해야 한다.
- 공개 `fixtures/`의 해당 값은 가명으로 바꿨다. 이미 공개된 git 이력에는 이전 값이 남아 있다.

## 화면 출처표시

로그인 후 모든 화면 아래에 제공기관과 링크를 표시한다
(`apps/web/src/components/data-source-notice.tsx`). 상세 화면에는 원문 링크가 있다.
