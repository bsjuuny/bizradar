import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { DataSourceNotice } from "./data-source-notice";

describe("DataSourceNotice", () => {
  afterEach(cleanup);

  it("names every provider the worker collects from, linked to its official site", () => {
    render(<DataSourceNotice />);

    for (const [name, href] of [
      ["조달청 나라장터", "https://www.data.go.kr/data/15129394/openapi.do"],
      ["조달청 낙찰정보(개방표준)", "https://www.data.go.kr/data/15058815/openapi.do"],
      ["창업진흥원 K-Startup", "https://www.data.go.kr/data/15125364/openapi.do"],
      ["중소벤처기업부 기업마당", "https://www.bizinfo.go.kr"],
      ["공공데이터포털 공지", "https://www.data.go.kr"],
    ]) {
      expect(screen.getByRole("link", { name }).getAttribute("href")).toBe(href);
    }
  });

  it("tells the reader to confirm against the original notice", () => {
    render(<DataSourceNotice />);

    expect(screen.getByText(/원문 공고에서 확인/)).toBeTruthy();
  });
});
