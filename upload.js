import { h, modelUrl } from "./app.js";
import { POLL, UPLOAD } from "./config.js";

const MAX = 100_000_000;
const KINDS = ["강의실", "복도", "객체", "기타"];
const FLOORS = ["전체", "5F", "4F", "3F", "2F", "1F"];
const GIVE_UP = 3 * 60 * 60 * 1000;
const BLENDS = [[0x42, 0x4c, 0x45, 0x4e, 0x44, 0x45, 0x52], [0x28, 0xb5, 0x2f, 0xfd], [0x1f, 0x8b]]; // 그대로, zstd, gzip

export const ready = !!UPLOAD;
let password = ""; // 이 탭을 닫을 때까지만 기억한다
let sending = 0;

const wait = ms => new Promise(done => setTimeout(done, ms));
const head = meta => ({ "Authorization": `Bearer ${encodeURIComponent(password)}`, ...(meta && { "X-Upload": encodeURIComponent(JSON.stringify(meta)) }) });

/** 올릴 수 없는 파일이면 이유, 괜찮으면 빈 글자. */
export async function problem(file) {
  if (!file) return "blend 파일을 골라 주세요.";
  if (!/\.blend$/i.test(file.name)) return ".blend 파일만 올릴 수 있습니다.";
  if (!file.size) return "파일이 비어 있습니다.";
  if (file.size >= MAX) return "100MB보다 작은 파일만 올릴 수 있습니다.";
  const start = new Uint8Array(await file.slice(0, 8).arrayBuffer());
  return BLENDS.some(magic => magic.every((x, i) => start[i] === x)) ? "" : "Blender 파일이 아닙니다. 다시 저장해서 올려 주세요.";
}

async function ask(path, meta) {
  let answer, body;
  try {
    answer = await fetch(UPLOAD + path, { headers: head(meta) });
    body = await answer.json();
  } catch { throw new Error("업로드 서버에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요."); }
  if (!answer.ok) throw new Error(body.error);
  return body;
}

function send(file, meta, progress) {
  return new Promise((done, fail) => {
    const request = new XMLHttpRequest(); // fetch는 얼마나 올렸는지 알려 주지 않는다
    request.open("POST", `${UPLOAD}/upload`);
    for (const [k, v] of Object.entries(head(meta))) request.setRequestHeader(k, v);
    request.setRequestHeader("Content-Type", "application/octet-stream");
    request.upload.onprogress = e => progress(e.loaded / e.total);
    request.onerror = () => fail(new Error("올리는 중에 연결이 끊겼습니다. 다시 올려 주세요."));
    request.onload = () => {
      let body = {};
      try { body = JSON.parse(request.responseText); } catch { /* 아래에서 실패로 */ }
      if (request.status === 202) done(body);
      else fail(new Error(body.error ?? "올리지 못했습니다. 잠시 뒤 다시 해 주세요."));
    };
    request.send(file);
  });
}

// ---------- 진행 표시: 화면을 옮겨 다녀도 남는다 ----------

const panel = h("div.uploads", { role: "status", "aria-label": "올린 파일", hidden: true });
document.body.append(panel);

function track(title) {
  const text = h("p.small"), bar = h("progress", { max: 1, value: 0, "aria-label": "올린 양" });
  const close = h("button", { hidden: true, onclick: () => { row.remove(); panel.hidden = !panel.children.length; } }, "닫기");
  const buttons = h("div.row", {}, close), row = h("div.upload", {}, h("strong", {}, title), text, bar, buttons);
  panel.prepend(row);
  panel.hidden = false;
  return {
    say(message) { text.textContent = message; },
    progress(part) { bar.value = part; text.textContent = `올리는 중 ${Math.floor(part * 100)}%`; },
    sent() { bar.hidden = true; },
    end(message, { bad = false, id } = {}) {
      bar.hidden = true;
      text.textContent = message;
      row.classList.toggle("bad", bad);
      close.hidden = false;
      if (id) buttons.prepend(h("button.primary", { onclick: () => { location.hash = modelUrl(id); location.reload(); } }, "보기"));
    },
  };
}

