"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const PAGE_SIZE = 24;
  const state = { q: "", category: "", sort: "newest", annotationStatus: "", page: 0, total: 0 };
  let listController, detailController, listVersion = 0, detailVersion = 0;
  let searchTimer, lastFocused, statsData;
  let visibleItems = [], detailSequence = [], editor = null, pendingNavigation = null;
  let optionsPromise = null, reviewStatsVersion = 0;
  const STATUS_LABELS = { pending: "미작성", draft: "초안", reviewed: "검수 완료" };
  const UNKNOWN_FEATURE = "확인 불가";
  const SCHEMA_FIELDS = {
    "4.0": ["category", "sub_category", "item_name", "brand", "material_shape", "color", "distinctive_features", "has_personal_info"],
    "5.0": ["category", "sub_category", "item_name", "brand", "material", "shape", "color", "distinctive_features", "has_personal_info"],
  };
  const FREE_FIELD_CONTROLS = {
    item_name: { label: "물품명", placeholder: "사진에서 확인한 물품명 또는 확인 불가" },
    brand: { label: "브랜드", placeholder: "브랜드명 또는 없음 / 확인 불가" },
    material_shape: { label: "재질 / 형태", placeholder: "사진에서 확인되는 재질과 형태" },
    material: { label: "재질", placeholder: "천·종이·금속 등, 불분명하면 확인 불가" },
    shape: { label: "형태", placeholder: "사각형·접이식·손잡이 등 보이는 구조", multiline: true },
    distinctive_features: { label: "특이사항", placeholder: "모델명, 스티커, 각인, 부착물, 흠집 등", multiline: true },
  };
  const freeFieldNames = (options) => options.fields.filter((name) => Object.hasOwn(FREE_FIELD_CONTROLS, name));
  const formatNumber = (value) => Number(value || 0).toLocaleString("ko-KR");
  const text = (value, fallback = "정보 없음") => value == null || String(value).trim() === "" ? fallback : String(value).trim();
  const isArchive = (item) => item.source === "user_archive";
  const sourceLabel = (item) => isArchive(item) ? "사용자 제공 사진" : item.source === "police" ? "경찰청 공공데이터" : "출처 정보 없음";
  const displayName = (item) => text(item.annotation?.item_name || item.item_name, "이름 없는 물품");
  const categoryLabel = (item) => [text(item.annotation?.category || item.category, "미분류"), ...(isArchive(item) ? [sourceLabel(item)] : [])].join(" · ");
  const annotationStatus = (value) => Object.hasOwn(STATUS_LABELS, value) ? value : "pending";
  const element = (tag, className, content) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content !== undefined) node.textContent = content;
    return node;
  };

  function localURL(value) {
    if (!value) return null;
    try {
      const url = new URL(value, location.origin);
      return url.origin === location.origin && /^\/api\/found-items\/\d+\/(image|thumbnail)$/.test(url.pathname) ? url.href : null;
    } catch { return null; }
  }

  function displayedDate(value) {
    const match = String(value || "").match(/^(\d{4})-?(\d{2})-?(\d{2})/);
    return match ? `${match[1]}.${match[2]}.${match[3]}` : text(value);
  }

  async function getJSON(url, signal) {
    const response = await fetch(url, { signal, headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(response.status === 404 ? "not-found" : "request-failed");
    return response.json();
  }

  function addPhoto(container, item, large = false) {
    const url = localURL(large ? item.photo_url : item.thumbnail_url || item.photo_url);
    const fallback = () => {
      const badge = container.querySelector(".annotation-badge");
      container.replaceChildren(element("span", "photo-unavailable", "사진을 불러올 수 없습니다"));
      if (badge) container.append(badge);
    };
    if (!url) { fallback(); return; }
    const img = element("img");
    img.alt = displayName(item) + " 사진";
    img.loading = large ? "eager" : "lazy";
    img.decoding = "async";
    img.addEventListener("error", fallback, { once: true });
    img.src = url;
    container.append(img);
  }

  function createCard(item) {
    const card = element("button", "item-card");
    card.type = "button";
    card.setAttribute("aria-label", `${displayName(item)} 상세 정보 보기`);
    const photo = element("div", "card-photo");
    addPhoto(photo, item);
    const status = annotationStatus(item.annotation_status);
    photo.append(element("span", `annotation-badge status-${status}`, STATUS_LABELS[status]));
    const body = element("div", "card-body");
    body.append(element("p", "card-category", categoryLabel(item)));
    body.append(element("h3", "card-title", displayName(item)));
    const meta = element("dl", "card-meta");
    meta.append(element("dt", "", "습득일"), element("dd", "", displayedDate(item.found_date)));
    meta.append(element("dt", "", "보관장소"), element("dd", "", text(item.storage_place || item.organization)));
    const bottom = element("div", "card-bottom");
    bottom.append(element("span", "card-index", text(item.atc_id, "")), element("span", "card-detail-label", "상세 보기"));
    body.append(meta, bottom);
    card.append(photo, body);
    card.addEventListener("click", () => openDetail(item.id, { sequence: visibleItems.map((entry) => entry.id) }));
    return card;
  }

  function showSkeleton() {
    const fragment = document.createDocumentFragment();
    for (let i = 0; i < 8; i++) {
      const card = element("div", "skeleton-card");
      card.setAttribute("aria-hidden", "true");
      const body = element("div", "skeleton-body");
      for (let j = 0; j < 3; j++) body.append(element("div", "skeleton-line"));
      card.append(element("div", "skeleton-photo"), body);
      fragment.append(card);
    }
    $("results-grid").replaceChildren(fragment);
  }

  function showState(title, description, actionLabel, action) {
    $("results-grid").replaceChildren();
    $("results-state").hidden = false;
    $("state-title").textContent = title;
    $("state-description").textContent = description;
    $("state-action").hidden = !action;
    $("state-action").textContent = actionLabel || "";
    $("state-action").onclick = action || null;
  }

  function updateFilterUI() {
    const filtered = state.q || state.category || state.annotationStatus;
    $("reset-filters").hidden = !filtered;
    $("browse-title").firstChild.textContent = state.category ? `${state.category} ` : state.q ? "검색 결과 " : "전체 물품 ";
    for (const button of $("category-list").children) {
      const active = button.dataset.category === state.category;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    }
    for (const button of $("review-filters").children) {
      const active = button.dataset.status === state.annotationStatus;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    }
  }

  async function loadItems({ scroll = false } = {}) {
    listController?.abort();
    listController = new AbortController();
    const version = ++listVersion;
    updateFilterUI();
    $("results-grid").setAttribute("aria-busy", "true");
    $("results-state").hidden = true;
    $("pagination").hidden = true;
    $("result-count").textContent = "—";
    $("live-status").textContent = "물품 목록을 불러오고 있습니다.";
    showSkeleton();
    const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(state.page * PAGE_SIZE), sort: state.sort });
    if (state.q) params.set("q", state.q);
    if (state.category) params.set("category", state.category);
    if (state.annotationStatus) params.set("annotation_status", state.annotationStatus);
    try {
      const result = await getJSON(`/api/found-items?${params}`, listController.signal);
      if (version !== listVersion) return;
      if (result.total > 0 && state.page * PAGE_SIZE >= result.total) {
        state.page = Math.max(0, Math.ceil(result.total / PAGE_SIZE) - 1);
        loadItems();
        return;
      }
      state.total = result.total;
      visibleItems = result.items;
      $("result-count").textContent = formatNumber(result.total);
      const start = state.page * PAGE_SIZE + 1;
      const end = Math.min((state.page + 1) * PAGE_SIZE, result.total);
      $("result-context").textContent = result.total ? `${formatNumber(result.total)}건 중 ${formatNumber(start)}–${formatNumber(end)}번째 물품` : "조건에 맞는 물품이 없습니다.";
      if (!result.items.length) {
        const filtered = Boolean(state.q || state.category || state.annotationStatus);
        showState(filtered ? "찾는 물품이 보이지 않아요" : "아직 등록된 물품이 없습니다", filtered ? "다른 검색어나 물품 분류로 다시 찾아보세요." : "수집된 습득물이 생기면 이곳에서 확인할 수 있습니다.", filtered ? "전체 물품 보기" : null, filtered ? resetFilters : null);
      } else {
        $("results-grid").replaceChildren(...result.items.map(createCard));
      }
      const pages = Math.ceil(result.total / PAGE_SIZE);
      $("pagination").hidden = pages <= 1;
      $("page-position").textContent = `${state.page + 1} / ${pages}`;
      $("previous-page").disabled = state.page === 0;
      $("next-page").disabled = state.page + 1 >= pages;
      $("live-status").textContent = `물품 ${formatNumber(result.total)}건을 찾았습니다. ${result.items.length ? `${state.page + 1}페이지를 표시합니다.` : ""}`;
      if (scroll) $("browse-title").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      if (error.name === "AbortError" || version !== listVersion) return;
      $("result-context").textContent = "목록을 다시 불러와 주세요.";
      showState("물품을 불러오지 못했습니다", "연결 상태를 확인한 후 다시 시도해 주세요.", "다시 시도", () => loadItems());
      $("live-status").textContent = "물품을 불러오지 못했습니다.";
    } finally {
      if (version === listVersion) $("results-grid").setAttribute("aria-busy", "false");
    }
  }

  function resetFilters() {
    clearTimeout(searchTimer);
    state.q = "";
    state.category = "";
    state.annotationStatus = "";
    state.page = 0;
    $("search-input").value = "";
    loadItems();
  }

  function renderStats(stats) {
    $("archive-total").textContent = formatNumber(stats.total);
    $("archive-updated").textContent = stats.latest_fetched_at ? `최근 추가 ${displayedDate(stats.latest_fetched_at)}` : "등록된 자료를 기다리고 있습니다";
    const categories = [{ name: "", count: stats.total }, ...stats.categories];
    $("category-list").replaceChildren(...categories.map((category) => {
      const button = element("button", "category-chip");
      button.type = "button";
      button.dataset.category = category.name;
      button.append(element("span", "", category.name || "전체"), element("span", "chip-count", formatNumber(category.count)));
      button.addEventListener("click", () => {
        clearTimeout(searchTimer);
        state.q = $("search-input").value.trim();
        state.category = category.name;
        state.page = 0;
        loadItems();
      });
      return button;
    }));
    updateFilterUI();
  }

  async function loadStats() {
    try {
      statsData = await getJSON("/api/found-items/stats");
      renderStats(statsData);
    } catch {
      $("archive-updated").textContent = "등록 정보를 확인할 수 없습니다";
    }
  }

  async function loadReviewStats() {
    const version = ++reviewStatsVersion;
    try {
      const result = await getJSON("/api/annotation-stats");
      if (version !== reviewStatsVersion) return;
      for (const button of $("review-filters").children) {
        const key = button.dataset.status || "total";
        button.querySelector("span").textContent = formatNumber(result[key]);
      }
      $("review-stats-note").textContent = "사진을 열어 분류와 특징을 검수하세요.";
    } catch {
      if (version === reviewStatsVersion) $("review-stats-note").textContent = "검수 현황을 불러오지 못했습니다.";
    }
  }

  function getAnnotationOptions() {
    if (!optionsPromise) {
      optionsPromise = getJSON("/api/annotation-options").then((options) => {
        const expected = SCHEMA_FIELDS[options.schema_version];
        if (!expected || !Array.isArray(options.fields) || options.fields.length !== expected.length || new Set(options.fields).size !== expected.length || !expected.every((name) => options.fields.includes(name))) throw new Error("options-not-ready");
        return options;
      }).catch((error) => { optionsPromise = null; throw error; });
    }
    return optionsPromise;
  }

  function addField(list, label, value, options = {}) {
    const dd = element("dd");
    if (options.phone && value && /\d/.test(value)) {
      const link = element("a", "", text(value));
      link.href = `tel:${String(value).replace(/[^\d+*#]/g, "")}`;
      dd.append(link);
    } else dd.textContent = text(value);
    list.append(element("dt", "", label), dd);
  }

  function sourceDetails(item) {
    const archive = isArchive(item);
    const info = element("details", "source-details");
    info.append(element("summary", "", "원본 자료 정보"));
    const fields = element("dl", "detail-fields");
    addField(fields, "출처", sourceLabel(item));
    addField(fields, "원본 물품명", item.item_name);
    addField(fields, "원본 분류", [item.category, item.sub_category].filter(Boolean).join(" · "));
    const originalName = item.raw_json?.original_name || item.raw_json?.archive?.original_name;
    if (archive && typeof originalName === "string" && originalName.trim()) addField(fields, "원본 파일", originalName);
    addField(fields, "습득일", displayedDate(item.found_date));
    addField(fields, "습득장소", item.found_place);
    addField(fields, "보관장소", item.storage_place);
    addField(fields, "보관기관", item.organization);
    addField(fields, "연락처", item.contact, { phone: true });
    if (item.color) addField(fields, "색상", item.color);
    addField(fields, archive ? "자료번호" : "관리번호", item.atc_id);
    if (!archive) addField(fields, "습득순번", item.fd_sn);
    info.append(fields);
    if (item.description) {
      info.append(element("hr", "detail-separator"), element("h3", "detail-section-title", "물품 설명"));
      info.append(element("p", "detail-note", String(item.description).replace(/<br\s*\/?\s*>/gi, "\n")));
    }
    const added = item.fetched_at ? ` · ${displayedDate(item.fetched_at)} 추가` : "";
    const note = archive ? "파일명을 기준으로 표시한 사진입니다. 습득일과 보관기관 등의 상세 정보는 제공되지 않았습니다." : "수령 가능 여부와 절차는 보관기관에 확인해 주세요.";
    info.append(element("p", "detail-source", `${sourceLabel(item)}${added}\n${note}`));
    return info;
  }

  function renderDetail(item, envelope, options, annotationError = false) {
    const legacy = Boolean(envelope?.annotation && options && envelope.schema_version !== options.schema_version);
    const displayItem = { ...item, annotation: annotationError ? item.annotation : envelope.annotation };
    const layout = element("div", "dialog-layout review-layout");
    const photoColumn = element("div", "review-photo-column");
    const photo = element("div", "detail-photo-wrap");
    addPhoto(photo, displayItem, true);
    const caption = element("div", "review-photo-caption");
    caption.append(element("span", "", sourceLabel(item)));
    const originalURL = localURL(item.photo_url);
    if (originalURL) {
      const link = element("a", "detail-image-link", "사진 크게 보기");
      link.href = originalURL;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.setAttribute("aria-label", "원본 사진 크게 보기 (새 창)");
      caption.append(link);
    }
    photoColumn.append(photo, caption, sourceDetails(item));
    const panel = element("section", "annotation-editor");
    const title = element("h2", "review-item-title", displayName(displayItem));
    title.id = "dialog-title";
    panel.append(title);
    if (annotationError || legacy) {
      panel.append(element("p", "editor-intro", legacy ? "검수 자료를 준비하고 있습니다. 잠시 후 다시 불러와 주세요. 원본 사진과 자료는 확인할 수 있습니다." : "검수 내용을 불러오지 못했습니다. 원본 사진과 자료는 확인할 수 있습니다."));
      const retry = element("button", "primary-button", "검수 내용 다시 불러오기");
      retry.type = "button";
      retry.addEventListener("click", () => openDetail(item.id));
      panel.append(retry);
    } else createEditor(item, envelope, options, panel);
    layout.append(photoColumn, panel);
    $("dialog-content").replaceChildren(layout);
  }

  function selectControl(name, label, values, parent) {
    const group = element("div", "annotation-field");
    const id = `annotation-${name}`;
    const caption = element("label", "", label);
    caption.htmlFor = id;
    const wrapper = element("div", "annotation-select");
    const select = element("select");
    select.id = id;
    select.name = name;
    fillSelect(select, values);
    wrapper.append(select);
    group.append(caption, wrapper);
    parent.append(group);
    return select;
  }

  function fillSelect(select, values, value = null) {
    const choices = [element("option", "", "판단 불가")];
    choices[0].value = "";
    for (const entry of values) {
      const option = element("option", "", entry);
      option.value = entry;
      choices.push(option);
    }
    if (value && !values.includes(value)) {
      const unknown = element("option", "", `${value} (목록 확인 필요)`);
      unknown.value = value;
      choices.push(unknown);
    }
    select.replaceChildren(...choices);
    select.value = value || "";
  }

  function textControl(name, label, placeholder, parent, multiline = false) {
    const group = element("div", `annotation-field${multiline ? " field-wide" : ""}`);
    const caption = element("label", "", label);
    caption.htmlFor = `annotation-${name}`;
    const input = element(multiline ? "textarea" : "input");
    input.id = caption.htmlFor;
    input.name = name;
    input.placeholder = placeholder;
    input.autocomplete = "off";
    input.maxLength = name === "item_name" ? 200 : 4000;
    if (multiline) input.rows = 3;
    else input.type = "text";
    group.append(caption, input);
    parent.append(group);
    return input;
  }

  function populateEditor(target, annotation) {
    const value = annotation || {};
    for (const name of freeFieldNames(target.options)) target.fields[name].value = value[name] || "";
    fillSelect(target.fields.category, target.options.categories.map((entry) => entry.major_name), value.category);
    populateMinors(target, value.sub_category);
    fillSelect(target.fields.color, target.options.colors, value.color);
    fillSelect(target.fields.has_personal_info, target.options.personal_info_values, value.has_personal_info);
    target.fields.has_personal_info.options[0].textContent = "선택해 주세요";
  }

  function populateMinors(target, value = null) {
    const major = target.options.categories.find((entry) => entry.major_name === target.fields.category.value);
    fillSelect(target.fields.sub_category, major ? major.minors.map((entry) => entry.minor_name) : [], value);
    target.fields.sub_category.disabled = !major;
  }

  function readAnnotation(target) {
    return Object.fromEntries(target.options.fields.map((name) => {
      const value = target.fields[name].value.trim();
      return [name, Object.hasOwn(FREE_FIELD_CONTROLS, name) ? value || UNKNOWN_FEATURE : name === "has_personal_info" ? value : value || null];
    }));
  }

  function editorSnapshot(target) {
    return JSON.stringify(readAnnotation(target));
  }

  function hasUnsavedChanges() {
    return Boolean(editor && editor.baseline !== editorSnapshot(editor));
  }

  function updateEditorState(target) {
    if (target !== editor) return;
    const status = annotationStatus(target.envelope.status);
    target.badge.className = `annotation-badge status-${status}`;
    target.badge.textContent = STATUS_LABELS[status];
    const dirty = hasUnsavedChanges();
    target.dirtyNote.textContent = dirty ? "저장하지 않은 변경 내용" : target.envelope.updated_at ? `${displayedDate(target.envelope.updated_at)} 저장됨` : "작성된 검수 내용이 없습니다.";
    target.dirtyNote.classList.toggle("is-dirty", dirty);
    target.completionNote.hidden = Boolean(target.fields.category.value && target.fields.sub_category.value && target.fields.color.value && target.fields.has_personal_info.value);
    const index = detailSequence.indexOf(target.item.id);
    target.position.textContent = index >= 0 ? `현재 페이지 ${index + 1} / ${detailSequence.length}` : "";
    target.nextButton.disabled = target.saving || index < 0 || index + 1 >= detailSequence.length;
  }

  function showEditorMessage(target, message, kind = "") {
    target.message.textContent = message;
    target.message.className = `editor-message${kind ? ` is-${kind}` : ""}`;
    target.message.hidden = !message;
  }

  function createEditor(item, envelope, options, panel) {
    const target = { item, envelope, options, fields: {}, saving: false, baseline: "" };
    editor = target;
    const heading = element("div", "editor-heading");
    heading.append(element("h3", "", "사진 검수"));
    target.badge = element("span", "annotation-badge");
    heading.append(target.badge);
    panel.append(heading, element("p", "editor-intro", `사진을 보고 ${options.fields.length}개 항목을 확인하세요. 없는 특징은 ‘없음’, 판단하기 어려운 특징은 ‘확인 불가’로 적어 주세요.`));
    const privacyNote = element("p", "editor-privacy-note", "이름·전화번호·카드번호 등 실제 개인정보는 적지 마세요. 사진에 포함되어 있는지만 선택해 주세요.");
    privacyNote.id = "annotation-privacy-note";
    panel.append(privacyNote);
    const form = element("form", "annotation-form");
    form.setAttribute("aria-describedby", privacyNote.id);
    form.addEventListener("submit", (event) => event.preventDefault());
    const fields = element("fieldset", "annotation-fields");
    fields.append(element("legend", "sr-only", "사진 분류와 특징"));
    target.fieldset = fields;
    const grid = element("div", "annotation-grid");
    target.fields.item_name = textControl("item_name", FREE_FIELD_CONTROLS.item_name.label, FREE_FIELD_CONTROLS.item_name.placeholder, grid);
    target.fields.item_name.parentElement.classList.add("field-wide");
    target.fields.category = selectControl("category", "대분류", options.categories.map((entry) => entry.major_name), grid);
    target.fields.sub_category = selectControl("sub_category", "소분류", [], grid);
    target.fields.color = selectControl("color", "색상", options.colors, grid);
    target.fields.has_personal_info = selectControl("has_personal_info", "개인정보 포함 여부", options.personal_info_values, grid);
    for (const name of freeFieldNames(options).filter((name) => name !== "item_name")) {
      const definition = FREE_FIELD_CONTROLS[name];
      target.fields[name] = textControl(name, definition.label, definition.placeholder, grid, definition.multiline);
      if (name === "shape") target.fields[name].rows = 2;
    }
    fields.append(grid);
    form.append(fields);
    const footer = element("div", "editor-footer");
    target.dirtyNote = element("p", "editor-save-state");
    target.dirtyNote.setAttribute("aria-live", "polite");
    target.completionNote = element("p", "field-help completion-note", "대분류·소분류·색상과 개인정보 유무를 선택해 주세요. 분류나 색상이 미확정이면 초안으로 저장하세요.");
    target.message = element("p", "editor-message");
    target.message.setAttribute("role", "status");
    target.message.hidden = true;
    target.reloadButton = element("button", "text-button conflict-reload", "최신 내용 불러오기");
    target.reloadButton.type = "button";
    target.reloadButton.hidden = true;
    target.reloadButton.addEventListener("click", () => openDetail(item.id));
    const actions = element("div", "annotation-actions");
    target.draftButton = element("button", "secondary-button", "초안 저장");
    target.reviewButton = element("button", "primary-button", "검수 완료");
    for (const button of [target.draftButton, target.reviewButton]) button.type = "button";
    target.draftButton.addEventListener("click", () => saveAnnotation("draft"));
    target.reviewButton.addEventListener("click", () => saveAnnotation("reviewed"));
    actions.append(target.draftButton, target.reviewButton);
    const navigation = element("div", "editor-navigation");
    target.position = element("span", "");
    target.nextButton = element("button", "text-button", "다음 물품");
    target.nextButton.type = "button";
    target.nextButton.addEventListener("click", () => {
      const index = detailSequence.indexOf(item.id);
      if (index >= 0 && index + 1 < detailSequence.length) openDetail(detailSequence[index + 1]);
    });
    navigation.append(target.position, target.nextButton);
    footer.append(target.dirtyNote, target.completionNote, target.message, target.reloadButton, actions, navigation);
    form.append(footer);
    panel.append(form);
    populateEditor(target, envelope.annotation);
    target.baseline = editorSnapshot(target);
    target.fields.category.addEventListener("change", () => populateMinors(target));
    form.addEventListener("input", () => updateEditorState(target));
    form.addEventListener("change", () => updateEditorState(target));
    updateEditorState(target);
  }

  async function saveAnnotation(status) {
    const target = editor;
    if (!target || target.saving) return;
    const annotation = readAnnotation(target);
    target.saving = true;
    target.fieldset.disabled = true;
    target.draftButton.disabled = true;
    target.reviewButton.disabled = true;
    target.reloadButton.hidden = true;
    showEditorMessage(target, "저장하고 있습니다…");
    updateEditorState(target);
    try {
      const response = await fetch(`/api/found-items/${target.item.id}/annotation`, {
        method: "PUT", headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ annotation, status, expected_revision: target.envelope.revision }),
      });
      if (response.status === 409) {
        showEditorMessage(target, "다른 곳에서 이 자료를 수정했습니다. 작성한 내용은 그대로 유지됩니다. 최신 내용을 불러온 뒤 다시 검수해 주세요.", "error");
        target.reloadButton.hidden = false;
        return;
      }
      if (!response.ok) {
        let message = "저장하지 못했습니다. 입력한 내용은 유지됩니다. 다시 시도해 주세요.";
        if (response.status === 422) {
          const error = await response.json().catch(() => ({}));
          message = typeof error.detail === "string" ? error.detail : "저장할 수 없는 값이 있습니다. 분류와 입력 내용을 확인해 주세요.";
        }
        showEditorMessage(target, message, "error");
        return;
      }
      const saved = await response.json();
      if (target !== editor) return;
      target.envelope = saved;
      target.item.annotation = saved.annotation;
      populateEditor(target, saved.annotation);
      target.baseline = editorSnapshot(target);
      $("dialog-title").textContent = displayName(target.item);
      const photo = $("dialog-content").querySelector(".detail-photo-wrap img");
      if (photo) photo.alt = displayName(target.item) + " 사진";
      showEditorMessage(target, status === "reviewed" ? "검수를 완료했습니다." : "초안을 저장했습니다.", "success");
      loadStats();
      loadReviewStats();
      loadItems();
    } catch {
      if (target === editor) showEditorMessage(target, "저장 결과를 확인하지 못했습니다. 입력한 내용은 유지됩니다. 다시 시도해 주세요.", "error");
    } finally {
      target.saving = false;
      target.fieldset.disabled = false;
      target.draftButton.disabled = false;
      target.reviewButton.disabled = false;
      updateEditorState(target);
    }
  }

  function requestNavigation(action) {
    if (editor?.saving) {
      showEditorMessage(editor, "저장이 끝난 후 이동해 주세요.");
      return;
    }
    if (hasUnsavedChanges()) {
      pendingNavigation = action;
      if (!$("discard-dialog").open) $("discard-dialog").showModal();
    } else action();
  }

  function openDetail(itemId, { sequence } = {}) {
    requestNavigation(() => {
      if (sequence) detailSequence = sequence.slice();
      loadDetail(itemId);
    });
  }

  async function loadDetail(itemId) {
    detailController?.abort();
    detailController = new AbortController();
    const version = ++detailVersion;
    editor = null;
    const dialog = $("item-dialog");
    if (!dialog.open) {
      lastFocused = document.activeElement;
      dialog.showModal();
      document.body.style.overflow = "hidden";
    }
    const loading = element("div", "dialog-loading");
    const title = element("h2", "sr-only", "습득물 상세 정보");
    title.id = "dialog-title";
    loading.append(title, element("span", "", "물품 정보를 불러오는 중입니다…"));
    $("dialog-content").replaceChildren(loading);
    try {
      const signal = detailController.signal;
      const results = await Promise.allSettled([
        getJSON(`/api/found-items/${encodeURIComponent(itemId)}`, signal),
        getJSON(`/api/found-items/${encodeURIComponent(itemId)}/annotation`, signal),
        getAnnotationOptions(),
      ]);
      if (version !== detailVersion || !dialog.open) return;
      if (results[0].status === "rejected") throw results[0].reason;
      const annotationError = results[1].status === "rejected" || results[2].status === "rejected";
      renderDetail(results[0].value, results[1].value, results[2].value, annotationError);
      dialog.scrollTop = 0;
    } catch (error) {
      if (error.name === "AbortError" || version !== detailVersion || !dialog.open) return;
      const panel = element("div", "dialog-state");
      const heading = element("h2", "", error.message === "not-found" ? "물품을 찾을 수 없습니다" : "정보를 불러오지 못했습니다");
      heading.id = "dialog-title";
      panel.append(heading, element("p", "", "잠시 후 다시 시도해 주세요."));
      const retry = element("button", "primary-button", "다시 시도");
      retry.type = "button";
      retry.addEventListener("click", () => openDetail(itemId));
      panel.append(retry);
      $("dialog-content").replaceChildren(panel);
    }
  }

  function submitSearch() {
    clearTimeout(searchTimer);
    const next = $("search-input").value.trim();
    state.q = next;
    state.page = 0;
    loadItems();
  }

  $("search-form").addEventListener("submit", (event) => { event.preventDefault(); submitSearch(); });
  $("search-input").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(submitSearch, 350);
  });
  $("reset-filters").addEventListener("click", resetFilters);
  for (const button of $("review-filters").children) {
    button.addEventListener("click", () => {
      clearTimeout(searchTimer);
      state.q = $("search-input").value.trim();
      state.annotationStatus = button.dataset.status;
      state.page = 0;
      loadItems();
    });
  }
  $("sort-select").addEventListener("change", () => {
    clearTimeout(searchTimer);
    state.q = $("search-input").value.trim();
    state.sort = $("sort-select").value;
    state.page = 0;
    loadItems();
  });
  $("previous-page").addEventListener("click", () => { if (state.page > 0) { state.page--; loadItems({ scroll: true }); } });
  $("next-page").addEventListener("click", () => { if ((state.page + 1) * PAGE_SIZE < state.total) { state.page++; loadItems({ scroll: true }); } });
  $("close-dialog").addEventListener("click", () => requestNavigation(() => $("item-dialog").close()));
  $("item-dialog").addEventListener("cancel", (event) => {
    event.preventDefault();
    requestNavigation(() => $("item-dialog").close());
  });
  $("item-dialog").addEventListener("click", (event) => {
    if (event.target !== $("item-dialog")) return;
    const bounds = $("item-dialog").getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) requestNavigation(() => $("item-dialog").close());
  });
  $("item-dialog").addEventListener("close", () => {
    detailVersion++;
    detailController?.abort();
    editor = null;
    document.body.style.overflow = "";
    if (lastFocused?.isConnected) lastFocused.focus({ preventScroll: true });
    else $("search-input").focus({ preventScroll: true });
  });
  $("keep-editing").addEventListener("click", () => $("discard-dialog").close());
  $("discard-changes").addEventListener("click", () => {
    const action = pendingNavigation;
    pendingNavigation = null;
    $("discard-dialog").close();
    action?.();
  });
  $("discard-dialog").addEventListener("close", () => { pendingNavigation = null; });
  window.addEventListener("beforeunload", (event) => {
    if (editor?.saving || hasUnsavedChanges()) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  loadStats();
  loadReviewStats();
  loadItems();
})();
