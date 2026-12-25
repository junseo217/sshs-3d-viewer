const REPO = "https://github.com/88swjung/sshs_3D_model";
const app = document.getElementById("app");
let data, leave = null, filter = "전체";

/** h("a.primary", {href, onclick}, 자식…) — 글자는 항상 글자로만 들어간다. */
export function h(tag, props = {}, ...children) {
  const [name, ...classes] = tag.split(".");
  const el = document.createElement(name);
  if (classes.length) el.className = classes.join(" ");
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...children.flat().filter(c => c != null && c !== false));
  return el;
}

const encode = path => path.split("/").map(encodeURIComponent).join("/");
export const uploadUrl = (branch, folder) => `${REPO}/upload/${encode(branch)}/${encode(folder)}`;
export const modelUrl = id => `#/m/${encode(id)}`;
export const picture = (v, name) => `assets/${v.key}/${name}.webp?v=${v.rev}`;
export const status = item => item.status && h(`span.status.${item.status}`, {}, item.status);
export const when = iso => new Date(iso).toLocaleString("ko-KR", { month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });

function badges(item) {
  const v = item.variants[0], out = [];
  if (item.missing) out.push(h("span.badge.bad", {}, "파일을 찾을 수 없음"));
  if (v?.error) out.push(h("span.badge.bad", {}, "변환 실패"));
  if (v?.pending) out.push(h("span.badge", {}, "변환 대기"));
  if (v && !v.merged) out.push(h("span.badge", {}, `아직 합치지 않음 · ${v.branch}`));
  if (item.variants.length > 1) out.push(h("span.badge", {}, `다른 버전 ${item.variants.length - 1}개`));
  return out;
}

function card(item) {
  const v = item.variants[0];
  const photo = v?.images.length ? h("img", { src: picture(v, v.images[0]), alt: "", loading: "lazy" }) : item.status === "예정" ? "아직 만들기 전" : "사진 없음";
  return h("article.card", {}, h("div.photo", {}, photo),
    h("div.text", {}, v ? h("a", { href: modelUrl(item.id) }, item.name) : h("strong", {}, item.name), status(item), badges(item)));
}

const cards = items => h("div.cards", {}, items.map(card));

function building(b) {
  const floors = b.floors.map(f => h(f.items.length ? "div.floor" : "div.floor.empty", {}, h("h3", {}, f.name), f.items.length ? cards(f.items) : h("p", {}, "아직 없음")));
  return group(b.name, floors.length ? floors : h("div.floor.empty", {}, h("h3"), h("p", {}, "아직 없음")));
}

function group(name, ...body) {
  return h("section", { "data-group": name, hidden: filter !== "전체" && filter !== name }, h("h2", {}, name), ...body);
}

function event(e) {
  const shot = (src, alt) => src && h("figure", {}, h("img", { src, alt, loading: "lazy" }), h("figcaption", {}, alt));
  const place = e.item_id?.split("/").slice(0, -1).filter(p => !["파일", "객체"].includes(p)).slice(0, 2).join(" ");
  return h("article.event", {},
    h("p.small.soft", {}, `${e.date.slice(5).replace("-", "/")} · ${e.action}${e.branch === "main" ? "" : ` · ${e.branch}`}`),
    e.item_id ? h("a", { href: modelUrl(e.item_id) }, place && !e.item_id.startsWith("파일/") ? `${place} ${e.name}` : e.name) : h("strong", {}, e.name),
    h("p.small", {}, e.subject),
    (e.image || e.prev_image) && h("div.shots", {}, shot(e.prev_image, "이전"), shot(e.image, e.prev_image ? "이후" : "모습")));
}