function published(data, blob) {
  const items = [...data.buildings.flatMap(b => b.floors.flatMap(f => f.items)), ...data.objects, ...data.unsorted];
  for (const item of items) for (const v of item.variants) {
    const at = v.history.findIndex(e => e.blob === blob);
    if (at >= 0 && !(at === 0 && v.pending)) return { id: item.id, error: at === 0 ? v.error : null };
  }
  return null;
}

async function follow(id, row) {
  const until = Date.now() + GIVE_UP;
  let stored = null;
  while (Date.now() < until) {
    try {
      if (!stored) {
        const now = await ask(`/status?id=${id}`);
        if (now.state === "failed") return row.end(now.reason, { bad: true });
        if (now.state === "done") {
          stored = now;
          if (now.hidden) return row.end("저장했습니다. 숨긴 모델이라 웹에는 나오지 않습니다.");
          row.say("저장했습니다. 변환 중입니다. 이 페이지를 닫아도 계속됩니다.");
        }
      }
      if (stored) {
        const found = published(await (await fetch("data.json", { cache: "no-cache" })).json(), stored.blob);
        if (found) return found.error ? row.end(`변환하지 못했습니다: ${found.error}`, { bad: true, id: found.id }) : row.end("반영됐습니다.", { id: found.id });
      }
    } catch (error) { console.warn(error); /* 잠깐 끊긴 것일 수 있으니 다시 묻는다 */ }
    await wait(POLL);
  }
  row.end("아직 처리 중입니다. 나중에 이 페이지를 다시 열어 확인해 주세요.");
}

async function start(file, meta, title) {
  const row = track(title);
  row.progress(0);
  sending++;
  let answer;
  try {
    answer = await send(file, meta, row.progress);
  } catch (error) {
    return row.end(error.message, { bad: true });
  } finally { sending--; }
  row.sent();
  if (answer.delayed) return row.end("파일은 저장했지만 변환을 바로 시작하지 못했습니다. 늦어도 내일 새벽에 처리됩니다.");
  row.say("올렸습니다. 처리 순서를 기다리는 중입니다.");
  await follow(answer.id, row);
}

addEventListener("beforeunload", e => { if (sending) e.preventDefault(); });
if (ready) for (const type of ["dragover", "drop"]) addEventListener(type, e => e.preventDefault()); // 빗나가게 놓아도 파일이 열리지 않게

// ---------- 양식 ----------

