async function loadColors() {
  const select = $("color");
  const placeholder = select.options[0];
  try {
    const response = await fetch("/api/search/colors");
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
const notes = $("special-notes");
notes.oninput = () => notes.setCustomValidity("");
$("search-form").onsubmit = async (event) => {
  event.preventDefault();
  const specialNotes = notes.value.trim();
  if (!specialNotes) {
    notes.setCustomValidity("특이사항을 입력해 주세요.");
    notes.reportValidity();
    return;
  }
  const button = $("search-button");
  const status = $("search-status");
  $("search-results").hidden = false;
  $("matches").replaceChildren();
  $("more-matches").hidden = true;
  button.disabled = true;
  status.textContent = "검색 중입니다.";
  try {
    const body = new FormData(event.currentTarget);
    body.set("special_notes", specialNotes);
    const response = await fetch("/api/search", { method: "POST", body });
    if (!response.ok) {
      const error = await response.json().catch(() => null);
      status.textContent = typeof error?.detail === "string" ? error.detail
        : response.status >= 500 ? "서버 오류로 검색을 완료하지 못했습니다. 다시 시도해 주세요."
        : "검색 입력을 검증할 수 없습니다. 필수 항목과 입력 형식을 확인해 주세요.";
      return;
    }
    const data = await response.json();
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
loadNotices();