function uploadDialog() {
  const names = [...new Set([...data.buildings.map(b => b.name), ...data.folders.map(f => f.building)])];
  const where = h("select", { onchange: () => kinds() }, names.map(n => h("option", {}, n)));
  const what = h("select", { onchange: () => link() });
  const kindRow = h("label", {}, "종류", what);
  const go = h("a.button.primary", { target: "_blank", rel: "noopener" }, "GitHub에서 올리기");
  const none = h("p", {}, "이 건물의 폴더가 아직 없습니다. git push로 먼저 만들어 주세요.");
  const folders = () => data.folders.filter(f => f.building === where.value);
  const link = () => {
    const folder = folders().find(f => f.kind === what.value);
    go.hidden = kindRow.hidden = !folder;
    none.hidden = !!folder;
    if (folder) go.href = uploadUrl("main", folder.path);
  };
  const kinds = () => { what.replaceChildren(...folders().map(f => h("option", {}, f.kind))); link(); };
  kinds();
  return h("dialog", { "aria-label": "새 모델 올리기" }, h("form", { method: "dialog" },
    h("h2", {}, "새 모델 올리기"),
    h("p.small.soft", {}, "팀원 전용입니다. 저장소 권한이 있는 GitHub 계정으로 로그인해야 올릴 수 있습니다. 변환이 끝나면 이 페이지에 나옵니다."),
    h("label", {}, "건물", where), kindRow, none,
    h("p.small", {}, "브라우저로는 파일당 25MB까지 올릴 수 있습니다. 더 크면 git push나 GitHub Desktop을 써 주세요."),
    h("div.row", {}, go, h("button", {}, "닫기"))));
}

function list() {
  const groups = [...data.buildings.map(building),
    data.objects.length && group("객체", cards(data.objects)),
    data.unsorted.length && group("미분류", h("p.small.soft", {}, "올라왔지만 진행상황.yml에 적히지 않은 모델입니다."), cards(data.unsorted))].filter(Boolean);
  const buttons = ["전체", ...groups.map(g => g.dataset.group)].map(name => h("button", {
    "aria-pressed": String(name === filter),
    onclick: () => {
      filter = name;
      buttons.forEach(b => b.setAttribute("aria-pressed", String(b.textContent === name)));
      groups.forEach(g => { g.hidden = name !== "전체" && g.dataset.group !== name; });
    },
  }, name));
  const dialog = uploadDialog();
  document.title = "서울과학고 3D 모델";
  app.replaceChildren(
    data.registry_error ? h("p.alert", { role: "alert" }, `${data.registry_error} 고칠 때까지 마지막으로 올바랐던 표를 보여 줍니다.`) : "",
    h("header.top", {},
      h("div", {}, h("h1", {}, "서울과학고 3D 모델"),
        h("p.total", { "data-total": true }, `완료 ${data.done} / 전체 ${data.total}`),
        h("div.meter", { "aria-hidden": "true" }, h("i", { style: `width:${data.total ? data.done / data.total * 100 : 0}%` }))),
      h("div", {}, h("p.small.soft", {}, `${when(data.updated)} 갱신`), h("button.primary", { onclick: () => dialog.showModal() }, "새 모델 올리기"))),
    h("nav", { "aria-label": "건물 고르기" }, buttons),
    h("div.board", {}, h("div", {}, groups),
      h("aside", {}, h("h2", {}, "최근 변경"), data.events.length ? data.events.map(event) : h("p.soft", {}, "아직 없음"))),
    dialog);
}

async function route() {
  leave?.();
  leave = null;
  const at = location.hash;
  if (!at.startsWith("#/m/")) return list();
  let id = "";
  try { id = decodeURIComponent(at.slice(4)); } catch { /* 잘못된 주소는 아래에서 '찾을 수 없음' */ }
  const all = [...data.buildings.flatMap(b => b.floors.flatMap(f => f.items)), ...data.objects, ...data.unsorted];
  const { renderModel } = await import("./model.js");
  if (location.hash !== at) return;
  leave = renderModel(app, all.find(i => i.id === id), data);
  scrollTo(0, 0);
}

try {
  const answer = await fetch("data.json", { cache: "no-cache" });
  if (!answer.ok) throw new Error(answer.status);
  data = await answer.json();
  addEventListener("hashchange", route);
  route();
} catch (error) {
  console.warn(error);
  app.replaceChildren(h("p.alert", { role: "alert" }, "자료를 불러오지 못했습니다. 잠시 뒤 새로고침해 주세요."));
}
