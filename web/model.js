import { h, modelUrl, picture, status, uploadUrl } from "./app.js";

const NAMES = { top: "부감 사진", iso: "사진", cam: "실내 사진" };
const number = n => n.toLocaleString("ko-KR");

/** 모델 화면을 그리고, 떠날 때 부를 정리 함수를 돌려준다. */
export function renderModel(root, item, data) {
  const back = h("a.back", { href: "#/" }, "목록으로");
  if (!item) {
    document.title = "모델을 찾을 수 없습니다";
    root.replaceChildren(back, h("h1", {}, "모델을 찾을 수 없습니다"), h("p", {}, "이름이나 층이 바뀌었을 수 있습니다. 목록에서 다시 찾아 주세요."));
    return null;
  }
  document.title = `${item.name} · 서울과학고 3D 모델`;
  const body = h("div");
  let stop = null;
  const show = variant => { stop?.(); stop = null; const view = variantView(item, variant); body.replaceChildren(...view.nodes); stop = view.stop; };
  const labels = item.variants.map(v => v.merged ? v.branch : `${v.branch} (아직 합치지 않음)`);
  const place = item.id.startsWith("파일/") ? "미분류" : item.id.split("/").slice(0, -1).join(" ");
  root.replaceChildren(back,
    h("p.soft", {}, place), h("h1", {}, item.name),
    h("div.row", { style: "margin-top:8px;gap:20px" }, status(item),
      item.variants.length > 1
        ? h("label.row", {}, "버전", h("select", { onchange: e => show(item.variants[e.target.selectedIndex]) }, labels.map(l => h("option", {}, l))))
        : labels[0] && !item.variants[0].merged && h("span.badge", {}, labels[0])),
    body);
  if (item.variants.length) show(item.variants[0]);
  else body.append(h("p", { style: "margin-top:24px" }, item.missing ? "진행상황.yml에 적힌 파일을 찾을 수 없습니다. 파일을 옮겼다면 표의 경로도 고쳐 주세요." : "아직 올라온 모델이 없습니다."));
  return () => stop?.();
}

function variantView(item, v) {
  const viewer = stage(v);
  return {
    stop: viewer.stop,
    nodes: [h("div.model", {}, h("div", {}, viewer.nodes), h("div.side", {}, facts(v), upload(v))), history(v)],
  };
}

/** 사진에서 자른 높이와 같은 위치에서 시작한다. */
function startCut(camera) {
  if (camera?.cut_z == null) return 100;
  const [lo, hi] = camera.bounds.map(p => p[2]);
  return Math.round((camera.cut_z - lo) / (hi - lo) * 100);
}

function stage(v) {
  const box = h("div.stage", { "data-key": v.key });
  const image = h("img", { alt: "모델 사진" });
  const note = h("p.note", { role: "status", hidden: true });
  const cut = h("input", { type: "range", min: 5, max: 100, value: startCut(v.camera) });
  const cutRow = h("label", { hidden: !v.glb }, "천장 자르기", cut);
  const views = [...(v.glb ? ["3d"] : []), ...v.images];
  const buttons = views.map(name => h("button", { "aria-pressed": "false", onclick: () => pick(name) }, name === "3d" ? "3D" : NAMES[name]));
  let canvas = null, viewer = null, gone = false, failed = false;
  const say = text => { note.textContent = text; note.hidden = !text; };

  function pick(name) {
    views.forEach((n, i) => buttons[i].setAttribute("aria-pressed", String(n === name)));
    const three = name === "3d";
    if (v.images.length) image.src = picture(v, three ? v.images[0] : name);
    if (canvas) canvas.hidden = !three || failed || !viewer;
    image.hidden = three && !!viewer;
    note.hidden = !three || !note.textContent;
    cutRow.hidden = !three || failed;
  }

  async function load() {
    canvas = h("canvas", { hidden: true, "aria-label": "3D 모델. 끌어서 돌리고, 휠이나 두 손가락으로 확대합니다." });
    box.append(canvas);
    say("3D를 불러오는 중");
    box.dataset.state = "loading";
    try {
      const { openViewer } = await import("./viewer3d.js");
      const opened = await openViewer(canvas, `assets/${v.key}/model.glb?v=${v.rev}`, v.camera, cut.value / 100);
      if (gone) return opened.dispose();
      viewer = opened;
      cut.addEventListener("input", () => viewer.setCut(cut.value / 100));
      say("");
      box.dataset.state = "ready";
    } catch (error) {
      if (gone) return;
      console.warn(error);
      failed = true;
      box.dataset.state = "failed";
      say(v.images.length ? "3D를 열지 못해 사진을 보여 줍니다." : "3D를 열지 못했습니다.");
    }
    pick(views[buttons.findIndex(b => b.getAttribute("aria-pressed") === "true")]);
  }

  box.append(v.images.length ? image : h("p.nothing", {}, v.pending ? "아직 변환하지 않았습니다. 다음 갱신 때 나옵니다." : "보여 줄 사진이 없습니다."), note);
  if (views.length) pick(views[0]);
  if (v.glb) load();
  return {
    nodes: [box,
      h("div.controls", {}, views.length > 1 && h("div.row", {}, buttons), cutRow),
      v.glb && h("p.small.soft", {}, "일부 재질은 3D에서 단색으로 보일 수 있습니다. 실제 모습은 사진을 봐 주세요. 웹용으로 압축해 치수 확인에는 맞지 않습니다."),
      v.glb_note && h("p.small", {}, v.glb_note)],
    stop() { gone = true; viewer?.dispose(); canvas?.remove(); },
  };
}

