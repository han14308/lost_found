const MODE_MESSAGES = {
  text: "분실일과 가까운 순으로 표시합니다.",
  photo_fallback: "사진에서 물품을 식별하지 못해 물품명과 입력 색상으로 검색했습니다. 분실일과 가까운 순으로 표시합니다.",
  photo_filter: "사진에서 확인한 조건으로 검색했습니다. 분실일과 가까운 순으로 표시합니다.",
  photo_vector: "공개 특징의 유사도가 높은 순으로 최대 5건을 표시합니다."
};

async function loadColors() {
  const select = $("color");
  const placeholder = select.options[0];
  try {
    const response = await fetch("/api/categories");
    if (!response.ok) throw new Error();
    const { colors } = await response.json();
    select.append(...colors.map((color) => new Option(color, color)));
    placeholder.textContent = "색상 선택";
  } catch {
    placeholder.textContent = "색상 목록을 불러오지 못했습니다. 새로고침해 주세요.";
  }
}

async function loadNotices() {
  try {
    const response = await fetch("/api/notices");
    if (!response.ok) throw new Error();
    const { notices } = await response.json();
    $("notices-status").textContent = notices.length ? `공고 ${notices.length}건` : "게시된 공고가 없습니다.";
    $("notices").innerHTML = notices.map(noticeCard).join("");
  } catch {
    $("notices-status").textContent = "공고를 불러오지 못했습니다. 페이지를 새로고침해 주세요.";
  }
}

$("lost-date").value = today();
$("search-form").onsubmit = async (event) => {
  event.preventDefault();
  const button = $("search-button");
  const status = $("search-status");
  $("search-results").hidden = false;
  $("matches").replaceChildren();
  button.disabled = true;
  status.textContent = "검색 중입니다.";
  try {
    const body = new FormData(event.currentTarget);
    if (!$("photo").files.length) body.delete("photo");
    const response = await fetch("/api/search", { method: "POST", body });
    const data = await response.json();
    if (!response.ok) {
      status.textContent = typeof data.detail === "string" ? data.detail : "검색 조건을 확인해 주세요.";
      return;
    }
    $("matches").innerHTML = data.notices.map(noticeCard).join("");
    status.textContent = data.notices.length
      ? `검색 결과 ${data.notices.length}건. ${MODE_MESSAGES[data.mode]}`
      : "조건에 맞는 습득물 공고가 없습니다.";
  } catch {
    status.textContent = "검색을 완료하지 못했습니다. 다시 시도해 주세요.";
  } finally {
    button.disabled = false;
  }
};
loadColors();
loadNotices();
