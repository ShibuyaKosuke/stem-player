"""紹介ページのダウンロードボタンに、最新のリリースの版と更新日時（日本時間）を書き込む。

使い方: gh release view --json tagName,publishedAt | python3 site/fill_release.py <index.html>
公開するとき（.github/workflows/pages.yml）に、公開用の写しに対して動かす。
"""
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PLACE = "<!-- release -->"  # index.html の、版と日時を入れる場所


def label(release):
    version = re.fullmatch(r"v(\d+\.\d+\.\d+)", release["tagName"])
    if not version:
        raise ValueError(f"版の形が正しくありません: {release['tagName']!r}")
    at = datetime.strptime(release["publishedAt"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    at = at.astimezone(timezone(timedelta(hours=9)))
    return (f'<small>バージョン {version[1]}<br>'
            f'<time datetime="{at.isoformat()}">{at.year}年{at.month}月{at.day}日 {at:%H:%M} 更新</time></small>')


def fill(html, release):
    if PLACE not in html:
        raise ValueError(f"{PLACE} がありません")
    return html.replace(PLACE, label(release))


if __name__ == "__main__":
    page = Path(sys.argv[1])
    page.write_text(fill(page.read_text(encoding="utf-8"), json.load(sys.stdin)), encoding="utf-8")
