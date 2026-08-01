import { describe, expect, it } from "vitest";
import { renderMarkdown } from "./markdown";

const financialAnswer = String.raw`## 宁德时代五年资产负债率变化

### 公式

$$\text{资产负债率} =
\frac{\text{负债合计}}{\text{资产总计}} \times 100\%$$

### 数据与结果

| 年份 | 资产总计 | 负债合计 | 资产负债率 |
| --- | ---: | ---: | ---: |
| 2021 | 3,076.67 亿元 | 2,150.45 亿元 | **69.90%** |
| 2022 | 6,009.52 亿元 | 4,240.43 亿元 | **70.56%** |`;

describe("renderMarkdown", () => {
  it("renders headings, formulas and tables as semantic HTML", () => {
    const html = renderMarkdown(financialAnswer);

    expect(html).toContain("<h2>宁德时代五年资产负债率变化</h2>");
    expect(html).toContain('class="katex"');
    expect(html).toContain('<div class="markdown-table-wrap"><table>');
    expect(html).toContain("<strong>69.90%</strong>");
    expect(html).not.toContain("## 宁德时代");
  });

  it("does not allow model output to inject raw HTML", () => {
    const html = renderMarkdown('<script>alert("xss")</script>');

    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;");
  });
});
