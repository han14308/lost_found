"""습득물 원본 조회와 별도 이미지 판독·검수 API."""
import ipaddress
import re
import tempfile
import threading
import warnings
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field

from lostfound_collector.annotations import (
    AnnotationConflict, AnnotationNotFound, AnnotationNotInitialized,
    AnnotationStore, AnnotationValidationError, DEFAULT_OPTIONS_PATH, REVIEW_METADATA_FIELDS, load_label_options,
)
from lostfound_collector.storage import DEFAULT_DB_PATH, FoundItemStore


class AnnotationSaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    annotation: dict
    status: Literal["draft", "reviewed"]
    expected_revision: int = Field(ge=0, strict=True)
    review_metadata: dict | None = None


def require_local_write(request: Request):
    """로컬 API의 DNS rebinding/다른 사이트에서 발생한 브라우저 저장을 거부한다."""
    try:
        remote = ipaddress.ip_address(request.client.host if request.client else "")
        loopback = remote.is_loopback or bool(getattr(remote, "ipv4_mapped", None)
                                             and remote.ipv4_mapped.is_loopback)
        target = urlsplit(str(request.url))
        if not loopback or target.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError
        origin = request.headers.get("origin")
        if origin is not None:
            parsed = urlsplit(origin)
            def origin_key(url):
                return (url.scheme, url.hostname, url.port or (443 if url.scheme == "https" else 80))
            if (parsed.scheme not in {"http", "https"} or parsed.username or parsed.password
                    or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
                    or origin_key(parsed) != origin_key(target)):
                raise ValueError
        if request.headers.get("sec-fetch-site", "same-origin") not in {"same-origin", "none"}:
            raise ValueError
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise ValueError
    except ValueError:
        raise HTTPException(403, "현재 로컬 페이지에서만 검수 결과를 저장할 수 있습니다.") from None


