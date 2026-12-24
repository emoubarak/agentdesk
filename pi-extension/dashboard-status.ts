import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, renameSync, unlinkSync, writeFileSync } from "node:fs";

const TID = process.env.DASH_TERM || "";
const FOLDER = process.env.DASH_TERM_STATE || `${process.env.HOME || ""}/.local/share/agentdesk/term`;
function nested(): boolean {
  try {
    let pid = process.ppid;
    for (let i = 0; i < 30 && pid > 1; i++) {
      if (["claude", "opencode", "pi"].includes(readFileSync(`/proc/${pid}/comm`, "utf8").trim())) return true;
      const st = readFileSync(`/proc/${pid}/stat`, "utf8");
      pid = Number(st.slice(st.lastIndexOf(")") + 2).split(" ")[1]);
    }
    if (!process.env.TMUX) return true;
    return execFileSync("tmux", ["display-message", "-p", "-t", process.env.TMUX_PANE || "", "#{session_name}"], { encoding: "utf8", timeout: 2000 }).trim() !== TID;
  } catch {
    return true;
  }
}
const IS_TERM = /^t[0-9a-f]{8}$/.test(TID) && !nested();

function dash(state: string, msg = "", ask = false) {
  if (!IS_TERM) return;
  const path = `${FOLDER}/${TID}.json`;
  try {
    if (!state) {
      try {
        unlinkSync(path);
      } catch {}
      return;
    }
    mkdirSync(FOLDER, { recursive: true });
    const tmp = `${FOLDER}/${TID}.tmp`;
    writeFileSync(tmp, JSON.stringify({ state, t: Date.now() / 1000, msg: msg.slice(0, 300), ask, agent: "Pi" }));
    renameSync(tmp, path); 
  } catch {}
}

function noteSession(ctx: any) {
  if (!IS_TERM) return;
  const file = ctx?.sessionManager?.getSessionFile?.() || "";
  if (!file) return;
  try {
    mkdirSync(FOLDER, { recursive: true });
    const tmp = `${FOLDER}/${TID}.pi.tmp`;
    writeFileSync(tmp, JSON.stringify({ session: file, id: ctx.sessionManager.getSessionId?.() || "", t: Date.now() / 1000 }));
    renameSync(tmp, `${FOLDER}/${TID}.pi.json`);
  } catch {}
}

let draftAt = 0;
let draftTimer: ReturnType<typeof setTimeout> | undefined;
let draftText = "";
function writeDraft() {
  draftTimer = undefined;
  draftAt = Date.now();
  try {
    mkdirSync(FOLDER, { recursive: true });
    const tmp = `${FOLDER}/${TID}.draft.tmp`;
    writeFileSync(tmp, JSON.stringify({ text: draftText, t: Date.now() / 1000 }));
    renameSync(tmp, `${FOLDER}/${TID}.draft.json`);
  } catch {}
}
function clearDraft() {
  if (draftTimer) clearTimeout(draftTimer);
  draftTimer = undefined;
  draftText = "";
  try {
    unlinkSync(`${FOLDER}/${TID}.draft.json`);
  } catch {}
}
function onUpdate(event: any) {
  const m = event?.message;
  if (!m || m.role !== "assistant" || !Array.isArray(m.content)) return;
  draftText = m.content.filter((b: any) => b?.type === "text").map((b: any) => b.text || "").join("\n\n");
  if (!draftText.trim()) return;
  if (draftTimer) return;
  const wait = Math.max(0, 250 - (Date.now() - draftAt));
  draftTimer = setTimeout(writeDraft, wait);
}

export default async function (pi: ExtensionAPI) {
  if (!IS_TERM) return;
  pi.on("message_update", (event) => onUpdate(event));
  pi.on("message_end", () => clearDraft());

  pi.on("session_start", (_event, ctx) => noteSession(ctx));
  pi.on("agent_start", () => dash("busy"));
  pi.on("turn_start", () => dash("busy"));
  pi.on("tool_call", () => dash("busy"));
  pi.on("ui_prompt_start", (event) => dash("wait", event.title || "Pi is waiting for your answer", true));
  pi.on("ui_prompt_end", () => dash("busy"));
  pi.on("agent_settled", (event) => dash("done", event.aborted ? "Pi stopped" : "Pi has finished"));
  pi.on("turn_end", (_event, ctx) => noteSession(ctx));
  pi.on("session_shutdown", () => {
    clearDraft();
    dash("");
  });
}
