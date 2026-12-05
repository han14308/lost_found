"""서울교통공사 사이버스테이션의 공개 노선도에서 역 정보를 조회한다."""
import json
import re
from time import monotonic
from urllib.request import urlopen

SOURCE_URL = "https://www.seoulmetro.co.kr/kr/getLineData.do"
_cache = None
_expires = 0


def parse_stations(text):
    # JavaScript를 실행하지 않고 노선/역의 문자열 속성만 읽는다.
    stations = {}
    blocks = re.findall(r'"attr"\s*:\s*\{(.*?)\}\s*,\s*"stations"\s*:\s*\[(.*?)\]', text, re.S)
    for attr, entries in blocks:
        label = re.search(r'"data-label"\s*:\s*("(?:\\.|[^"\\])*")', attr)
        if not label:
            continue
        line = json.loads(label.group(1))
        for entry in re.findall(r'\{([^{}]*)\}', entries):
            values = {key: json.loads(value) for key, value in re.findall(
                r'"([\w-]+)"\s*:\s*("(?:\\.|[^"\\])*")', entry)}
            name, code = values.get("station-nm"), values.get("station-cd")
            if not name or not code:
                continue
            # 같은 이름의 다른 역(예: 신촌)을 임의로 합치지 않는다.
            uid = values.get("data-uid") or code
            station = stations.setdefault((uid, name), {
                "station_id": uid, "station_name": name, "lines": [], "station_codes": {}})
            if line not in station["lines"]:
                station["lines"].append(line)
            station["station_codes"][line] = code
    if not stations:
        raise ValueError("공식 노선도에서 역 정보를 읽지 못했습니다.")
    return list(stations.values())


def load_stations():
    global _cache, _expires
    if _cache is None or monotonic() >= _expires:
        with urlopen(SOURCE_URL, timeout=5) as response:
            text = response.read(2_000_000).decode("utf-8")
        _cache = parse_stations(text)
        _expires = monotonic() + 3600
    return _cache


def lookup_station(place: str) -> dict:
    """장소에 언급된 역과 소속 노선 후보를 반환한다. 실제 탑승 노선은 확정하지 않는다."""
    place = place.strip()
    if not place or len(place) > 200:
        raise ValueError("장소는 1~200자로 입력하세요.")
    candidates = []
    for station in load_stations():
        name = station["station_name"]
        full_name = name if name.endswith("역") else name + "역"
        # '강남역 2번 출구', '서울역에서', 여러 역이 있는 이동 경로를 지원한다.
        pattern = r"(?<![가-힣A-Za-z0-9])" + re.escape(full_name) + r"(?=$|[\s,./·~→()0-9]|에서|으로|까지|부터|근처|앞|뒤|에|을|를|과|와)"
        if place in {name, full_name} or re.search(pattern, place):
            candidates.append(station)
    return {"query": place, "status": "matched" if candidates else "not_found",
            "stations": candidates, "source": SOURCE_URL}