def create_router(db_path: Path = DEFAULT_DB_PATH, options_path: Path = DEFAULT_OPTIONS_PATH) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["공공데이터 습득물"])
    store = FoundItemStore(db_path)
    annotations = AnnotationStore(db_path, options_path=options_path)
    thumbnail_slots = threading.BoundedSemaphore(2)

    def get_item(item_id: int) -> dict:
        if not Path(db_path).is_file():
            raise HTTPException(404, "수집된 습득물이 없습니다.")
        item = store.get(item_id)
        if item is None:
            raise HTTPException(404, "습득물을 찾을 수 없습니다.")
        return item

    def add_image_links(item: dict) -> dict:
        item["photo_url"] = f"/api/found-items/{item['id']}/image"
        item["thumbnail_url"] = f"/api/found-items/{item['id']}/thumbnail"
        return item

    def image_path(item: dict) -> Path:
        data_dir = Path(db_path).resolve().parent
        path = (data_dir / item["image_path"]).resolve()
        if not path.is_relative_to(data_dir) or not path.is_file():
            raise HTTPException(404, "사진 파일을 찾을 수 없습니다.")
        return path

    @router.get("/found-items")
    def list_items(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
                   q: str = Query("", max_length=200), category: str = Query("", max_length=200),
                   sort: Literal["newest", "oldest", "name"] = "newest",
                   annotation_status: Literal["", "pending", "draft", "reviewed"] = ""):
        if not Path(db_path).is_file():
            return {"items": [], "total": 0, "limit": limit, "offset": offset}
        result = store.list_items(limit=limit, offset=offset, q=q, category=category, sort=sort,
                                  annotation_status=annotation_status)
        for item in result["items"]:
            add_image_links(item)
        return result

    @router.get("/found-items/stats")
    def stats():
        if not Path(db_path).is_file():
            return {"total": 0, "categories": [], "latest_fetched_at": None}
        return store.stats()

    @router.get("/annotation-options")
    def annotation_options():
        try:
            return load_label_options(options_path)
        except (OSError, ValueError):
            raise HTTPException(503, "판독 선택값 파일을 불러올 수 없습니다.") from None

    @router.get("/annotation-stats")
    def annotation_stats():
        return annotations.stats()

    @router.get("/found-items/{item_id}/annotation")
    def annotation(item_id: int):
        try:
            return annotations.get(item_id)
        except AnnotationNotFound as error:
            raise HTTPException(404, str(error)) from None

    @router.put("/found-items/{item_id}/annotation")
    def save_annotation(item_id: int, body: AnnotationSaveRequest, request: Request):
        require_local_write(request)
        try:
            if body.review_metadata is not None and not set(body.review_metadata).issubset(REVIEW_METADATA_FIELDS):
                raise AnnotationValidationError("이전 판독값과 변환 이력은 읽기 전용입니다.")
            return annotations.save(item_id, body.annotation, status=body.status,
                                    expected_revision=body.expected_revision, review_metadata=body.review_metadata)
        except AnnotationValidationError as error:
            raise HTTPException(422, str(error)) from None
        except AnnotationNotFound as error:
            raise HTTPException(404, str(error)) from None
        except AnnotationConflict as error:
            raise HTTPException(409, {"message": str(error), "current_revision": error.current_revision}) from None
        except AnnotationNotInitialized as error:
            raise HTTPException(503, str(error)) from None
        except (OSError, ValueError):
            raise HTTPException(503, "판독 선택값 파일을 불러올 수 없습니다.") from None

    @router.get("/found-items/{item_id}")
    def detail(item_id: int):
        item = get_item(item_id)
        envelope = annotations.get(item_id)
        item["annotation_status"] = envelope["status"]
        item["annotation"] = envelope["annotation"]
        item["schema_version"] = envelope["schema_version"]
        item["review_metadata"] = envelope["review_metadata"]
        item["schema_compatible"] = envelope["schema_compatible"]
        item["validation_errors"] = envelope["validation_errors"]
        return add_image_links(item)

    @router.get("/found-items/{item_id}/image")
    def photo(item_id: int):
        item = get_item(item_id)
        return FileResponse(image_path(item))

    @router.get("/found-items/{item_id}/thumbnail")
    def thumbnail(item_id: int):
        item = get_item(item_id)
        original = image_path(item)
        data_dir = Path(db_path).resolve().parent
        cache_dir = (data_dir / "thumbnails").resolve()
        digest = item["image_sha256"]
        if not cache_dir.is_relative_to(data_dir) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            raise HTTPException(404, "사진 미리보기를 만들 수 없습니다.")
        cached = (cache_dir / f"{item['id']}_{digest.lower()}.webp").resolve()
        if not cached.is_relative_to(cache_dir):
            raise HTTPException(404, "사진 미리보기를 만들 수 없습니다.")
        temporary = None
        try:
            with thumbnail_slots:
                if not cached.is_file():
                    with warnings.catch_warnings():
                        warnings.simplefilter("error", Image.DecompressionBombWarning)
                        with Image.open(original) as source:
                            if source.width * source.height > 40_000_000:
                                raise ValueError("Image too large")
                            source.load()
                            with ImageOps.exif_transpose(source) as oriented:
                                oriented.thumbnail((640, 480), Image.Resampling.LANCZOS)
                                with oriented.convert("RGBA" if "A" in oriented.getbands() or "transparency" in oriented.info else "RGB") as preview:
                                    cache_dir.mkdir(parents=True, exist_ok=True)
                                    with tempfile.NamedTemporaryFile(dir=cache_dir, suffix=".tmp", delete=False) as output:
                                        temporary = Path(output.name)
                                        preview.save(output, format="WEBP", quality=82, method=4)
                                    temporary.replace(cached)
            return FileResponse(cached, media_type="image/webp")
        except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError,
                Image.DecompressionBombWarning):
            raise HTTPException(404, "사진 미리보기를 만들 수 없습니다.") from None
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    return router


router = create_router()
