import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, renameSync, unlinkSync, writeFileSync } from "node:fs";

const TID = process.env.DASH_TERM || "";
const FOLDER = process.env.DASH_TERM_STATE || `${process.env.HOME || ""}/.local/share/agentdesk/term`;
function nested() {
  try {
    let pid = process.ppid, own = true;
    for (let i = 0; i < 30 && pid > 1; i++) {
      const comm = readFileSync(`/proc/${pid}/comm`, "utf8").trim();
      if (comm !== "opencode") own = false;
      if (["claude", "pi"].includes(comm) || (comm === "opencode" && !own)) return true;
      const st = readFileSync(`/proc/${pid}/stat`, "utf8");
      pid = Number(st.slice(st.lastIndexOf(")") + 2).split(" ")[1]);
    }
    if (process.env.DASH_REMOTE === "1") return false;
    if (!process.env.TMUX) return true;
    return execFileSync("tmux", ["display-message", "-p", "-t", process.env.TMUX_PANE || "", "#{session_name}"], { encoding: "utf8", timeout: 2000 }).trim() !== TID;
  } catch {
    return true;
  }
}
const IS_TERM = /^t[0-9a-f]{8}$/.test(TID) && !nested();

function put(name, data) {
  try {
    mkdirSync(FOLDER, { recursive: true });
    const tmp = `${FOLDER}/${TID}.opencode.tmp`;
    writeFileSync(tmp, JSON.stringify(data));
    renameSync(tmp, `${FOLDER}/${name}`);
  } catch {}
}
function dash(state, msg = "", ask = false) {
  if (state) return put(`${TID}.json`, { state, t: Date.now() / 1000, msg: msg.slice(0, 300), ask, agent: "opencode" });
  try {
    unlinkSync(`${FOLDER}/${TID}.json`);
  } catch {}
}

export default {
  id: "dashboard-status",
  setup(ctx) {
    if (!IS_TERM) return;
    const children = new Set();
    if (!existsSync(`${FOLDER}/${TID}.opencode.json`)) put(`${TID}.opencode.json`, { session: "", t: Date.now() / 1000 });
    const c = new AbortController();
    const byTui = () => {
      try {
        return JSON.parse(readFileSync(`${FOLDER}/${TID}.opencode.json`, "utf8")).src === "tui";
      } catch {
        return false;
      }
    };
    const note = (sid) => sid && !byTui() && put(`${TID}.opencode.json`, { session: sid, t: Date.now() / 1000 });

    const runs = new Set();
    const jobs = new Set();
    const shells = new Set();
    const asks = new Map(); // open requests (permission, form) : id -> { kind, msg }
    const outcomes = new Map();
    let seq = 0;
    const render = () => {
      const ask = asks.values().next().value;
      if (ask) return dash("wait", ask.msg, true);
      if (runs.size || jobs.size || shells.size) return dash("busy");
      const done = [...outcomes.values()].sort((a, b) => b.at - a.at)[0];
      if (done) return dash(done.state, done.msg);
      dash("");
    };
    const finish = (sid, state, msg) => {
      runs.delete(sid);
      outcomes.set(sid, { state, msg, at: Date.now() });
      render();
    };
    const on = {
      "session.execution.started": (sid) => (note(sid), runs.add(sid), outcomes.delete(sid), render()),
      "session.execution.succeeded": (sid) => finish(sid, "done", "opencode has finished"),
      "session.execution.failed": (sid) => finish(sid, "done", "opencode stopped on an error"),
      "session.execution.interrupted": (sid) => (runs.delete(sid), outcomes.delete(sid), render()),
      "session.shell.started": (sid, d) => (d.shell?.id && shells.add(d.shell.id), render()),
      "session.shell.ended": (sid, d) => (d.shell?.id && shells.delete(d.shell.id), render()),
      "session.viewed": note,
    };
    const clearAsk = (kind, id) => {
      if (id && asks.get(id)?.kind === kind) asks.delete(id);
      else for (const [key, value] of asks) if (value.kind === kind) asks.delete(key);
      render();
    };
    const ask = {
      "permission.asked": (d) => {
        asks.set(d.id || `perm-${++seq}`, { kind: "perm", msg: `opencode asks for permission (${d.action ?? d.request?.action ?? "tool"})` });
        render();
      },
      "form.created": (d) => {
        asks.set(d.form?.id || d.id || `form-${++seq}`, { kind: "form", msg: "opencode is waiting for your answer" });
        render();
      },
      "permission.replied": (d) => clearAsk("perm", d.requestID || d.id),
      "form.replied": (d) => clearAsk("form", d.id || d.form?.id),
      "form.cancelled": (d) => clearAsk("form", d.id || d.form?.id),
    };
    void (async () => {
      for await (const e of ctx.event.subscribe({ signal: c.signal })) {
        const d = e.data ?? {};
        if (e.type === "session.created" && d.parentID) children.add(d.sessionID);
        if (e.type === "experimental.job.updated") {
          const job = d.info;
          if (!job?.id) continue;
          if (job.status === "running") {
            if (job.kind === "shell" && job.persistent === true) jobs.delete(job.id);
            else jobs.add(job.id);
          } else jobs.delete(job.id);
          render();
        } else if (ask[e.type]) ask[e.type](d);
        else if (on[e.type] && !children.has(d.sessionID)) on[e.type](d.sessionID, d);
      }
    })().catch(() => {});
    return () => {
      c.abort();
      dash("");
    };
  },
};