function facts(v) {
  const rows = [["파일", v.path], ["브랜치", v.branch], v.size_mb != null && ["blend 크기", `${v.size_mb}MB`],
    v.stats && ["크기", `${v.stats.size_m.join(" × ")}m`], v.stats && ["물체", `${number(v.stats.objects)}개`], v.stats && ["면(삼각형)", `${number(v.stats.triangles)}개`]].filter(Boolean);
  return h("section", {}, h("h2", {}, "정보"),
    v.error && h("p.alert", {}, `변환 실패: ${v.error}`, v.from_previous ? " 이전 버전의 모습을 보여 줍니다." : ""),
    h("dl", {}, rows.flatMap(([k, x]) => [h("dt", {}, k), h("dd", {}, x)])),
    v.missing_textures.length ? h("p.small", { style: "margin-top:10px" }, h("strong", {}, `텍스처 누락 ${v.missing_textures.length}개: `), v.missing_textures.join(", ")) : "");
}

function upload(v) {
  if (!v.uploadable) return "";
  const cut = v.path.lastIndexOf("/"), name = v.path.slice(cut + 1);
  const copy = h("button", { onclick: async () => {
    try { await navigator.clipboard.writeText(name); copy.textContent = "복사했습니다"; } catch { copy.textContent = "복사하지 못했습니다"; }
    setTimeout(() => { copy.textContent = "파일 이름 복사"; }, 2000);
  } }, "파일 이름 복사");
  return h("section", {}, h("h2", {}, "고친 파일 올리기"),
    h("p.small", {}, "팀원 전용입니다. ", h("strong", {}, name), "과 같은 이름으로 올려야 새 버전이 됩니다."),
    h("p.small", { hidden: !(v.size_mb > 20) }, "25MB가 넘으면 git push나 GitHub Desktop으로 올려 주세요."),
    h("div.row", { style: "margin-top:10px" }, h("a.button.primary", { href: uploadUrl(v.branch, v.path.slice(0, Math.max(cut, 0))), target: "_blank", rel: "noopener" }, "새 버전 올리기"), copy));
}

function history(v) {
  if (!v.history.length) return "";
  const box = h("div");
  const compare = e => {
    const frame = h("div.compare", { style: "--at:50%" }, h("img", { src: e.prev_image, alt: "이전" }), h("img", { src: e.image, alt: "이후" }));
    const range = h("input", { type: "range", min: 0, max: 100, value: 50, "aria-label": "이전과 이후 비교", style: "width:100%", oninput: () => frame.setAttribute("style", `--at:${range.value}%`) });
    box.replaceChildren(frame, range, h("p.ends", {}, h("span", {}, "이전"), h("span", {}, `이후 (${e.date})`)));
  };
  const pairs = v.history.filter(e => e.image && e.prev_image);
  if (pairs.length) compare(pairs[0]);
  return h("section.past", {}, h("h2", {}, "변경 기록"), box,
    h("ol.log", {}, v.history.map(e => h("li", {}, h("time", {}, e.date), h("span", {}, e.subject), pairs.length > 1 && pairs.includes(e) && h("button", { onclick: () => compare(e) }, "비교")))));
}
