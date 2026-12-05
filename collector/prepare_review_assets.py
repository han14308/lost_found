"""저장소 계약 스키마를 준비한다. --sheets 지정 시 사진 연락 인화지도 만든다."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from lostfound_collector.common_contract import write_schema_artifacts

BASE = Path(__file__).resolve().parent


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sheets", action="store_true", help="Codex 직접 판독용 연락 인화지도 다시 생성")
    args = parser.parse_args(argv)
    report = write_schema_artifacts(BASE / "schema")
    if not args.sheets:
        print(json.dumps(report, ensure_ascii=False))
        return
    out = BASE / "data" / "codex_review"
    out.mkdir(parents=True, exist_ok=True)
    database = BASE / "data" / "lost_found.sqlite3"
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        rows = [dict(row) for row in connection.execute("SELECT id,image_path FROM found_items ORDER BY id")]
    # API 원본 라벨을 표시하지 않는다. 판독값은 실제 사진에서만 얻는다.
    font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 22)
    manifest = []
    for index in range(0, len(rows), 16):
        group = rows[index:index + 16]
        sheet = Image.new("RGB", (1600, 1320), "#e6e9ef")
        draw = ImageDraw.Draw(sheet)
        for position, row in enumerate(group):
            x, y = (position % 4) * 400, (position // 4) * 330
            with Image.open(BASE / "data" / row["image_path"]) as source:
                preview = ImageOps.exif_transpose(source).convert("RGB")
                preview.thumbnail((388, 292), Image.Resampling.LANCZOS)
                sheet.paste(preview, (x + (400 - preview.width) // 2, y + 30 + (292 - preview.height) // 2))
            draw.text((x + 10, y + 3), f"ID {row['id']}", fill="#111827", font=font)
        path = out / f"sheet-{index // 16 + 1:02}.jpg"
        sheet.save(path, quality=90)
        manifest.append({"sheet": str(path), "items": group})
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({**report, "images": len(rows), "sheets": len(manifest)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
