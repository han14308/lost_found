"""경찰청 습득물 API에서 실제 사진이 있는 항목을 SQLite로 가져온다.

실행(collector 폴더): python -m lostfound_collector --limit 300
인증키는 collector/.env의 DATA_GO_KR_SERVICE_KEY에 입력한다.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import sqlite3
import sys
import time
import warnings
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

import httpx
from dotenv import load_dotenv
from PIL import Image, UnidentifiedImageError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lostfound_collector.storage import DEFAULT_DB_PATH, FoundItemStore

API_BASE = "https://apis.data.go.kr/1320000/LosfundInfoInqireService"
LIST_OPERATION = "getLosfundInfoAccToClAreaPd"
DETAIL_OPERATION = "getLosfundDetailInfo"
SOURCE = "police"
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
PLACEHOLDER = re.compile(r"no[_-]?(?:img|image)|default|placeholder", re.I)


class ImportFailure(RuntimeError):
    """키나 요청 URL을 포함하지 않는 사용자용 오류."""


class ImageRejected(ValueError):
    """다운로드할 수 없거나 검증을 통과하지 못한 사진."""


def photo_url(value: str | None) -> str | None:
    """공식 이미지 호스트만 허용하고 HTTP 주소는 HTTPS로 정규화한다."""
    value = (value or "").strip()
    if not value or PLACEHOLDER.search(unquote(value)):
        return None
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme not in {"http", "https"}
                or parsed.username or parsed.password
                or parsed.port not in {None, 80, 443}
                or not (host in {"lost112.go.kr", "minwon24.police.go.kr"}
                        or host.endswith(".lost112.go.kr"))):
            return None
    except ValueError:
        return None
    return urlunsplit(("https", host, parsed.path, parsed.query, ""))


def parse_response(content: bytes) -> tuple[list[dict[str, str]], int | None]:
    """정상 XML과 API 인증/쿼터 오류를 구별한다."""
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        raise ImportFailure("API가 올바른 XML을 반환하지 않았습니다.") from None
    for element in root.iter():
        element.tag = element.tag.rsplit("}", 1)[-1]
    gateway_error = root.findtext(".//returnReasonCode")
    code = root.findtext(".//resultCode")
    if gateway_error is not None:
        safe_code = re.sub(r"[^A-Za-z0-9_-]", "", gateway_error)[:20]
        raise ImportFailure(f"공공데이터 API 오류 코드 {safe_code}: 인증키·승인 상태·호출 한도를 확인하세요.")
    if code is None or code.strip() not in {"00", "0", "0000"}:
        safe_code = re.sub(r"[^A-Za-z0-9_-]", "", code or "missing")[:20]
        raise ImportFailure(f"경찰청 API 오류 코드 {safe_code}: 인증키·승인 상태·호출 한도를 확인하세요.")
    items = [{child.tag: (child.text or "").strip() for child in item}
             for item in root.findall(".//item")]
    total_text = root.findtext(".//totalCount")
    try:
        total = int(total_text) if total_text is not None else None
        if total is not None and total < 0:
            raise ValueError
    except ValueError:
        raise ImportFailure("API의 전체 건수 값이 잘못되었습니다.") from None
    return items, total


class PoliceClient:
    def __init__(self, client: httpx.Client, service_key: str, delay: float = 0.15,
                 retries: int = 3, sleep: Callable[[float], None] = time.sleep):
        self.client = client
        self.key = unquote(service_key.strip())
        self.delay = delay
        self.retries = retries
        self.sleep = sleep

    def request(self, operation: str, params: dict) -> tuple[list[dict], int | None]:
        for attempt in range(self.retries):
            self.sleep(self.delay)
            try:
                response = self.client.get(f"{API_BASE}/{operation}",
                                           params={"serviceKey": self.key, **params})
            except httpx.RequestError:
                if attempt + 1 < self.retries:
                    self.sleep(2 ** attempt)
                    continue
                raise ImportFailure("경찰청 API에 연결하지 못했습니다. 저장한 데이터는 유지됩니다.") from None
            if response.status_code == 429 or response.status_code >= 500:
                if attempt + 1 < self.retries:
                    self.sleep(2 ** attempt)
                    continue
            if response.status_code != 200:
                raise ImportFailure(f"경찰청 API HTTP {response.status_code}: 인증키·승인 상태·호출 한도를 확인하세요.")
            return parse_response(response.content)
        raise ImportFailure("경찰청 API 재시도 횟수를 초과했습니다.")

    def list_items(self, page: int, page_size: int, start_date: str | None = None,
                   end_date: str | None = None) -> tuple[list[dict], int | None]:
        params = {"pageNo": page, "numOfRows": page_size}
        if start_date:
            params["START_YMD"] = start_date
        if end_date:
            params["END_YMD"] = end_date
        return self.request(LIST_OPERATION, params)

    def detail(self, atc_id: str, fd_sn: str) -> dict | None:
        items, _ = self.request(DETAIL_OPERATION, {"ATC_ID": atc_id, "FD_SN": fd_sn})
        if not items:
            return None
        item = items[0]
        if item.get("atcId") != atc_id or item.get("fdSn") != fd_sn:
            return None
        return item

    def download_image(self, url: str) -> bytes:
        current = photo_url(url)
        if not current:
            raise ImageRejected("사진 주소가 없거나 허용되지 않습니다.")
        image_retries = min(self.retries, 2)
        for redirect in range(6):
            for attempt in range(image_retries):
                self.sleep(self.delay)
                try:
                    with self.client.stream("GET", current, follow_redirects=False, timeout=10) as response:
                        if response.status_code in {301, 302, 303, 307, 308}:
                            current = photo_url(urljoin(current, response.headers.get("location", "")))
                            if not current or redirect == 5:
                                raise ImageRejected("사진 리디렉션 주소가 허용되지 않습니다.")
                            break
                        if response.status_code == 429 or response.status_code >= 500:
                            if attempt + 1 < image_retries:
                                self.sleep(2 ** attempt)
                                continue
                        if response.status_code != 200:
                            raise ImageRejected(f"사진 HTTP {response.status_code}")
                        chunks = []
                        size = 0
                        for chunk in response.iter_bytes():
                            size += len(chunk)
                            if size > MAX_IMAGE_BYTES:
                                raise ImageRejected("사진 용량이 10MB를 넘습니다.")
                            chunks.append(chunk)
                        return b"".join(chunks)
                except httpx.RequestError:
                    if attempt + 1 < image_retries:
                        self.sleep(2 ** attempt)
                        continue
                    raise ImageRejected("사진 다운로드에 실패했습니다.") from None
            else:
                raise ImageRejected("사진 재시도 횟수를 초과했습니다.")
        raise ImageRejected("사진 리디렉션 횟수를 초과했습니다.")


def inspect_image(content: bytes) -> tuple[str, int, int]:
    if not content or len(content) > MAX_IMAGE_BYTES:
        raise ImageRejected("사진이 비어 있거나 너무 큽니다.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(content)) as image:
                width, height = image.size
                extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif"}.get(image.format)
                if not extension or min(width, height) <= 1 or width * height > MAX_IMAGE_PIXELS:
                    raise ImageRejected("사진 형식 또는 크기가 올바르지 않습니다.")
                image.verify()
            with Image.open(io.BytesIO(content)) as image:
                image.load()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ImageRejected("파일이 온전한 사진이 아닙니다.") from None
    return extension, width, height


def make_item(summary: dict, detail: dict, image_url: str, image_path: str,
              digest: str, width: int, height: int) -> dict:
    merged = {**summary, **{key: value for key, value in detail.items() if value}}
    category = merged.get("prdtClNm", "").split(">", 1)
    return {
        "source": SOURCE, "atc_id": summary["atcId"], "fd_sn": summary["fdSn"],
        "item_name": merged.get("fdPrdtNm", ""),
        "category": category[0].strip(),
        "sub_category": category[1].strip() if len(category) > 1 else "",
        "found_date": merged.get("fdYmd", ""), "found_place": merged.get("fdPlace", ""),
        "storage_place": merged.get("depPlace", ""), "organization": merged.get("orgNm", ""),
        "contact": merged.get("tel", ""), "color": merged.get("clrNm", ""),
        "description": merged.get("uniq", ""), "image_url": image_url,
        "image_path": image_path, "image_sha256": digest,
        "image_width": width, "image_height": height,
        "raw_json": {"list": summary, "detail": detail},
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


@dataclass
class ImportStats:
    target: int
    initial: int
    total: int
    inserted: int = 0
    pages: int = 0
    scanned: int = 0
    skipped: int = 0
    rejected_images: int = 0

    @property
    def complete(self) -> bool:
        return self.total >= self.target


def verify_existing_images(store: FoundItemStore, data_dir: Path) -> None:
    """DB 행 수만으로 사진이 보존되어 있다고 판단하지 않는다."""
    offset = 0
    while True:
        items = store.list_items(limit=100, offset=offset)["items"]
        if not items:
            return
        for item in items:
            try:
                path = (data_dir / item["image_path"]).resolve()
                path.relative_to(data_dir)
                if path.stat().st_size > MAX_IMAGE_BYTES:
                    raise ImageRejected("사진 용량 초과")
                content = path.read_bytes()
                _, width, height = inspect_image(content)
                if (hashlib.sha256(content).hexdigest() != item["image_sha256"]
                        or width != item["image_width"] or height != item["image_height"]):
                    raise ImageRejected("저장된 사진과 메타데이터가 다름")
            except (OSError, ValueError):
                raise ImportFailure(f"기존 DB의 사진이 누락되었거나 손상되었습니다 (항목 {item['id']}). 사진을 복원한 뒤 다시 실행하세요.") from None
        offset += len(items)


def import_items(api: PoliceClient, store: FoundItemStore, *, limit: int = 300,
                 images_dir: Path | None = None, page_size: int = 100,
                 max_pages: int = 100, start_date: str | None = None,
                 end_date: str | None = None, progress: Callable[[str], None] = print) -> ImportStats:
    if limit <= 0 or page_size <= 0 or max_pages <= 0:
        raise ValueError("목표 건수, 페이지 크기, 최대 페이지는 양수여야 합니다.")
    store.initialize()
    data_dir = Path(store.db_path).resolve().parent
    images_dir = (images_dir or data_dir / "images").resolve()
    try:
        images_dir.relative_to(data_dir)
    except ValueError:
        raise ValueError("사진 폴더는 DB 파일과 같은 폴더 아래에 있어야 합니다.") from None
    stats = ImportStats(limit, store.count(), store.count())
    verify_existing_images(store, data_dir)
    if stats.complete:
        return stats
    images_dir.mkdir(parents=True, exist_ok=True)
    known = store.existing_identities()
    seen_pages = set()
    consecutive_image_failures = 0
    for page in range(1, max_pages + 1):
        summaries, total = api.list_items(page, page_size, start_date, end_date)
        stats.pages += 1
        if not summaries:
            break
        fingerprint = tuple((row.get("atcId"), row.get("fdSn")) for row in summaries)
        if fingerprint in seen_pages:
            raise ImportFailure("API가 같은 페이지를 반복했습니다. 저장한 데이터는 유지됩니다.")
        seen_pages.add(fingerprint)
        for summary in summaries:
            stats.scanned += 1
            atc_id, fd_sn = summary.get("atcId", ""), summary.get("fdSn", "")
            identity = (SOURCE, atc_id, fd_sn)
            candidate = photo_url(summary.get("fdFilePathImg"))
            if not atc_id or not fd_sn or identity in known or not candidate:
                stats.skipped += 1
                continue
            detail = api.detail(atc_id, fd_sn)
            if not detail:
                stats.skipped += 1
                continue
            if not (detail.get("fdPrdtNm") or summary.get("fdPrdtNm", "")).strip():
                stats.skipped += 1
                continue
            # 상세 조회에서 사진 없음이 명시되면 오래된 목록 사진을 사용하지 않는다.
            if detail.get("fdFilePathImg"):
                candidate = photo_url(detail["fdFilePathImg"])
            if not candidate:
                stats.skipped += 1
                continue
            try:
                content = api.download_image(candidate)
                extension, width, height = inspect_image(content)
            except ImageRejected as error:
                stats.rejected_images += 1
                consecutive_image_failures += 1
                progress(f"사진 제외: {error} (연속 {consecutive_image_failures}건)")
                if consecutive_image_failures >= 5:
                    raise ImportFailure("사진 다운로드/검증이 5건 연속 실패했습니다. 이미지 서버 연결을 확인한 뒤 다시 실행하세요. 저장한 데이터는 유지됩니다.") from None
                continue
            consecutive_image_failures = 0
            digest = hashlib.sha256(content).hexdigest()
            name = hashlib.sha256(f"{SOURCE}:{atc_id}:{fd_sn}".encode()).hexdigest()[:24]
            destination = images_dir / f"{name}.{extension}"
            temporary = destination.with_suffix(destination.suffix + ".part")
            try:
                temporary.write_bytes(content)
                temporary.replace(destination)
                item = make_item(summary, detail, candidate, destination.relative_to(data_dir).as_posix(),
                                 digest, width, height)
                store.upsert(item)
            except OSError:
                raise ImportFailure("DB 또는 사진 파일을 저장하지 못했습니다. 경로와 남은 공간을 확인하세요.") from None
            known.add(identity)
            stats.inserted += 1
            stats.total = store.count()
            if stats.inserted % 10 == 0 or stats.complete:
                progress(f"사진 검증 및 저장: {stats.total}/{limit}건")
            if stats.complete:
                return stats
        progress(f"{page}페이지 확인: 저장 {stats.total}/{limit}건, 사진 실패 {stats.rejected_images}건")
        if total is not None and stats.scanned >= total:
            break
    return stats


def date_argument(value: str) -> str:
    try:
        if not re.fullmatch(r"\d{8}|\d{4}-\d{2}-\d{2}", value):
            raise ValueError
        return datetime.strptime(value.replace("-", ""), "%Y%m%d").strftime("%Y%m%d")
    except ValueError:
        raise argparse.ArgumentTypeError("날짜는 YYYY-MM-DD 또는 YYYYMMDD로 입력하세요.") from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=300, help="DB의 목표 총 건수 (기본 300)")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--images-dir", type=Path, help="DB 폴더 아래 사진 저장 폴더 (기본 images)")
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--max-pages", type=int, default=100)
    parser.add_argument("--start-date", type=date_argument)
    parser.add_argument("--end-date", type=date_argument)
    parser.add_argument("--delay", type=float, default=0.15)
    args = parser.parse_args(argv)
    if min(args.limit, args.page_size, args.max_pages) < 1 or args.page_size > 100 or args.delay < 0:
        parser.error("건수·페이지는 양수, 페이지 크기는 100 이하, 대기시간은 0 이상이어야 합니다.")
    if args.start_date and args.end_date and args.start_date > args.end_date:
        parser.error("시작일은 종료일보다 늦을 수 없습니다.")
    load_dotenv(ROOT / ".env")
    key = os.getenv("DATA_GO_KR_SERVICE_KEY", "").strip()
    if not key:
        print(".env의 DATA_GO_KR_SERVICE_KEY에 공공데이터포털 일반 인증키를 입력하세요.", file=sys.stderr)
        return 2
    store = FoundItemStore(args.db)
    try:
        with httpx.Client(timeout=30, follow_redirects=False,
                          headers={"User-Agent": "lost-found-photo-import/1.0"}) as client:
            stats = import_items(PoliceClient(client, key, args.delay), store, limit=args.limit,
                                 images_dir=args.images_dir, page_size=args.page_size,
                                 max_pages=args.max_pages, start_date=args.start_date, end_date=args.end_date)
    except sqlite3.Error:
        print("수집 중단: SQLite 저장에 실패했습니다. DB 경로와 사용 상태를 확인하세요.", file=sys.stderr)
        return 1
    except (ImportFailure, ValueError, OSError) as error:
        print(f"수집 중단: {error}", file=sys.stderr)
        return 1
    import json
    print(json.dumps({**asdict(stats), "complete": stats.complete, "database": str(Path(args.db).resolve())},
                     ensure_ascii=False))
    if not stats.complete:
        print("목표 건수에 도달하지 못했습니다. 기간 또는 --max-pages를 늘려 다시 실행하세요.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