/** 파일 칸, 비밀번호, 올리기 버튼. describe()가 [정보, 제목]을 돌려준다. */
function parts(action, describe, { chosen = () => {}, sent = () => {} } = {}) {
  let file = null, check = 0;
  const name = h("span.small", {}, "여기에 끌어다 놓거나 눌러서 고르기");
  const input = h("input", { type: "file", accept: ".blend" });
  const drop = h("label.drop", {}, h("span", {}, "blend 파일"), input, name);
  const alert = h("p.alert", { role: "alert", hidden: true });
  const secret = h("input", { type: "password", autocomplete: "current-password", required: true, value: password });
  const button = h("button.primary", { type: "submit" }, action);
  const say = text => { alert.textContent = text; alert.hidden = !text; };

  async function choose(picked) {
    if (!picked) return;
    const mine = ++check;
    file = picked;
    name.textContent = `${picked.name} (${(picked.size / 1e6).toFixed(1)}MB)`;
    chosen(picked);
    const reason = await problem(picked);
    if (mine === check) say(reason);
  }
  input.addEventListener("change", () => choose(input.files[0]));
  drop.addEventListener("dragover", e => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", e => { e.preventDefault(); drop.classList.remove("over"); choose(e.dataTransfer.files[0]); });

  async function submit(e) {
    e.preventDefault();
    button.disabled = true;
    try {
      const reason = await problem(file);
      if (reason) return say(reason);
      const [meta, title] = describe();
      password = secret.value;
      await ask("/check", meta); // 큰 파일을 보내기 전에 비밀번호와 정보를 먼저 확인한다
      say("");
      start(file, meta, title);
      file = null;
      input.value = "";
      name.textContent = "여기에 끌어다 놓거나 눌러서 고르기";
      sent();
    } catch (error) {
      say(error.message);
    } finally { button.disabled = false; }
  }
  return { drop, alert, button, submit, secret: h("label", {}, "팀 비밀번호", secret), fresh: () => { secret.value ||= password; } };
}

const texture = () => h("p.small.soft", {}, "텍스처는 blend에 넣어 주세요. Blender에서 File > External Data > Pack Resources.");

/** 새 모델 올리기 버튼과 창. */
export function newModel(data) {
  const options = names => names.map(n => h("option", {}, n));
  const pick = names => [h("option", { value: "" }, "골라 주세요"), ...options(names)];
  const where = h("select", { required: true }, pick(data.buildings.map(b => b.name)));
  const what = h("select", { required: true }, pick([...new Set([...KINDS, ...data.kinds])]));
  const floor = h("select", { required: true }), floorRow = h("label", {}, "층", floor);
  const name = h("input", { type: "text", required: true, maxlength: 60 });
  const state = h("select", {}, options(["진행중", "완료"]));
  const hide = h("input", { type: "checkbox" });
  const object = () => what.value === "객체";
  const floors = () => {
    const own = data.buildings.find(b => b.name === where.value)?.floors.map(f => f.name) ?? [];
    floor.replaceChildren(...pick(own.length ? [...new Set(["전체", ...own])] : FLOORS));
  };
  where.addEventListener("change", floors);
  what.addEventListener("change", () => { floorRow.hidden = object(); floor.required = !object(); });
  floors();
  const form = parts("올리기", () => {
    const title = name.value.trim().normalize("NFC");
    return [{ mode: "new", building: where.value, floor: object() ? null : floor.value, kind: what.value, name: title, status: state.value, hidden: hide.checked }, title];
  }, {
    chosen: file => { name.value ||= file.name.replace(/\.blend$/i, "").normalize("NFC"); },
    sent: () => { name.value = ""; hide.checked = false; dialog.close(); },
  });
  const dialog = h("dialog", { "aria-label": "새 모델 올리기" }, h("form", { onsubmit: form.submit },
    h("h2", {}, "새 모델 올리기"),
    h("p.small.soft", {}, "팀원 전용입니다. 이미 있는 모델을 고쳤다면 그 모델 화면에서 올려 주세요."),
    form.drop, texture(),
    h("div.pair", {}, h("label", {}, "건물", where), h("label", {}, "종류", what), floorRow, h("label", {}, "상태", state)),
    h("label", {}, "이름", name),
    h("label.check", {}, hide, "웹에 보이지 않게 저장"),
    h("p.small.soft", {}, "표시하지 않으면 누구나 볼 수 있습니다."),
    form.secret, form.alert,
    h("div.row", {}, form.button, h("button", { type: "button", onclick: () => dialog.close() }, "취소"))));
  return { dialog, button: h("button.primary", { onclick: () => { form.fresh(); dialog.showModal(); } }, "새 모델 올리기") };
}

/** 모델 화면의 고친 파일 올리기. */
export function newVersion(item, v) {
  const form = parts("새 버전 올리기", () => [{ mode: "replace", branch: v.branch, path: v.path }, item.name]);
  return h("form.version", { "aria-label": "고친 파일 올리기", onsubmit: form.submit }, h("h2", {}, "고친 파일 올리기"),
    h("p.small", {}, "팀원 전용입니다. 파일 이름이 달라도 이 모델의 새 버전이 되고, 이전 버전은 기록에 남습니다."),
    form.drop, texture(), form.secret, form.alert, h("div.row", {}, form.button));
}
