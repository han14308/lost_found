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

$("lost-date").value = today();
$("search-form").onsubmit = async (event) => {
  event.preventDefault();
  const button = $("search-button");
  const status = $("search-status");
  $("search-results").hidden = false;
  $("matches").replaceChildren();
  $("more-matches").hidden = true;
  button.disabled = true;
  status.textContent = "검색 중입니다.";
  try {
    const body = new FormData(event.currentTarget);
    const response = await fetch("/api/search", { method: "POST", body });
    const data = await response.json();
    if (!response.ok) {
      status.textContent = typeof data.detail === "string" ? data.detail : "검색 조건을 확인해 주세요.";
      return;
    }
    const moreMatches = $("more-matches");
    let visible = 5;
    const renderMatches = () => {
      $("matches").innerHTML = data.notices.slice(0, visible).map(noticeCard).join("");
      moreMatches.hidden = visible >= data.notices.length;
    };
    moreMatches.onclick = () => {
      visible += 5;
      renderMatches();
    };
    renderMatches();
    status.textContent = data.notices.length
      ? `검색 결과 ${data.notices.length}건. 검색 관련성 순으로 표시합니다.`
      : "조건에 맞는 습득물 공고가 없습니다.";
  } catch {
    status.textContent = "검색을 완료하지 못했습니다. 다시 시도해 주세요.";
  } finally {
    button.disabled = false;
  }
};
loadColors();
