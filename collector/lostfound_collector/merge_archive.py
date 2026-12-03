"""검증한 사진 ZIP을 기존 DB에 병합하고 중복 출처를 보존한다.

python -m lostfound_collector.merge_archive photos.zip --db data/lost_found.sqlite3
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import sqlite3
import stat
import struct
import tempfile
import uuid
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import quote

from PIL import Image, ImageOps

from .import_found_items import MAX_IMAGE_BYTES, ImageRejected, inspect_image
from .storage import DEFAULT_DB_PATH, STORED_FIELDS, FoundItemStore

MAX_ARCHIVE_BYTES = 2 * 1024**3
MAX_ARCHIVE_MEMBERS = 2000
MAX_TOTAL_UNCOMPRESSED = 2 * 1024**3
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


class MergeFailure(RuntimeError):
    pass


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inside(root: Path, relative: str | Path) -> Path:
    value = Path(relative)
    if value.is_absolute() or ".." in value.parts or PureWindowsPath(str(relative)).drive:
        raise MergeFailure("데이터 폴더 밖의 경로는 사용할 수 없습니다.")
    path = (root / value).resolve()
    if not path.is_relative_to(root):
        raise MergeFailure("데이터 폴더 밖으로 연결된 경로는 사용할 수 없습니다.")
    return path


def image_info(content: bytes) -> dict:
    extension, width, height = inspect_image(content)
    sha = hashlib.sha256(content).hexdigest()
    with Image.open(io.BytesIO(content)) as image:
        # 여러 프레임의 차이를 지우지 않도록 움직이는 GIF는 바이트 중복만 합친다.
        if getattr(image, "n_frames", 1) > 1:
            pixel_hash = "animated:" + sha
        else:
            with ImageOps.exif_transpose(image) as oriented:
                with oriented.convert("RGB") as rgb:
                    digest = hashlib.sha256(struct.pack(">II", *rgb.size))
                    digest.update(rgb.tobytes())
                    pixel_hash = digest.hexdigest()
    return {"sha256": sha, "pixel_hash": pixel_hash, "extension": extension,
            "width": width, "height": height, "bytes": len(content)}


def archive_members(archive: zipfile.ZipFile) -> tuple[list[zipfile.ZipInfo], list[str]]:
    entries = archive.infolist()
    if len(entries) > MAX_ARCHIVE_MEMBERS:
        raise MergeFailure("ZIP 항목 수가 허용 범위를 넘습니다.")
    if sum(entry.file_size for entry in entries) > MAX_TOTAL_UNCOMPRESSED:
        raise MergeFailure("ZIP 압축 해제 크기가 허용 범위를 넘습니다.")
    selected, ignored, names = [], [], set()
    for entry in entries:
        name = entry.filename.replace("\\", "/")
        path = PurePosixPath(name)
        mode = (entry.external_attr >> 16) & 0xFFFF
        if (not name or "\x00" in name or len(name) > 512 or path.is_absolute()
                or PureWindowsPath(name).drive or ".." in path.parts
                or stat.S_ISLNK(mode) or stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR}
                or entry.flag_bits & 1):
            raise MergeFailure("ZIP에 안전하지 않은 경로, 링크 또는 암호화 항목이 있습니다.")
        normalized = str(path)
        if normalized in names:
            raise MergeFailure("ZIP 안에 같은 경로의 항목이 여러 개 있습니다.")
        names.add(normalized)
        if entry.is_dir():
            continue
        if entry.file_size > MAX_IMAGE_BYTES:
            raise MergeFailure("ZIP 항목 하나의 크기가 10MB를 넘습니다.")
        if path.suffix.lower() not in IMAGE_SUFFIXES:
            ignored.append(entry.filename)
            continue
        selected.append(entry)
    if not selected:
        raise MergeFailure("ZIP 안에 지원하는 사진이 없습니다.")
    return selected, ignored


def member_bytes(archive: zipfile.ZipFile, entry: zipfile.ZipInfo) -> bytes:
    with archive.open(entry) as source:
        content = source.read(MAX_IMAGE_BYTES + 1)
    if len(content) > MAX_IMAGE_BYTES:
        raise MergeFailure("ZIP 사진 크기가 10MB를 넘습니다.")
    return content


def decoded_rows(connection: sqlite3.Connection) -> list[dict]:
    rows = [dict(row) for row in connection.execute("SELECT * FROM found_items ORDER BY id")]
    for row in rows:
        row["raw_json"] = json.loads(row["raw_json"])
    return rows


def source_key(record: dict) -> tuple[str, str, str]:
    archive = record.get("raw_json", {}).get("archive", {}) if isinstance(record.get("raw_json"), dict) else {}
    if record["source"] == "user_archive" and archive.get("sha256") and archive.get("member"):
        return archive["sha256"] + "/" + archive["member"], archive["member"], archive["sha256"]
    return json.dumps([record["atc_id"], str(record["fd_sn"])], ensure_ascii=False), record["image_path"], ""


def add_source(connection: sqlite3.Connection, canonical_id: int, record: dict) -> None:
    key, original, archive_sha = source_key(record)
    connection.execute(
        "INSERT INTO dataset_sources(canonical_item_id,source,source_record_key,original_name,archive_sha256,raw_record_json) "
        "VALUES(?,?,?,?,?,?) ON CONFLICT(source,source_record_key) DO UPDATE SET canonical_item_id=excluded.canonical_item_id",
        (canonical_id, record["source"], key, original, archive_sha, json.dumps(record, ensure_ascii=False, sort_keys=True)),
    )


def archive_record(member: str, info: dict, archive_sha: str, image_path: str, archive_name: str) -> dict:
    raw = {"archive": {"sha256": archive_sha, "member": member}, "image": info,
           "original_name": member, "archive_name": archive_name, "archive_sha256": archive_sha}
    return FoundItemStore._prepare({
        "source": "user_archive", "atc_id": "ZIP-" + info["sha256"][:24], "fd_sn": "1",
        "item_name": PurePosixPath(member.replace("\\", "/")).stem, "category": "미분류",
        "image_url": f"archive://{archive_sha}/{quote(member, safe='/')}",
        "image_path": image_path, "image_sha256": info["sha256"],
        "image_width": info["width"], "image_height": info["height"], "raw_json": raw,
    })


def load_reviewed(path: Path | None, archive_sha: str, members: set[str], rows: dict[int, dict],
                  canonical_ids: dict[int, int]) -> dict[str, int]:
    if path is None:
        return {}
    content = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if content.get("archive_sha256") != archive_sha or not isinstance(content.get("duplicates"), list):
        raise MergeFailure("검토한 중복 목록의 ZIP 해시 또는 형식이 일치하지 않습니다.")
    result = {}
    for entry in content["duplicates"]:
        if not isinstance(entry, dict):
            raise MergeFailure("검토한 중복 목록 항목의 형식이 올바르지 않습니다.")
        member, target = entry.get("member"), entry.get("canonical_item_id")
        if (not isinstance(member, str) or member not in members or member in result
                or isinstance(target, bool) or not isinstance(target, int) or target not in rows
                or entry.get("canonical_sha256") != rows[target]["image_sha256"]
                or not isinstance(entry.get("reason"), str) or not entry["reason"].strip()):
            raise MergeFailure("검토한 중복 목록의 사진 이름, 대상 ID 또는 해시가 일치하지 않습니다.")
        result[member] = canonical_ids[target]
    return result


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            json.dump(value, output, ensure_ascii=False, indent=2)
            output.write("\n")
        temporary.replace(path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


def merge_archive(zip_path: Path, db_path: Path = DEFAULT_DB_PATH,
                  reviewed_duplicates: Path | None = None) -> dict:
    zip_path, db_path = Path(zip_path).resolve(), Path(db_path).resolve()
    if not db_path.is_file():
        raise MergeFailure("기존 SQLite DB 파일이 없습니다.")
    if not zip_path.is_file() or zip_path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise MergeFailure("ZIP 파일이 없거나 크기가 허용 범위를 넘습니다.")
    data_dir = db_path.parent
    archive_sha = file_hash(zip_path)
    with closing(sqlite3.connect(db_path, timeout=30)) as connection, zipfile.ZipFile(zip_path) as archive:
        connection.row_factory = sqlite3.Row
        rows = decoded_rows(connection)
        row_by_id = {row["id"]: row for row in rows}
        canonical_ids, by_sha, by_pixels, existing_info = {}, {}, {}, {}
        kept = {}
        for row in rows:
            path = inside(data_dir, row["image_path"])
            if not path.is_file() or path.stat().st_size > MAX_IMAGE_BYTES:
                raise MergeFailure(f"기존 사진이 없거나 너무 큽니다: 항목 {row['id']}")
            info = image_info(path.read_bytes())
            if (info["sha256"] != row["image_sha256"] or info["width"] != row["image_width"]
                    or info["height"] != row["image_height"]):
                raise MergeFailure(f"기존 사진의 해시 또는 크기가 DB와 다릅니다: 항목 {row['id']}")
            existing_info[row["id"]] = info
            canonical = by_sha.get(info["sha256"], by_pixels.get(info["pixel_hash"]))
            if canonical is None:
                canonical = row["id"]
                kept[canonical] = row
            canonical_ids[row["id"]] = canonical
            by_sha[info["sha256"]] = canonical
            by_pixels[info["pixel_hash"]] = canonical
        entries, ignored = archive_members(archive)
        incoming = [(entry, image_info(member_bytes(archive, entry))) for entry in entries]
        reviewed = load_reviewed(reviewed_duplicates, archive_sha, {entry.filename for entry in entries},
                                 row_by_id, canonical_ids)
        next_id = max(row_by_id, default=0) + 1
        additions, sources, member_report = [], [], []
        exact_count = reviewed_count = 0
        for entry, info in incoming:
            exact = by_sha.get(info["sha256"], by_pixels.get(info["pixel_hash"]))
            approved = reviewed.get(entry.filename)
            if exact is not None and approved is not None and exact != approved:
                raise MergeFailure("검토한 중복 대상과 정확히 일치하는 사진 대상이 서로 다릅니다.")
            canonical = exact if exact is not None else approved
            if canonical is None:
                canonical = next_id
                next_id += 1
                relative = f"images/{info['sha256']}.{info['extension']}"
                record = archive_record(entry.filename, info, archive_sha, relative, zip_path.name)
                record["id"] = canonical
                record["raw_json"] = json.loads(record["raw_json"])
                kept[canonical] = record
                additions.append((entry, info, record))
                match = "new"
            else:
                match = "exact" if exact is not None else "reviewed"
                exact_count += match == "exact"
                reviewed_count += match == "reviewed"
            by_sha[info["sha256"]] = canonical
            by_pixels[info["pixel_hash"]] = canonical
            source = archive_record(entry.filename, info, archive_sha, kept[canonical]["image_path"], zip_path.name)
            source["raw_json"] = json.loads(source["raw_json"])
            sources.append((canonical, source))
            member_report.append({"member": entry.filename, "canonical_item_id": canonical,
                                  "match": match, "sha256": info["sha256"]})
        removed_ids = [item_id for item_id, canonical in canonical_ids.items() if item_id != canonical]
        run_name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "-" + archive_sha[:12] + "-" + uuid.uuid4().hex[:6]
        backup_dir = inside(data_dir, Path("backups") / run_name)
        report_path = inside(data_dir, Path("imports") / archive_sha[:16] / "merge_report.json")
        inside(data_dir, "images").mkdir(parents=True, exist_ok=True)
        backup_dir.mkdir(parents=True, exist_ok=False)
        backup_db = backup_dir / "before.sqlite3"
        with closing(sqlite3.connect(backup_db)) as backup:
            connection.backup(backup)
        referenced_paths = {inside(data_dir, row["image_path"]) for row in kept.values()}
        removals, backed_paths = [], set()
        for item_id in removed_ids:
            row = row_by_id[item_id]
            original = inside(data_dir, row["image_path"])
            if original in referenced_paths or original in backed_paths:
                continue
            backup_image = inside(backup_dir, Path("removed_images") / row["image_path"])
            backup_image.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, backup_image)
            if file_hash(backup_image) != row["image_sha256"]:
                raise MergeFailure("중복 사진 백업 검증에 실패했습니다. DB는 변경하지 않았습니다.")
            removals.append({"original_path": row["image_path"],
                             "backup_path": backup_image.relative_to(backup_dir).as_posix(),
                             "sha256": row["image_sha256"], "canonical_item_id": canonical_ids[item_id], "removed": False})
            backed_paths.add(original)
        manifest = {"archive_sha256": archive_sha, "database_backup": str(backup_db), "removed_images": removals}
        atomic_json(backup_dir / "manifest.json", manifest)
        try:
            connection.execute("BEGIN IMMEDIATE")
            if decoded_rows(connection) != rows:
                raise MergeFailure("검증 중 DB가 변경되었습니다. 다시 실행하세요.")
            connection.execute("""CREATE TABLE IF NOT EXISTS dataset_sources (
                id INTEGER PRIMARY KEY, canonical_item_id INTEGER NOT NULL,
                source TEXT NOT NULL, source_record_key TEXT NOT NULL, original_name TEXT NOT NULL,
                archive_sha256 TEXT NOT NULL DEFAULT '', raw_record_json TEXT NOT NULL,
                UNIQUE(source, source_record_key))""")
            for row in rows:
                add_source(connection, canonical_ids[row["id"]], row)
            for item_id in removed_ids:
                connection.execute("UPDATE dataset_sources SET canonical_item_id=? WHERE canonical_item_id=?",
                                   (canonical_ids[item_id], item_id))
                connection.execute("DELETE FROM found_items WHERE id=?", (item_id,))
            for entry, info, record in additions:
                destination = inside(data_dir, record["image_path"])
                content = member_bytes(archive, entry)
                if hashlib.sha256(content).hexdigest() != info["sha256"]:
                    raise MergeFailure("검증 후 ZIP 내용이 변경되었습니다.")
                if destination.exists():
                    if not destination.is_file() or file_hash(destination) != info["sha256"]:
                        raise MergeFailure("저장하려는 사진 이름에 다른 파일이 있습니다.")
                else:
                    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".part", delete=False) as output:
                        temporary = Path(output.name)
                        output.write(content)
                    temporary.replace(destination)
                prepared = FoundItemStore._prepare(record)
                connection.execute(
                    "INSERT INTO found_items(id," + ",".join(STORED_FIELDS) + ") VALUES (:id," +
                    ",".join(":" + field for field in STORED_FIELDS) + ")", {**prepared, "id": record["id"]})
            for canonical, record in sources:
                add_source(connection, canonical, record)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        warnings = []
        for removal in removals:
            canonical = kept[removal["canonical_item_id"]]
            original = inside(data_dir, removal["original_path"])
            canonical_path = inside(data_dir, canonical["image_path"])
            backup_image = inside(backup_dir, removal["backup_path"])
            try:
                if (file_hash(canonical_path) != canonical["image_sha256"]
                        or file_hash(backup_image) != removal["sha256"]
                        or file_hash(original) != removal["sha256"]):
                    raise OSError("사진 검증 실패")
                original.unlink()
                removal["removed"] = True
            except OSError:
                warnings.append(f"중복 사진 보관/삭제를 확인하세요: {removal['original_path']}")
        atomic_json(backup_dir / "manifest.json", manifest)
        report = {"archive": str(zip_path), "archive_sha256": archive_sha,
                  "existing_before": len(rows), "existing_after": len(rows) - len(removed_ids),
                  "existing_rows_removed": len(removed_ids), "new_items": len(additions),
                  "duplicate_incoming": exact_count + reviewed_count,
                  "duplicate_incoming_exact": exact_count, "duplicate_incoming_reviewed": reviewed_count,
                  "archive_images": len(entries), "ignored_members": ignored,
                  "final_items": connection.execute("SELECT count(*) FROM found_items").fetchone()[0],
                  "final_unique_images": len(kept),
                  "provenance": connection.execute("SELECT count(*) FROM dataset_sources").fetchone()[0],
                  "backup": str(backup_db), "backup_manifest": str(backup_dir / "manifest.json"),
                  "report_path": str(report_path), "members": member_report, "warnings": warnings}
        atomic_json(report_path, report)
        return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip_path", type=Path)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--reviewed-duplicates", type=Path)
    args = parser.parse_args(argv)
    try:
        report = merge_archive(args.zip_path, args.db, args.reviewed_duplicates)
    except (MergeFailure, ImageRejected, OSError, ValueError, sqlite3.Error, zipfile.BadZipFile) as error:
        print(f"병합 중단: {error}")
        return 1
    print(json.dumps({key: value for key, value in report.items() if key != "members"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
