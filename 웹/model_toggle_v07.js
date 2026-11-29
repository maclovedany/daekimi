// 경로 토글. 서버 전체 설정이고 로그인한 사람만 바꿀 수 있다.
//   AI 연결(글): Claude 구독 / API      시안 이미지: GPT 구독 / API
(() => {
  const box = document.createElement("div");
  box.style.cssText = "position:fixed;left:12px;bottom:12px;z-index:9999;display:grid;gap:4px;padding:8px 10px;border-radius:14px;background:#fff;border:1px solid #d9d5cb;box-shadow:0 2px 8px rgba(0,0,0,.12);font:13px/1.2 system-ui,'Apple SD Gothic Neo',sans-serif;color:#1d1c1a";
  const note = document.createElement("div");
  note.style.cssText = "color:#a8261c;font-size:12px";
  note.hidden = true;
  const api = async (body) => {
    const opt = {};
    if (body) {
      const me = await (await fetch("/api/me")).json();
      Object.assign(opt, {method: "POST", headers: {"Content-Type": "application/json", "X-CSRF-Token": me.csrf}, body: JSON.stringify(body)});
    }
    const res = await fetch("/api/model-mode", opt);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || "바꾸지 못했습니다.");
    return data;
  };
  const ROWS = [["AI 연결", "mode", "options"], ["시안 이미지", "image_mode", "image_options"]];
  const buttons = {};
  for (const [title, field] of ROWS) {
    const row = document.createElement("div");
    row.style.cssText = "display:flex;align-items:center;gap:6px";
    const label = document.createElement("span");
    label.textContent = title;
    label.style.cssText = "min-width:64px;color:#6b6862";
    row.append(label);
    for (const key of ["subscription", "api"]) {
      const b = buttons[field + key] = document.createElement("button");
      b.type = "button";
      b.onclick = async () => {
        try { show(await api({[field]: key})); note.hidden = true; }
        catch (e) { note.textContent = e.message; note.hidden = false; }
      };
      row.append(b);
    }
    box.append(row);
  }
  box.append(note);
  function show(s) {
    for (const [, field, group] of ROWS) for (const [key, o] of Object.entries(s[group])) {
      const b = buttons[field + key], on = s[field] === key;
      b.textContent = o.label;
      b.title = o.available ? o.label + (o.model ? " · " + o.model : "") : "이 서버에서는 쓸 수 없습니다";
      b.disabled = !o.available;
      b.setAttribute("aria-pressed", String(on));
      b.style.cssText = "border:0;border-radius:999px;padding:5px 11px;font:inherit;cursor:" + (o.available ? "pointer" : "not-allowed") +
        ";background:" + (on ? "#0b6e4f" : "transparent") + ";color:" + (on ? "#fff" : o.available ? "#1d1c1a" : "#b5b1a8");
    }
  }
  const start = async () => { try { show(await api()); document.body.append(box); } catch (e) { /* 토글 없이도 화면은 쓴다 */ } };
  if (document.body) start(); else addEventListener("DOMContentLoaded", start);
})();
