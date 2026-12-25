"""Integration coverage for the per-page delay before a web page capture."""

from __future__ import annotations

import json

import pytest
from PIL import Image
from web_test_servers import require_edge, serve_directory, stop_server

from screenshot_tool import config
from screenshot_tool.web_config import WebDevice
from screenshot_tool.web_pages_cli import WebPagesCLI

# Turns from red to green shortly after load, like a chart that finishes its animation.
_ANIMATED_PAGE = """<!doctype html>
<html><head><meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="margin:0"><div id="chart" style="height:2000px;background:#ff0000"></div>
<script>
setTimeout(() => { document.getElementById('chart').style.background = '#00ff00'; }, 300);
</script></body></html>"""


@pytest.mark.parametrize(
    ("device", "full_page", "folder", "size"),
    [
        (WebDevice.DESKTOP, False, "pages", (320, 240)),
        (WebDevice.DESKTOP, True, "pages", (320, 2000)),
        (WebDevice.MOBILE, False, "pages/mobile", (960, 720)),
        (WebDevice.MOBILE, True, "pages/mobile", (960, 6000)),
    ],
)
def test_delay_captures_the_settled_page(tmp_path, device, full_page, folder, size):
    require_edge()
    site = tmp_path / "site"
    site.mkdir()
    (site / "chart.html").write_text(_ANIMATED_PAGE, encoding="utf-8")
    server, thread = serve_directory(site)
    try:
        cfg = tmp_path / "web.json"
        cfg.write_text(
            json.dumps(
                {
                    "output_dir": str(tmp_path / "out"),
                    "web": {
                        "base_url": f"http://127.0.0.1:{server.server_port}",
                        "viewport": {"width": 320, "height": 240},
                        "mobile_viewport": {"width": 320, "height": 240},
                        "pages": [
                            {
                                "name": "chart",
                                "path": "/chart.html",
                                "wait_until": "domcontentloaded",
                                "delay_before_capture": 2,
                            }
                        ],
                    },
                }
            ),
            encoding="utf-8",
        )
        config.load_config(cfg)

        assert WebPagesCLI(config.settings.web, device=device, full_page=full_page).run() == 0

        with Image.open(tmp_path / "out" / folder / "chart.png") as image:
            assert image.size == size
            assert image.getpixel((image.width // 2, image.height // 2))[:3] == (0, 255, 0)
    finally:
        stop_server(server, thread)
