"""Run the offline workspace in Chromium against two synthetic C64 captures."""

import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from jennings import acme
from tqdm import tqdm

from jennings_handler.cli import main as cli

try:
    from playwright.sync_api import sync_playwright
except ImportError as exc:
    raise SystemExit("Install the browser extra and Chromium (docs/timeline.md)") from exc


def invoke(*args):
    out = io.StringIO()
    with redirect_stdout(out):
        if cli(list(map(str, args))):
            raise RuntimeError(args)
    return out.getvalue()


def export(directory):
    for value in tqdm((1, 2), desc="Capture runs"):
        code, _ = acme.assemble(f"""
        *=$c000
        sei
        lda #1
        sta $d015
        lda #40
        sta $d000
        ldx #60
        stx $d001
        lda #$c0
        sta $07f8
        lda #$ff
        sta $3000
        lda #{value}
        sta $d400
        jmp *
        """)
        path = directory / f"{value}.prg"
        path.write_bytes(b"\x00\xc0" + bytes(code))
        invoke(
            "dis",
            path,
            "--entry",
            "c000",
            "--run",
            "--frames",
            2,
            "--access-log",
            "--save",
            directory / str(value),
        )
    cmd = ("timeline", directory / "1")
    cycle = json.loads(invoke(*cmd, "--device", "sid", "--first", "--json"))[0]["cycle"]
    html = directory / "runs.html"
    invoke(*cmd, "--against", directory / "2", "--kind", "all", "--origin", cycle, "--html", html)
    return html, str(cycle)


def verify(page, html, cycle):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(html.as_uri())
    assert not errors, errors
    page.click("#inspect summary")
    page.get_by_text("Sprite 0", exact=True).click()
    assert "sprite · ram $3000" in page.inner_text("#pixel")
    page.locator("#pixel button").first.click()
    assert page.locator("[aria-selected=true]").count() == 2
    page.click("#diff")
    page.fill("#filter", "addr:d400")
    assert page.locator("#panels tbody tr").count() == 2
    page.locator("#panels td button").first.click()
    page.fill("#note", "watch")
    page.fill("#label", "tone")
    page.click("#save")
    page.reload()
    page.fill("#filter", "tone")
    assert "tone" in page.inner_text("#panels")
    page.fill("#filter", "addr:d400")
    page.locator("#panels td button").first.click()
    assert page.input_value("#note") == "watch"
    page.click("#evidence summary")
    page.click("#sources button")
    page.locator("#graph button").first.click()
    assert "LDA" in page.inner_text("#graph")
    page.click("#sid summary")
    page.locator("#sid canvas").first.click(position={"x": 20, "y": 5})
    assert page.locator("#panels tbody tr").count() == 2
    page.fill("#offset", "1")
    page.press("#offset", "Tab")
    page.fill("#filter", "addr:d400")
    assert page.locator("#panels tbody tr").count() == 4
    page.click("#rejoin")
    assert page.input_value("#offset") == "0"
    page.fill("#cycle", cycle)
    page.press("#cycle", "Enter")
    assert "cycle " + cycle in page.inner_text("#detail")
    assert not errors, errors


def main():
    Path("build").mkdir(exist_ok=True)
    with TemporaryDirectory(dir="build") as temp, sync_playwright() as driver:
        html, cycle = export(Path(temp).resolve())
        with driver.chromium.launch() as browser:
            verify(browser.new_page(), html, cycle)
            print(f"Workspace passed in Chromium {browser.version}")


if __name__ == "__main__":
    main()
