// 현황판에서 올린 blend를 비공개 저장소의 '받은 파일함'(임시 릴리스)으로 넘긴다.
// 파일은 여기에 저장하지도, 메모리에 담지도 않는다. 자세한 검사와 커밋은 pipeline/receive.py가 한다.
//
// 비밀 값: PASSWORD(팀 비밀번호), GITHUB_TOKEN(원본 저장소 하나의 Contents 쓰기 권한만)

const INBOX = "upload-inbox";
const MAX = 100_000_000; // Cloudflare 무료 요금제의 요청 크기
const NAME = /^[\p{L}\p{N}_(](?:[\p{L}\p{N}_ ()·.,+-]{0,58}[\p{L}\p{N}_)+])?$/u;

class Stop extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

export default {
  async fetch(request, env) {
    if (!env.ORIGIN || request.headers.get("Origin") !== env.ORIGIN) return Response.json({ error: "현황판에서만 쓸 수 있습니다." }, { status: 403 });
    const cors = { "Access-Control-Allow-Origin": env.ORIGIN, "Vary": "Origin", "Cache-Control": "no-store" };
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: { ...cors, "Access-Control-Allow-Methods": "GET, POST", "Access-Control-Allow-Headers": "authorization, x-upload, content-type", "Access-Control-Max-Age": "86400" } });
    }
    try {
      const [status, body] = await route(request, env);
      return Response.json(body, { status, headers: cors });
    } catch (error) {
      if (!(error instanceof Stop)) console.error(error);
      return Response.json({ error: error instanceof Stop ? error.message : "서버에 문제가 생겼습니다. 잠시 뒤 다시 해 주세요." }, { status: error.status ?? 500, headers: cors });
    }
  },
};

async function route(request, env) {
  const url = new URL(request.url);
  const at = `${request.method} ${url.pathname}`;
  if (!["GET /check", "GET /status", "POST /upload"].includes(at)) throw new Stop(404, "없는 주소입니다.");
  await login(request, env);
  if (at === "GET /status") return [200, await state(env, url.searchParams.get("id") ?? "")];
  const meta = information(request);
  return at === "GET /check" ? [200, { ok: true }] : [202, await upload(request, env, meta)];
}

// ---------- 확인 ----------

const digest = async text => new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));

async function login(request, env) {
  if ((env.PASSWORD ?? "").length < 12 || !env.GITHUB_TOKEN) throw new Stop(500, "업로드 서버 설정이 끝나지 않았습니다. 관리자에게 알려 주세요.");
  const { success } = await env.LIMIT.limit({ key: request.headers.get("CF-Connecting-IP") ?? "?" });
  if (!success) throw new Stop(429, "요청이 너무 많습니다. 잠시 뒤 다시 해 주세요.");
  let given = "";
  try { given = decodeURIComponent((request.headers.get("Authorization") ?? "").replace(/^Bearer ?/, "")); } catch { /* 아래에서 틀린 것으로 */ }
  const [a, b] = await Promise.all([digest(given), digest(env.PASSWORD)]);
  if (a.reduce((sum, x, i) => sum | (x ^ b[i]), 0)) throw new Stop(401, "비밀번호가 맞지 않습니다.");
}

function information(request) {
  const wrong = new Stop(400, "올리기 정보가 잘못됐습니다. 새로고침한 뒤 다시 해 주세요.");
  let meta;
  try { meta = JSON.parse(decodeURIComponent(request.headers.get("X-Upload") ?? "")); } catch { throw wrong; }
  if (!meta || JSON.stringify(meta).length > 2000) throw wrong;
  if (meta.mode === "replace") {
    if (typeof meta.branch !== "string" || typeof meta.path !== "string" || !/\.blend$/i.test(meta.path)) throw new Stop(400, "고칠 모델이 잘못됐습니다.");
  } else if (meta.mode === "new") {
    for (const [key, what] of [["building", "건물"], ["kind", "종류"], ["name", "이름"]]) {
      if (typeof meta[key] !== "string" || !NAME.test(meta[key].normalize("NFC"))) throw new Stop(400, `${what}에 쓸 수 없는 글자가 있거나 비어 있습니다.`);
    }
  } else throw wrong;
  return meta;
}

// ---------- GitHub ----------

const FAILED = "저장소에 저장하지 못했습니다. 잠시 뒤 다시 해 주세요.";

function github(env, path, init = {}, host = env.GITHUB_API ?? "https://api.github.com") {
  return fetch(`${host}/repos/${env.REPO}${path}`, {
    ...init,
    headers: { "Authorization": `Bearer ${env.GITHUB_TOKEN}`, "Accept": "application/vnd.github+json", "User-Agent": "sshs-3d-upload", ...init.headers },
  }).catch(error => { console.error(error); throw new Stop(502, FAILED); });
}

async function good(answer, what) {
  if (answer.ok) return answer;
  console.error(what, answer.status, (await answer.text()).slice(0, 300));
  throw new Stop(502, FAILED);
}

async function inbox(env) {
  const answer = await github(env, `/releases/tags/${INBOX}`);
  if (answer.status === 404) return null;
  return (await good(answer, "파일함")).json();
}

async function openInbox(env) {
  const found = await inbox(env);
  if (found) return found;
  const body = JSON.stringify({ tag_name: INBOX, name: "받은 파일함", body: "", prerelease: true, make_latest: "false" });
  const made = await github(env, "/releases", { method: "POST", body });
  if (made.status === 422) return (await inbox(env)) ?? good(made, "파일함 만들기"); // 동시에 올린 사람이 먼저 만들었다
  return (await good(made, "파일함 만들기")).json();
}

async function upload(request, env, meta) {
  const size = Number(request.headers.get("Content-Length") ?? NaN);
  if (!request.body || !(size > 0)) throw new Stop(400, "파일이 비어 있습니다.");
  if (size >= MAX) throw new Stop(413, "100MB보다 작은 파일만 올릴 수 있습니다.");
  const { id: release } = await openInbox(env);
  const id = crypto.randomUUID();
  const put = async (name, type, body) => good(await github(env, `/releases/${release}/assets?name=${name}`,
    { method: "POST", body, headers: { "Content-Type": type } }, env.GITHUB_UPLOADS ?? "https://uploads.github.com"), name);

  const { readable, writable } = new FixedLengthStream(size);
  const flow = request.body.pipeTo(writable);
  flow.catch(() => {}); // 끊기면 아래 put이 실패한다
  await put(`${id}.blend`, "application/octet-stream", readable);
  await flow;
  await put(`${id}.json`, "application/json", JSON.stringify(meta)); // 이것까지 있어야 다 올라온 것이다

  const call = await github(env, "/dispatches", { method: "POST", body: JSON.stringify({ event_type: "upload" }) }).catch(() => null);
  if (!call?.ok) console.error("자동 실행", call?.status);
  return { id, delayed: !call?.ok }; // 부르지 못해도 파일은 남아, 다음 실행 때 처리된다
}

async function state(env, id) {
  const release = id && await inbox(env);
  if (!release) return { state: "unknown" };
  let results = {};
  try { results = JSON.parse(release.body).results ?? {}; } catch { /* 아직 결과가 없다 */ }
  if (Object.hasOwn(results, id)) {
    const { ok, blob, hidden, reason } = results[id];
    return ok ? { state: "done", blob, hidden } : { state: "failed", reason };
  }
  return { state: release.assets.some(a => a.name === `${id}.json`) ? "waiting" : "unknown" };
}
