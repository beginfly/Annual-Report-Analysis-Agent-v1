"""Browser regression check for Markdown, formula and table rendering."""

from __future__ import annotations

import base64
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from websockets.sync.client import connect

from check_financial_facts_nav import APP_URL, DEBUG_PORT, EDGE, command, wait_for_page


SCREENSHOT = Path("reports/runtime/markdown-rendering.png")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="annual-report-markdown-edge-") as profile:
        process = subprocess.Popen(
            [
                str(EDGE),
                "--headless=new",
                "--disable-gpu",
                "--window-size=1440,900",
                f"--remote-debugging-port={DEBUG_PORT}",
                f"--user-data-dir={profile}",
                APP_URL,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            page = wait_for_page()
            time.sleep(1)
            with connect(page["webSocketDebuggerUrl"]) as socket:
                command(socket, 1, "Runtime.enable")
                command(socket, 2, "Page.enable")
                result = command(
                    socket,
                    3,
                    "Runtime.evaluate",
                    expression=r"""
                    (async () => {
                      const { renderMarkdown } = await import("/src/markdown.ts");
                      const host = document.querySelector(
                        ".message.assistant .markdown-content"
                      );
                      if (!host) return { found: false };
                      host.innerHTML = renderMarkdown(String.raw`## 宁德时代五年资产负债率变化

### 公式

$$\text{资产负债率} =
\frac{\text{负债合计}}{\text{资产总计}} \times 100\%$$

### 数据与结果

| 年份 | 资产总计 | 负债合计 | 资产负债率 |
| --- | ---: | ---: | ---: |
| 2021 | 3,076.67 亿元 | 2,150.45 亿元 | **69.90%** |
| 2022 | 6,009.52 亿元 | 4,240.43 亿元 | **70.56%** |
| 2023 | 7,171.68 亿元 | 4,972.85 亿元 | **69.34%** |`);
                      await document.fonts.ready;
                      const heading = host.querySelector("h2");
                      const formula = host.querySelector(".katex");
                      const table = host.querySelector("table");
                      const tableWrap = host.querySelector(
                        ".markdown-table-wrap"
                      );
                      return {
                        found: true,
                        headingText: heading?.textContent,
                        headingFontSize: heading
                          ? Number.parseFloat(getComputedStyle(heading).fontSize)
                          : 0,
                        bodyFontSize: Number.parseFloat(
                          getComputedStyle(host).fontSize
                        ),
                        formulaVisible:
                          !!formula && formula.getBoundingClientRect().height > 0,
                        tableVisible:
                          !!table && table.getBoundingClientRect().height > 0,
                        tableRows: table?.querySelectorAll("tr").length || 0,
                        tableOverflow:
                          tableWrap && getComputedStyle(tableWrap).overflowX,
                      };
                    })()
                    """,
                    awaitPromise=True,
                    returnByValue=True,
                )
                outcome: dict[str, Any] = result["result"]["value"]
                screenshot = command(
                    socket,
                    4,
                    "Page.captureScreenshot",
                    format="png",
                    captureBeyondViewport=False,
                )
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()

    if (
        not outcome.get("found")
        or outcome.get("headingText") != "宁德时代五年资产负债率变化"
        or outcome.get("headingFontSize", 0) <= outcome.get("bodyFontSize", 0)
        or not outcome.get("formulaVisible")
        or not outcome.get("tableVisible")
        or outcome.get("tableRows") != 4
        or outcome.get("tableOverflow") != "auto"
    ):
        raise AssertionError(f"FAIL: Markdown rendering contract failed: {outcome}")

    SCREENSHOT.parent.mkdir(parents=True, exist_ok=True)
    SCREENSHOT.write_bytes(base64.b64decode(screenshot["data"]))
    print(
        "PASS: heading, KaTeX formula and table rendering contract passed "
        f"({SCREENSHOT})"
    )


if __name__ == "__main__":
    main()
