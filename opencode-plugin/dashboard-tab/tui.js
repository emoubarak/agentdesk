import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";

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

function put(session) {
  try {
    mkdirSync(FOLDER, { recursive: true });
    const tmp = `${FOLDER}/${TID}.opencode.tui.tmp`;
    writeFileSync(tmp, JSON.stringify({ session, t: Date.now() / 1000, src: "tui" }));
    renameSync(tmp, `${FOLDER}/${TID}.opencode.json`);
  } catch {}
}

export default {
  id: "dashboard-tab",
  setup(ctx) {
    if (!/^t[0-9a-f]{8}$/.test(TID) || nested()) return;
    let last;
    const look = () => {
      let r;
      try {
        r = ctx.ui.router.current();
      } catch {
        return;
      }
      let sid;
      if (r?.type === "home") sid = "";
      else if (r?.type === "session" && r.sessionID && r.sessionID !== "dummy") {
        sid = r.sessionID;
        try {
          sid = ctx.data?.session?.root?.(sid) || sid;
        } catch {}
      } else return;
      if (sid !== last) put((last = sid));
    };
    look();
    const timer = setInterval(look, 400);
    timer.unref?.();
    return () => clearInterval(timer);
  },
};
