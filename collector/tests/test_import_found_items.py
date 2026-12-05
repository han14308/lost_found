"""사진 수집기의 네트워크 경계와 저장 조건. 실제 API 호출 없이 검증한다."""
import argparse
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

import httpx
from PIL import Image

from lostfound_collector.storage import FoundItemStore
from lostfound_collector.import_found_items import (
    DETAIL_OPERATION, LIST_OPERATION, ImageRejected, ImportFailure, PoliceClient,
    date_argument, import_items, inspect_image, parse_response, photo_url,
)


def png_bytes():
    output = io.BytesIO()
    Image.new("RGB", (8, 6), "blue").save(output, format="PNG")
    return output.getvalue()


def row(number, image=None):
    return {"atcId": f"F202611260000{number:04}", "fdSn": "1",
            "fdFilePathImg": image or f"https://www.lost112.go.kr/images/{number}.png",
            "fdPrdtNm": "파란 지갑", "prdtClNm": "지갑 > 남성용 지갑",
            "fdYmd": "2026-11-26", "depPlace": "예시 경찰서", "clrNm": "파랑"}


def xml(items, total=None):
    encoded = "".join("<item>" + "".join(f"<{key}>{escape(str(value))}</{key}>"
                                        for key, value in item.items()) + "</item>" for item in items)
    count = f"<totalCount>{total}</totalCount>" if total is not None else ""
    return f"<response><header><resultCode>00</resultCode></header><body><items>{encoded}</items>{count}</body></response>".encode()


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = FoundItemStore(Path(self.directory.name) / "found.sqlite3")
        self.requests = []

    def client(self, handler):
        def capture(request):
            self.requests.append(request)
            return handler(request)
        client = httpx.Client(transport=httpx.MockTransport(capture))
        self.addCleanup(client.close)
        return PoliceClient(client, "test%2Bkey%3D", delay=0, sleep=lambda _: None)

    def test_filter_verify_limit_pagination_and_resume(self):
        rows = [row(1, "https://www.lost112.go.kr/lostnfs/images/sub/img02_no_img.gif"),
                row(2), row(3), row(3), row(4), row(5)]
        def handler(request):
            if request.url.path.endswith(LIST_OPERATION):
                page = int(request.url.params["pageNo"])
                self.assertEqual(request.url.params["serviceKey"], "test+key=")
                return httpx.Response(200, content=xml(rows[(page - 1) * 2:page * 2], len(rows)))
            if request.url.path.endswith(DETAIL_OPERATION):
                item = next(value for value in rows if value["atcId"] == request.url.params["ATC_ID"])
                return httpx.Response(200, content=xml([{**item, "fdPlace": "역 입구", "orgNm": "예시 경찰서"}]))
            if request.url.path == "/images/2.png":
                return httpx.Response(200, content=b"<html>not an image</html>")
            return httpx.Response(200, content=png_bytes())
        api = self.client(handler)
        stats = import_items(api, self.store, limit=2, page_size=2, progress=lambda _: None)
        self.assertTrue(stats.complete)
        self.assertEqual(stats.total, 2)
        self.assertEqual(stats.pages, 3)
        self.assertEqual(stats.rejected_images, 1)
        self.assertEqual(self.store.count(), 2)
        items = self.store.list_items()["items"]
        self.assertEqual({item["atc_id"] for item in items}, {row(3)["atcId"], row(4)["atcId"]})
        self.assertTrue(all(item["found_place"] == "역 입구" for item in items))
        self.assertEqual(len(list((Path(self.directory.name) / "images").glob("*.png"))), 2)
        before = len(self.requests)
        resumed = import_items(api, self.store, limit=2, page_size=2, progress=lambda _: None)
        self.assertEqual(resumed.inserted, 0)
        self.assertEqual(len(self.requests), before)

    def test_api_errors_are_not_empty_results(self):
        for content in [b"<html>failure</html>",
                        b"<response><header><resultCode>30</resultCode><resultMsg>SECRET</resultMsg></header></response>",
                        b"<OpenAPI_ServiceResponse><cmmMsgHeader><returnReasonCode>20</returnReasonCode><errMsg>SECRET</errMsg></cmmMsgHeader></OpenAPI_ServiceResponse>"]:
            with self.subTest(content=content):
                with self.assertRaises(ImportFailure) as context:
                    parse_response(content)
                self.assertNotIn("SECRET", str(context.exception))
        self.assertEqual(parse_response(xml([], 0)), ([], 0))

    def test_key_is_decoded_once_without_converting_plus_to_space(self):
        client = self.client(lambda request: httpx.Response(200, content=xml([], 0)))
        client.list_items(1, 10)
        self.assertEqual(self.requests[0].url.params["serviceKey"], "test+key=")

    def test_bad_photo_urls_and_placeholder_urls_are_rejected(self):
        for value in [None, "", "https://www.lost112.go.kr/images/sub/img04_no_img.gif",
                      "https://minwon24.police.go.kr/images/sub/img02_no_img.gif",
                      "file:///etc/passwd", "http://127.0.0.1/test.jpg",
                      "https://lost112.go.kr.evil.example/image.jpg",
                      "https://minwon24.police.go.kr.evil.example/image.jpg",
                      "https://untrusted.minwon24.police.go.kr/image.jpg",
                      "https://user:password@lost112.go.kr/image.jpg",
                      "https://lost112.go.kr:123/image.jpg", "/images/sub/img04_no_img.gif"]:
            with self.subTest(value=value):
                self.assertIsNone(photo_url(value))
        self.assertEqual(photo_url("http://www.lost112.go.kr/image.jpg"), "https://www.lost112.go.kr/image.jpg")
        self.assertEqual(photo_url("https://minwon24.police.go.kr/images/uploadImg/20261126/photo.jpg"),
                         "https://minwon24.police.go.kr/images/uploadImg/20261126/photo.jpg")

    def test_redirect_is_checked_before_next_request(self):
        api = self.client(lambda request: httpx.Response(302, headers={"Location": "http://127.0.0.1/private"}))
        with self.assertRaises(ImageRejected):
            api.download_image("https://www.lost112.go.kr/image.jpg")
        self.assertEqual(len(self.requests), 1)

    def test_redirect_to_placeholder_is_rejected(self):
        api = self.client(lambda request: httpx.Response(302, headers={"Location": "/images/sub/img04_no_img.gif"}))
        with self.assertRaises(ImageRejected):
            api.download_image("https://www.lost112.go.kr/image.jpg")

    def test_image_response_is_capped(self):
        api = self.client(lambda request: httpx.Response(200, content=b"x" * 100))
        with patch("lostfound_collector.import_found_items.MAX_IMAGE_BYTES", 50):
            with self.assertRaises(ImageRejected):
                api.download_image("https://www.lost112.go.kr/image.jpg")

    def test_invalid_and_truncated_image_data(self):
        self.assertEqual(inspect_image(png_bytes()), ("png", 8, 6))
        for content in [b"", b"<html>error</html>", png_bytes()[:25]]:
            with self.subTest(content=content):
                with self.assertRaises(ImageRejected):
                    inspect_image(content)

    def test_http_retries_are_bounded_and_errors_do_not_leak_keys(self):
        api = self.client(lambda request: httpx.Response(503, text="test+key="))
        with self.assertRaises(ImportFailure) as context:
            api.list_items(1, 10)
        self.assertEqual(len(self.requests), 3)
        self.assertNotIn("test", str(context.exception))

    def test_detail_identity_must_match(self):
        api = self.client(lambda request: httpx.Response(200, content=xml([row(2)])))
        self.assertIsNone(api.detail(row(1)["atcId"], "1"))

    def test_partial_run_retains_progress_and_exits_incomplete(self):
        def handler(request):
            if request.url.path.endswith(LIST_OPERATION):
                return httpx.Response(200, content=xml([row(1)], 1))
            if request.url.path.endswith(DETAIL_OPERATION):
                return httpx.Response(200, content=xml([row(1)]))
            return httpx.Response(200, content=png_bytes())
        stats = import_items(self.client(handler), self.store, limit=2, progress=lambda _: None)
        self.assertFalse(stats.complete)
        self.assertEqual(stats.total, 1)
        self.assertEqual(self.store.count(), 1)

    def test_repeated_page_aborts_without_false_success(self):
        placeholder = row(1, "https://www.lost112.go.kr/images/no_img.gif")
        api = self.client(lambda request: httpx.Response(200, content=xml([placeholder], 50)))
        with self.assertRaises(ImportFailure):
            import_items(api, self.store, limit=2, max_pages=3, progress=lambda _: None)

    def test_date_validation(self):
        self.assertEqual(date_argument("2026-11-26"), "20261126")
        self.assertEqual(date_argument("20261126"), "20261126")
        for value in ["2026112", "2026-02-30", "garbage"]:
            with self.assertRaises(argparse.ArgumentTypeError):
                date_argument(value)

    def test_five_failed_images_stop_and_preserve_database(self):
        rows = [row(number) for number in range(1, 7)]
        def handler(request):
            if request.url.path.endswith(LIST_OPERATION):
                return httpx.Response(200, content=xml(rows, len(rows)))
            if request.url.path.endswith(DETAIL_OPERATION):
                item = next(value for value in rows if value["atcId"] == request.url.params["ATC_ID"])
                return httpx.Response(200, content=xml([item]))
            return httpx.Response(404)
        with self.assertRaises(ImportFailure):
            import_items(self.client(handler), self.store, limit=2, progress=lambda _: None)
        self.assertEqual(self.store.count(), 0)
        photo_requests = [request for request in self.requests if request.url.host == "www.lost112.go.kr"]
        self.assertEqual(len(photo_requests), 5)

    def test_resume_rejects_missing_or_corrupted_existing_photos(self):
        def handler(request):
            if request.url.path.endswith(LIST_OPERATION):
                return httpx.Response(200, content=xml([row(1)], 1))
            if request.url.path.endswith(DETAIL_OPERATION):
                return httpx.Response(200, content=xml([row(1)]))
            return httpx.Response(200, content=png_bytes())
        api = self.client(handler)
        import_items(api, self.store, limit=1, progress=lambda _: None)
        saved = Path(self.directory.name) / self.store.list_items()["items"][0]["image_path"]
        saved.write_bytes(b"damaged")
        with self.assertRaises(ImportFailure):
            import_items(api, self.store, limit=1, progress=lambda _: None)
        saved.unlink()
        with self.assertRaises(ImportFailure):
            import_items(api, self.store, limit=1, progress=lambda _: None)


if __name__ == "__main__":
    unittest.main()
