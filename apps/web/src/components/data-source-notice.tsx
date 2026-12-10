// Attribution for the data shown in the app. Terms and when they were checked are in
// docs/DATA_SOURCES.md - keep the two lists in step.
const DATA_SOURCES = [
  { name: "조달청 나라장터", href: "https://www.data.go.kr/data/15129394/openapi.do" },
  { name: "조달청 낙찰정보(개방표준)", href: "https://www.data.go.kr/data/15058815/openapi.do" },
  { name: "창업진흥원 K-Startup", href: "https://www.data.go.kr/data/15125364/openapi.do" },
  { name: "중소벤처기업부 기업마당", href: "https://www.bizinfo.go.kr" },
  { name: "공공데이터포털 공지", href: "https://www.data.go.kr" },
] as const;

export function DataSourceNotice() {
  return (
    <footer className="border-t border-border/80 px-4 py-4 text-xs text-muted-foreground sm:px-6">
      <div className="mx-auto flex w-full max-w-7xl flex-col gap-1">
        <p className="flex flex-wrap gap-x-3 gap-y-1">
          <span className="font-medium">데이터 출처</span>
          {DATA_SOURCES.map((source) => (
            <a
              key={source.name}
              href={source.href}
              target="_blank"
              rel="noopener noreferrer"
              className="underline underline-offset-2"
            >
              {source.name}
            </a>
          ))}
        </p>
        <p>
          BizRadar는 위 기관의 공식 서비스가 아닙니다. 분류·요약·점수는 자동 처리 결과이므로 신청
          자격과 마감 시각은 원문 공고에서 확인하세요.
        </p>
      </div>
    </footer>
  );
}
