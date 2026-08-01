"""Browser regression check for the 财务事实 navigation item."""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

from websockets.sync.client import connect


EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
DEBUG_PORT = 9333
APP_URL = "http://127.0.0.1:5173"


def wait_for_page(timeout: float = 10) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    endpoint = f"http://127.0.0.1:{DEBUG_PORT}/json"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(endpoint, timeout=1) as response:
                pages = json.load(response)
            page = next(
                item
                for item in pages
                if item.get("type") == "page" and APP_URL in item.get("url", "")
            )
            return page
        except (OSError, StopIteration, ValueError):
            time.sleep(0.1)
    raise RuntimeError("Edge DevTools page did not become ready")


def command(socket: Any, command_id: int, method: str, **params: Any) -> Any:
    socket.send(
        json.dumps({"id": command_id, "method": method, "params": params})
    )
    while True:
        message = json.loads(socket.recv())
        if message.get("id") == command_id:
            if "error" in message:
                raise RuntimeError(str(message["error"]))
            return message["result"]


def main() -> None:
    if not EDGE.exists():
        raise RuntimeError(f"Edge not found: {EDGE}")

    with tempfile.TemporaryDirectory(prefix="annual-report-edge-") as profile:
        process = subprocess.Popen(
            [
                str(EDGE),
                "--headless=new",
                "--disable-gpu",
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
                result = command(
                    socket,
                    2,
                    "Runtime.evaluate",
                    expression="""
                    (async () => {
                      const deadline = Date.now() + 8000;
                      while (
                        Date.now() < deadline &&
                        !document.body.innerText.includes("财务事实")
                      ) {
                        await new Promise(resolve => setTimeout(resolve, 100));
                      }
                      const walker = document.createTreeWalker(
                        document.body,
                        NodeFilter.SHOW_TEXT
                      );
                      let textNode = null;
                      while (walker.nextNode()) {
                        if (walker.currentNode.nodeValue?.trim() === "财务事实") {
                          textNode = walker.currentNode;
                          break;
                        }
                      }
                      const label = textNode?.parentElement;
                      if (!label) {
                        return {
                          found: false,
                          url: location.href,
                          readyState: document.readyState,
                          bodyPreview: document.body.innerText.slice(0, 300),
                        };
                      }
                      const target =
                        label.closest("button, a, [role='button']") || label;
                      const fontSize = selector => {
                        const element = document.querySelector(selector);
                        return element
                          ? Number.parseFloat(
                              getComputedStyle(element).fontSize
                            )
                          : null;
                      };
                      const dashboardFontSizes = {
                        navigation: fontSize(".nav-item"),
                        introBody: fontSize(".intro-row p"),
                        metricLabel: fontSize(".metric-card > span"),
                        metricValue: fontSize(".metric-card > strong"),
                        agentMessage: fontSize(".message-body p"),
                        suggestion: fontSize(".suggestions button"),
                      };
                      const agentRect = document
                        .querySelector(".agent-column")
                        ?.getBoundingClientRect();
                      const chatRect = document
                        .querySelector(".chat-box")
                        ?.getBoundingClientRect();
                      const dashboardLayout = {
                        viewportHeight: window.innerHeight,
                        agentTop: agentRect?.top ?? null,
                        agentBottom: agentRect?.bottom ?? null,
                        chatBottom: chatRect?.bottom ?? null,
                      };
                      const snapshot = () => ({
                        url: location.href,
                        targetClass: target.className,
                        body: document.body.innerText,
                        scrollY: window.scrollY,
                      });
                      const before = snapshot();
                      target.click();
                      await new Promise(resolve => setTimeout(resolve, 500));
                      const after = snapshot();
                      const activeNavigation = [
                        ...document.querySelectorAll(
                          "nav .active, nav [aria-current='page']"
                        )
                      ].map(element => element.textContent?.trim() || "");
                      const factsView = document.querySelector(
                        "[data-view='financial-facts']"
                      );
                      const factsDeadline = Date.now() + 5000;
                      let firstFact = factsView?.querySelector("tbody tr");
                      while (!firstFact && Date.now() < factsDeadline) {
                        await new Promise(resolve => setTimeout(resolve, 100));
                        firstFact = factsView?.querySelector("tbody tr");
                      }
                      firstFact?.click();
                      const evidenceDeadline = Date.now() + 5000;
                      let evidenceDrawer = document.querySelector(
                        ".evidence-drawer"
                      );
                      while (!evidenceDrawer && Date.now() < evidenceDeadline) {
                        await new Promise(resolve => setTimeout(resolve, 100));
                        evidenceDrawer = document.querySelector(
                          ".evidence-drawer"
                        );
                      }
                      return {
                        found: true,
                        tag: target.tagName,
                        visibleChanged:
                          before.targetClass !== after.targetClass ||
                          before.body !== after.body ||
                          before.scrollY !== after.scrollY,
                        urlChanged: before.url !== after.url,
                        beforeUrl: before.url,
                        afterUrl: after.url,
                        beforeClass: before.targetClass,
                        afterClass: after.targetClass,
                        beforeScrollY: before.scrollY,
                        afterScrollY: after.scrollY,
                        activeNavigation,
                        factsViewVisible:
                          !!factsView &&
                          factsView.getBoundingClientRect().height > 0,
                        factRows: factsView?.querySelectorAll("tbody tr").length || 0,
                        evidenceDrawerVisible:
                          !!evidenceDrawer &&
                          evidenceDrawer.getBoundingClientRect().height > 0,
                        fontSizes: {
                          ...dashboardFontSizes,
                          factsFilter: fontSize(".facts-filters select"),
                          factsHead: fontSize(".facts-table th"),
                          factsBody: fontSize(".facts-table td"),
                          factsSmall: fontSize(".facts-table td small"),
                        },
                        dashboardLayout,
                      };
                    })()
                    """,
                    awaitPromise=True,
                    returnByValue=True,
                )
                outcome = result["result"]["value"]
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()

    if not outcome.get("found"):
        raise AssertionError(
            "FAIL: 财务事实 navigation item was not found "
            f"(url={outcome.get('url')!r}, "
            f"ready={outcome.get('readyState')!r}, "
            f"body={outcome.get('bodyPreview')!r})"
        )
    if (
        not any(
            "财务事实" in label
            for label in outcome.get("activeNavigation", [])
        )
        or not outcome.get("factsViewVisible")
        or not outcome.get("factRows")
        or not outcome.get("evidenceDrawerVisible")
    ):
        raise AssertionError(
            "FAIL: clicking 财务事实 did not activate a financial-facts view "
            f"(target={outcome['tag']}, class={outcome['beforeClass']!r}, "
            f"url_changed={outcome['urlChanged']}, "
            f"active={outcome['activeNavigation']!r}, "
            f"facts_view={outcome['factsViewVisible']}, "
            f"fact_rows={outcome['factRows']}, "
            f"evidence_drawer={outcome['evidenceDrawerVisible']})"
        )
    minimum_font_sizes = {
        "navigation": 14,
        "introBody": 14,
        "metricLabel": 13,
        "metricValue": 28,
        "agentMessage": 13,
        "suggestion": 11,
        "factsFilter": 13,
        "factsHead": 11,
        "factsBody": 12,
        "factsSmall": 11,
    }
    undersized = {
        name: {"actual": outcome["fontSizes"].get(name), "minimum": minimum}
        for name, minimum in minimum_font_sizes.items()
        if outcome["fontSizes"].get(name) is None
        or outcome["fontSizes"][name] < minimum
    }
    if undersized:
        raise AssertionError(
            "FAIL: key frontend text is undersized: "
            + json.dumps(undersized, ensure_ascii=False)
        )
    layout = outcome["dashboardLayout"]
    if (
        layout["agentBottom"] is None
        or layout["chatBottom"] is None
        or layout["agentBottom"] > layout["viewportHeight"] + 1
        or layout["chatBottom"] > layout["agentBottom"] + 1
    ):
        raise AssertionError(
            "FAIL: Agent panel or chat input overflows the viewport: "
            + json.dumps(layout, ensure_ascii=False)
        )
    print(
        "PASS: navigation, facts view, evidence drawer and font-size "
        f"contract passed ({outcome['beforeUrl']} -> {outcome['afterUrl']})"
    )


if __name__ == "__main__":
    main()
