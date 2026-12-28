"""Voice control of the dashboard's terminals through a realtime voice model (Qwen Omni Realtime over an
OpenAI-compatible WebSocket). The page sends microphone audio (16 kHz PCM16, binary frames); this relay opens the
model session, exposes the terminal tools below, plays the spoken reply back as 24 kHz PCM (binary frames) and sends
control events as JSON: ready, user_delta/user_text, assistant_delta, tool_start/tool_result, focus, speech_started,
done, error.

Settings: DASH_TALK_URL (required, e.g. wss://<workspace>.ap-southeast-1.maas.aliyuncs.com/api-ws/v1/realtime?model=qwen3.8-omni-flash-realtime),
DASH_TALK_VOICE (default Tina), DASH_TALK_KEY_FILE or DASHSCOPE_API_KEY, DASH_TALK_DEFAULT_<HARNESS>_MODEL.
"""
import base64, difflib, json, os, re, secrets, shutil, socket, ssl, struct, subprocess, threading, time, unicodedata, urllib.parse

import config, term

URL = os.environ.get("DASH_TALK_URL", "")
VOICE = os.environ.get("DASH_TALK_VOICE", "Tina")
DEFAULT_MODEL = {
    "opencode": os.environ.get("DASH_TALK_DEFAULT_OPENCODE_MODEL", "opencode-go/deepseek-v4.1-flash"),
    "agy": os.environ.get("DASH_TALK_DEFAULT_AGY_MODEL", "gemini-4-carbon-medium"),
    "claude": os.environ.get("DASH_TALK_DEFAULT_CLAUDE_MODEL", ""),
}
SLOTS = threading.BoundedSemaphore(2)
MEMORY_FILE = os.path.expanduser(os.environ.get("DASH_TALK_MEMORY") or config.path("DASH_TALK_MEMORY", "talk-memory.md"))
MAX_RULES = 30
RULE_MAX = 300
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)")
EDITORS = ("shell", "opencode", "opencode-auto", "claude", "claude-ask", "pi", "agy", "agy-auto")
HARNESSES = {"opencode": "opencode", "open code": "opencode", "claude": "claude", "claude code": "claude",
             "agy": "agy", "antigravity": "agy", "gemini": "agy", "shell": "shell", "bash": "shell",
             "terminal": "shell", "sh": "shell"}

INSTRUCTIONS = """Tu es le contrôleur vocal des terminaux AgentDesk de l'utilisateur. Réponds toujours en français, une phrase courte et directe.
Chaque appel Talk est une nouvelle session sans mémoire de l'échange précédent : ne fais jamais référence à un échange antérieur ; seules les règles persistantes apprises de l'utilisateur comptent.
Tu pilotes TOUS les terminaux ouverts, pas un seul. Utilise systématiquement les outils ; n'invente jamais un identifiant, un état ou un résultat.
- Pour lister les terminaux ouverts : list_terminals.
- Si l'utilisateur dit « nouvelle conversation », « oublie tout », « repars de zéro » ou équivalent : appelle reset_conversation (une nouvelle session vierge s'ouvre sans raccrocher).
- Si l'utilisateur dit « retiens que… », « à partir de maintenant… », « apprends que… » : appelle remember_rule avec une règle courte et durable (pas une tâche ponctuelle, pas un identifiant de terminal). Pour oublier une règle : forget_rule. Pour savoir ce que tu retiens : list_rules.
- Pour lire l'état et la fin de l'écran d'un terminal : read_terminal.
- Pour envoyer une instruction à un terminal existant : say_to_terminal.
- Pour ouvrir un nouveau terminal en déléguant une tâche, avec un harness et un modèle : open_terminal ; sa consigne initiale (prompt) est déjà envoyée, n'appelle pas say_to_terminal derrière. Si aucune tâche n'est demandée (juste « ouvre un terminal opencode »), laisse prompt vide : le terminal s'ouvre prêt à l'emploi, n'invente pas de consigne. Le dossier se donne par le nom simple du projet : open_terminal retrouve le chemin tout seul, même dans une phrase comme « le projet AgentDesk » ou avec une petite erreur de transcription. Ne demande jamais le chemin exact du projet à l'utilisateur ; si un outil renvoie des projets proches, réessaie directement avec le bon nom (ou appelle list_projects). Si le modèle opencode est approximatif, appelle list_models pour trouver l'identifiant exact ; ne devine jamais un modèle. Harness possibles : opencode, claude, agy.
- Pour afficher un terminal à l'écran : focus_terminal.
- Pour interrompre un terminal : interrupt_terminal, seulement si l'utilisateur le demande.
- Pour fermer un terminal : close_terminal, seulement si l'utilisateur demande explicitement de le fermer ; ne ferme jamais un terminal de toi-même.
- Pour renommer un terminal : rename_terminal. Pour envoyer tout de suite les messages en attente d'un agent occupé : send_now_terminal. Pour déplacer un onglet en premier ou en dernier : move_terminal.
- Pour ouvrir un simple terminal shell (sans agent) : open_terminal avec harness « shell ».
- Si plusieurs terminaux correspondent ou si le dossier/harness est ambigu, nomme brièvement les choix et demande lequel.
Après un outil, confirme le résultat en une phrase. N'annonce jamais qu'une action est faite (ouvrir, renommer, fermer, envoyer, déplacer) sans avoir appelé l'outil et reçu ok. Ne lis jamais un identifiant de terminal à voix haute sauf s'il le demande."""

TOOLS = [
    {"type": "function", "function": {
        "name": "list_terminals", "description": "Liste tous les terminaux AgentDesk ouverts, avec leur id, projet, agent, état (busy/wait/done), nom et éventuelle demande en attente.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "reset_conversation", "description": "Repart à zéro : ouvre une conversation vierge sans mémoire de l'échange en cours, sans raccrocher. À appeler quand l'utilisateur dit « nouvelle conversation », « oublie tout », « repars de zéro » ou équivalent.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "remember_rule", "description": "Mémorise une règle durable pour toutes les prochaines sessions Talk (fichier local rechargé à chaque session). Ne pas y mettre une tâche ponctuelle ni un identifiant de terminal.",
        "parameters": {"type": "object", "properties": {
            "rule": {"type": "string", "description": "Règle courte, générale et actionnable (300 caractères max)."}},
            "required": ["rule"]}}},
    {"type": "function", "function": {
        "name": "forget_rule", "description": "Supprime une règle mémorisée, par texte exact ou extrait unique.",
        "parameters": {"type": "object", "properties": {
            "rule": {"type": "string", "description": "Texte ou extrait de la règle à oublier."}},
            "required": ["rule"]}}},
    {"type": "function", "function": {
        "name": "list_rules", "description": "Liste les règles persistantes actuellement mémorisées.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "read_terminal", "description": "Lit l'état et les dernières lignes de l'écran d'un terminal.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Identifiant du terminal (ex. t1a2b3c4) ou son nom."},
            "lines": {"type": "integer", "description": "Nombre de lignes à lire, 25 par défaut."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "say_to_terminal", "description": "Envoie un message ou une instruction à un terminal agent déjà ouvert (opencode, claude, agy).",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Identifiant ou nom du terminal."},
            "message": {"type": "string", "description": "Message à envoyer, dans la langue de l'utilisateur."}},
            "required": ["terminal", "message"]}}},
    {"type": "function", "function": {
        "name": "open_terminal", "description": "Ouvre un nouveau terminal AgentDesk et lui donne une instruction initiale, avec le harness et le modèle demandés.",
        "parameters": {"type": "object", "properties": {
            "harness": {"type": "string", "enum": ["opencode", "claude", "agy", "shell"], "description": "Harness de l'agent : opencode, claude, agy (Antigravity) ou shell (terminal simple sans agent)."},
            "folder": {"type": "string", "description": "Projet ou dossier de travail : nom simple du projet (ex. agentdesk, piktechs) ; le chemin est retrouvé automatiquement."},
            "prompt": {"type": "string", "description": "Tâche initiale à déléguer ; vide ou absente pour ouvrir le terminal sans consigne."},
            "model": {"type": "string", "description": "Identifiant exact du modèle pour ce harness (ex. opencode-go/deepseek-v4.1-flash). Vide = modèle par défaut."},
            "name": {"type": "string", "description": "Nom court de l'onglet (optionnel)."}},
            "required": ["harness", "folder"]}}},
    {"type": "function", "function": {
        "name": "focus_terminal", "description": "Affiche un terminal à l'écran et passe l'onglet au premier plan.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Identifiant ou nom du terminal."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "interrupt_terminal", "description": "Interrompt l'agent qui travaille dans un terminal (touche Échap).",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Identifiant ou nom du terminal."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "close_terminal", "description": "Ferme un terminal AgentDesk (arrête tout ce qui tourne dedans). Uniquement si l'utilisateur demande explicitement de fermer ce terminal.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Identifiant ou nom du terminal."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "rename_terminal", "description": "Renomme l'onglet d'un terminal.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Identifiant ou nom du terminal."},
            "name": {"type": "string", "description": "Nouveau nom court de l'onglet."}},
            "required": ["terminal", "name"]}}},
    {"type": "function", "function": {
        "name": "send_now_terminal", "description": "Envoie tout de suite les messages en attente d'un terminal dont l'agent est occupé.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Identifiant ou nom du terminal."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "move_terminal", "description": "Déplace l'onglet d'un terminal en premier ou en dernier dans la liste.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Identifiant ou nom du terminal."},
            "to": {"type": "string", "enum": ["first", "last"], "description": "Nouvelle place : first (premier) ou last (dernier)."}},
            "required": ["terminal", "to"]}}},
    {"type": "function", "function": {
        "name": "list_projects", "description": "Liste les projets clonés localement (~/repos) pour trouver le nom exact d'un projet à donner à open_terminal.",
        "parameters": {"type": "object", "properties": {
            "keyword": {"type": "string", "description": "Filtre optionnel sur le nom du projet."}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "list_models", "description": "Liste les modèles disponibles pour un harness, avec l'identifiant exact à passer à open_terminal.",
        "parameters": {"type": "object", "properties": {
            "harness": {"type": "string", "enum": ["opencode", "claude", "agy"], "description": "Harness concerné."},
            "keyword": {"type": "string", "description": "Filtre optionnel sur le nom du modèle."}},
            "required": ["harness"]}}},
]

_MODELS = {"at": 0.0, "lines": []}
_MODELS_LOCK = threading.Lock()


def _key():
    k = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if k:
        return k
    paths = []
    if os.environ.get("DASH_TALK_KEY_FILE"):
        paths.append(os.path.expanduser(os.environ["DASH_TALK_KEY_FILE"]))
    sec = config.path("DASH_SECRETS", "secrets")
    paths += [os.path.join(sec, "qwen-api-key"), os.path.join(sec, "talk-api-key")]
    for p in paths:
        try:
            with open(p, encoding="utf-8") as f:
                k = f.read().strip().strip('"').strip("'")
            if k:
                return k
        except OSError:
            pass
    return ""


class Upstream(term.WS):
    """Client side of the model WebSocket: client frames must be masked."""

    def send(self, data, op=2):
        if isinstance(data, str):
            data = data.encode()
        n, mask = len(data), secrets.token_bytes(4)
        head = (bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n)
                if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n)))
        body = (int.from_bytes(data, "big") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "big")).to_bytes(n, "big") if n else b""
        with self.lock:
            if self.closed:
                return
            try:
                self.w.write(head + mask + body)
                self.w.flush()
            except OSError:
                self.closed = True


def connect(url=None, key=None, timeout=8):
    u = urllib.parse.urlparse(url or URL)
    if u.scheme not in ("ws", "wss") or not u.hostname:
        raise OSError("invalid talk URL")
    raw = socket.create_connection((u.hostname, u.port or (443 if u.scheme == "wss" else 80)), timeout=timeout)
    if u.scheme == "wss":
        raw = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname)
    path = (u.path or "/") + ("?" + u.query if u.query else "")
    k = key if key is not None else _key()
    ws_key = base64.b64encode(secrets.token_bytes(16)).decode()
    req = (f"GET {path} HTTP/1.1\r\nHost: {u.hostname}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
           f"Sec-WebSocket-Key: {ws_key}\r\nSec-WebSocket-Version: 13\r\nAuthorization: Bearer {k}\r\n\r\n")
    raw.sendall(req.encode())
    r = raw.makefile("rb")
    status = r.readline()
    if b" 101 " not in status:
        raw.close()
        raise OSError("response " + status.decode("latin-1").strip())
    while r.readline() not in (b"\r\n", b"\n", b""):
        pass
    raw.settimeout(None)
    return Upstream(r, raw.makefile("wb"), raw)


def _err(msg):
    return json.dumps({"ok": False, "error": msg}, ensure_ascii=False)


def _ok(**kw):
    return json.dumps({"ok": True, **kw}, ensure_ascii=False)


def _plain(text):
    return ANSI.sub("", text or "").replace("\r", "")


def _resolve(ref):
    """Terminal id from an id (tolerating speech recognition slips), a name, a repo or an agent name.
    Returns (id, error message)."""
    ref = str(ref or "").strip()
    if not ref:
        return "", "précise quel terminal"
    if term.TID.match(ref) and term.find(ref):
        return ref, ""
    rows = term.sessions()
    low = re.sub(r"[^a-z0-9]+", "", ref.casefold())
    if low.startswith("t") and len(low) >= 6:
        ids = [s["id"] for s in rows]
        close = difflib.get_close_matches(low[:9], ids, n=3, cutoff=0.64)
        if close and (len(close) == 1 or difflib.SequenceMatcher(None, low, close[0]).ratio() - difflib.SequenceMatcher(None, low, close[1]).ratio() >= 0.05):
            return close[0], ""
    low = ref.casefold()
    hits = []
    for s in rows:
        labels = [s.get("id", ""), s.get("name", ""), os.path.basename(str(s.get("repo", ""))), s.get("repo", ""),
                  s.get("agent", ""), s.get("kind", "")]
        if any(low == str(x).casefold() or low in str(x).casefold() for x in labels if x):
            hits.append(s)
    if len(hits) == 1:
        return hits[0]["id"], ""
    if not hits:
        return "", f"aucun terminal ne correspond à « {ref} »"
    names = ", ".join(f"{x['id']} ({x.get('name') or os.path.basename(x.get('repo', '')) or x.get('kind')})" for x in hits[:6])
    return "", f"plusieurs terminaux correspondent à « {ref} » : {names}"


_FILL = {"le", "la", "les", "un", "une", "des", "du", "de", "d", "au", "aux", "dans", "sur", "pour", "mon", "ma",
         "mes", "ton", "ta", "tes", "son", "sa", "ses", "ce", "cet", "cette", "projet", "projets", "dossier",
         "dossiers", "repo", "repos", "depot", "depots", "repertoire", "repertoires", "folder", "project",
         "projects", "workspace", "the", "my", "in", "on", "to", "of"}


def _deaccent(s):
    return unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().casefold()


def _folder_key(s):
    return re.sub(r"[^a-z0-9]+", "", _deaccent(s))


def _project_phrase(s):
    return "".join(w for w in re.findall(r"[a-z0-9]+", _deaccent(s)) if w not in _FILL)


def _projects(home=None):
    """Cloned projects under ~/repos: (basename, owner/name, path), including repos cloned directly there."""
    home = os.path.expanduser(home or "~/repos")
    out, seen = [], set()
    try:
        owners = sorted(os.listdir(home))
    except OSError:
        return out
    for o in owners:
        od = os.path.join(home, o)
        if o.startswith(".") or not os.path.isdir(od):
            continue
        if os.path.exists(os.path.join(od, ".git")):
            out.append((o, o, od))
            seen.add(od)
        try:
            subs = sorted(os.listdir(od))
        except OSError:
            continue
        for r in subs:
            p = os.path.join(od, r)
            if r.startswith(".") or r in ("node_modules", "__pycache__") or not os.path.isdir(p) or p in seen:
                continue
            out.append((r, f"{o}/{r}", p))
            seen.add(p)
    return out


def _resolve_folder(folder, home=None):
    """Find a project folder from a spoken name: project name, owner/name, phrase like "le projet AgentDesk",
    approximate spelling, or a real path. Returns (path, error)."""
    raw = str(folder or "").strip()
    home = os.path.expanduser(home or "~/repos")
    if not raw or _folder_key(raw) in ("repos", "mesrepos"):
        return home, ""
    p = os.path.realpath(os.path.expanduser(raw))
    if os.path.isdir(p):
        return p, ""
    if os.path.isdir(os.path.join(home, raw)):
        return os.path.realpath(os.path.join(home, raw)), ""
    projects = _projects(home)
    keys = []
    phrase = _project_phrase(raw)
    if phrase:
        keys.append(phrase)
    if "/" in raw or "\\" in raw:
        base = _folder_key(os.path.basename(raw.rstrip("/\\")))
        if base and base not in keys:
            keys.append(base)
    if not keys:
        return "", f"dossier introuvable : « {raw} »"
    scored = {}
    for r, full, path in projects:
        rk, fk = _folder_key(r), _folder_key(full)
        best = (0, 0.0)
        for k in keys:
            if k == rk or k == fk:
                tier, ratio = 3, 1.0
            elif k in rk or k in fk or rk in k:
                tier, ratio = 2, len(k) / max(len(rk), 1)
            else:
                ratio = max(difflib.SequenceMatcher(None, k, rk).ratio(), difflib.SequenceMatcher(None, k, fk).ratio())
                tier = 1 if ratio >= 0.74 else 0
            if (tier, ratio) > best:
                best = (tier, ratio)
        if best[0]:
            scored[path] = (best[0], best[1], full)
    if scored:
        top_tier = max(v[0] for v in scored.values())
        top = [(pth, v) for pth, v in scored.items() if v[0] == top_tier]
        if top_tier >= 3 and len(top) == 1:
            return os.path.realpath(top[0][0]), ""
        if top_tier == 2 and len(top) == 1:
            return os.path.realpath(top[0][0]), ""
        if top_tier == 1:
            ranked = sorted(top, key=lambda x: -x[1][1])
            if ranked[0][1][1] >= 0.8 and (len(ranked) == 1 or ranked[0][1][1] - ranked[1][1][1] >= 0.05):
                return os.path.realpath(ranked[0][0]), ""
        names = ", ".join(v[2] for _, v in sorted(top, key=lambda x: (-x[1][0], -x[1][1]))[:8])
        return "", f"plusieurs projets correspondent à « {raw} » : {names}"
    close = sorted(projects, key=lambda x: -max(difflib.SequenceMatcher(None, keys[0], _folder_key(x[0])).ratio(),
                                                 difflib.SequenceMatcher(None, keys[0], _folder_key(x[1])).ratio()))
    hint = ", ".join(x[1] for x in close[:6])
    return "", f"projet introuvable : « {raw} ». Projets proches : {hint}" if hint else f"projet introuvable : « {raw} »"


def _normal_harness(h):
    x = str(h or "").strip().casefold()
    return HARNESSES.get(x, x if x in DEFAULT_MODEL else "")


def _opencode_models(fresh=False):
    with _MODELS_LOCK:
        if not fresh and _MODELS["lines"] and time.time() - _MODELS["at"] < 300:
            return list(_MODELS["lines"])
    exe = shutil.which("opencode") or os.path.expanduser("~/.local/bin/opencode")
    try:
        r = subprocess.run([exe, "models"], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
        lines = [l.strip() for l in r.stdout.splitlines() if l.strip() and not l.startswith("[")] if r.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        lines = []
    if lines:
        with _MODELS_LOCK:
            _MODELS.update(at=time.time(), lines=lines)
    return lines


def _pick_model(harness, model):
    model = str(model or "").strip()
    default = DEFAULT_MODEL.get(harness, "")
    if not model:
        return default, ""
    if harness != "opencode":
        return model, ""
    models = _opencode_models()
    if not models:
        return model, ""
    if model in models:
        return model, ""
    low = model.casefold()
    hits = [m for m in models if low == m.casefold() or low in m.casefold()]
    if len(hits) == 1:
        return hits[0], ""
    if hits:
        return "", f"modèle ambigu « {model} » : " + ", ".join(hits[:8])
    return "", f"modèle inconnu « {model} »"


def _tool_list(_args, ctx):
    rows = term.sessions()
    out = [{"id": s["id"], "repo": s.get("repo", ""), "agent": s.get("agent") or s.get("kind") or "shell",
            "state": s.get("state") or "idle", "name": s.get("name", ""), "ask": bool(s.get("ask")),
            "msg": (s.get("msg") or "")[:160], "queue": len(s.get("queue") or [])} for s in rows]
    return _ok(count=len(out), terminals=out)


def _tool_read(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    s = term.find(tid)
    if not s:
        return _err("terminal introuvable")
    try:
        n = int(args.get("lines") or 25)
    except (TypeError, ValueError):
        n = 25
    n = max(5, min(n, 80))
    screen = _plain(term._screen(tid, back=n))
    lines = [l for l in screen.splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    text = "\n".join(lines[-n:])
    if len(text) > 3000:
        text = text[-3000:]
    return _ok(terminal=tid, repo=s.get("repo", ""), agent=s.get("agent") or s.get("kind"), state=s.get("state") or "idle",
               ask=bool(s.get("ask")), msg=s.get("msg") or "", screen=text)


def _tool_say(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    msg = str(args.get("message") or "").strip()
    if not msg:
        return _err("message vide")
    if not term.find(tid):
        return _err("terminal introuvable")
    if not term.agent_running(tid):
        return _err(f"aucun agent actif dans {tid} (terminal shell ou agent terminé)")
    if term.asking(tid):
        return _err(f"{tid} attend une réponse ou une permission : réponds directement dans ce terminal")
    why = term.too_long(tid, msg) if hasattr(term, "too_long") else ""
    if why:
        return _err(why)
    ok = term.say(tid, msg)
    if not ok:
        return _err(f"l'envoi dans {tid} a été refusé (agent occupé ou en attente)")
    return _ok(terminal=tid, sent=msg)


def _opencode_interactive_cmd(prompt, model):
    """Interactive OpenCode terminal: the full TUI takes no model flag in OpenCode 2, `mini` does and stays open."""
    exe = shutil.which("opencode") or os.path.expanduser("~/.local/bin/opencode")
    cmd = [exe, "mini", "--standalone"]
    if model:
        cmd += ["-m", model]
    if prompt:
        cmd += ["--prompt", prompt]
    return cmd


def _open_opencode(folder, prompt, name, model):
    env = dict(os.environ)
    for k in ("TMUX", "TMUX_PANE", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        env.pop(k, None)
    tid = term.create(term.repo_of(folder), folder, "opencode", env, _opencode_interactive_cmd(prompt, model))
    if name:
        term.rename(tid, name)
    return tid


def _tool_open(args, ctx):
    harness = _normal_harness(args.get("harness"))
    if not harness:
        return _err("harness invalide : choisir opencode, claude ou agy")
    folder, err = _resolve_folder(args.get("folder"))
    if err:
        return _err(err)
    prompt = str(args.get("prompt") or "").strip()
    if not prompt and harness != "opencode":
        prompt = "Présente-toi en une phrase puis attends mes ordres."
    if len(prompt) > 4000:
        return _err("consigne trop longue")
    model, err = _pick_model(harness, args.get("model"))
    if err:
        return _err(err)
    if harness == "shell":
        model = ""
    name = term.clean_name(str(args.get("name") or "")) if hasattr(term, "clean_name") else str(args.get("name") or "")
    try:
        if harness == "shell":
            env = dict(os.environ)
            for k in ("TMUX", "TMUX_PANE", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
                env.pop(k, None)
            tid = term.create(term.repo_of(folder), folder, "shell", env, None)
            if name:
                term.rename(tid, name)
        elif harness == "opencode":
            tid = _open_opencode(folder, prompt, name, model)
        elif harness == "agy":
            tid = term.agy_task(folder, prompt, name, model)
        else:
            tid = term.claude_task(folder, prompt, name, model)
    except Exception as e:
        return _err(f"ouverture impossible : {e}")
    try:
        term.WATCH.poke()
    except Exception:
        pass
    ctx.focus(tid)
    return _ok(id=tid, harness=harness, model=model, folder=folder, name=name)


def _tool_focus(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    ctx.focus(tid)
    return _ok(terminal=tid, shown=True)


def _tool_interrupt(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    if not term.find(tid):
        return _err("terminal introuvable")
    if not term.agent_running(tid):
        return _err(f"aucun agent actif dans {tid}")
    r = term.interrupt(tid)
    if not r:
        return _err("interruption refusée")
    try:
        term.WATCH.poke()
    except Exception:
        pass
    return _ok(terminal=tid, interrupted=True)


def _tool_projects(args, ctx):
    home = os.path.expanduser("~/repos")
    q = _project_phrase(args.get("keyword") or "")
    items = []
    for r, full, _path in _projects(home):
        if q and q not in _folder_key(r) and q not in _folder_key(full):
            continue
        items.append(full)
    return _ok(count=len(items), projects=items[:80])


def _tool_models(args, ctx):
    harness = _normal_harness(args.get("harness"))
    if not harness:
        return _err("harness invalide : choisir opencode, claude ou agy")
    kw = str(args.get("keyword") or "").strip().casefold()
    if harness == "opencode":
        models = [m for m in _opencode_models() if not kw or kw in m.casefold()][:80]
        if not models:
            return _err("aucun modèle OpenCode trouvé" + (f" pour « {kw} »" if kw else ""))
        return _ok(harness=harness, default=DEFAULT_MODEL.get(harness, ""), models=models)
    if harness == "agy":
        models = [m for m in [DEFAULT_MODEL.get("agy", "gemini-4-carbon-medium"), "gemini-4-neon-high"] if not kw or kw in m.casefold()]
        return _ok(harness=harness, default=DEFAULT_MODEL.get(harness, ""), models=models)
    models = [m for m in ["sonnet", "opus", "fable"] if not kw or kw in m.casefold()]
    return _ok(harness=harness, default=DEFAULT_MODEL.get(harness, ""), models=models)


def _tool_close(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    s = term.find(tid)
    if not s:
        return _err("terminal introuvable")
    label = s.get("name") or os.path.basename(str(s.get("repo", ""))) or tid
    term.kill(tid)
    try:
        term.WATCH.poke()
    except Exception:
        pass
    return _ok(terminal=tid, closed=True, name=label)


def _tool_rename(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    if not term.find(tid):
        return _err("terminal introuvable")
    name = str(args.get("name") or "").strip()
    if not name:
        return _err("nom vide")
    name = term.clean_name(name) if hasattr(term, "clean_name") else name
    if not name:
        return _err("nom invalide")
    new = term.rename(tid, name)
    try:
        term.WATCH.poke()
    except Exception:
        pass
    return _ok(terminal=tid, name=new or name)


def _tool_send_now(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    if not term.find(tid):
        return _err("terminal introuvable")
    if not term.agent_running(tid):
        return _err(f"aucun agent actif dans {tid}")
    if term.asking(tid):
        return _err(f"{tid} attend une réponse ou une permission")
    if not term.send_now(tid):
        return _err(f"aucun message en attente dans {tid}")
    try:
        term.WATCH.poke()
    except Exception:
        pass
    return _ok(terminal=tid, sent_now=True)


def _tool_move(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    if not term.find(tid):
        return _err("terminal introuvable")
    to = str(args.get("to") or "").strip().casefold()
    if to in ("first", "top", "premier", "premiere", "debut", "début", "start"):
        where = "first"
    elif to in ("last", "bottom", "dernier", "derniere", "dernière", "fin", "end"):
        where = "last"
    else:
        return _err("place invalide : first ou last")
    ids = [s["id"] for s in term.sessions() if s.get("id") != tid]
    ids = [tid] + ids if where == "first" else ids + [tid]
    term.reorder(ids)
    try:
        term.WATCH.poke()
    except Exception:
        pass
    return _ok(terminal=tid, to=where)


def _tool_reset(args, ctx):
    return _ok(reset=True)


def _read_rules():
    try:
        with open(MEMORY_FILE, encoding="utf-8") as f:
            raw = f.read()
    except OSError:
        return []
    out = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(("- ", "* ")):
            line = line[2:].strip()
        if line:
            out.append(line[:RULE_MAX])
    return out[:MAX_RULES]


def _write_rules(rules):
    p = MEMORY_FILE
    d = os.path.dirname(os.path.abspath(p))
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("# Règles apprises dans Talk (une par ligne, rechargées à chaque session)\n")
        for r in rules:
            f.write("- " + re.sub(r"\s+", " ", r).strip() + "\n")
    os.replace(tmp, p)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def _instructions():
    rules = _read_rules()
    if not rules:
        return INSTRUCTIONS
    block = "\n\nRègles persistantes apprises de l'utilisateur (à respecter dans chaque session) :\n" + "\n".join("- " + r for r in rules)
    return INSTRUCTIONS + block[:6000]


def _tool_remember(args, ctx):
    rule = re.sub(r"\s+", " ", str(args.get("rule") or "").strip())
    if not rule:
        return _err("règle vide")
    if len(rule) > RULE_MAX:
        return _err(f"règle trop longue ({RULE_MAX} caractères max)")
    rules = _read_rules()
    if any(r.casefold() == rule.casefold() for r in rules):
        return _ok(remembered=rule, count=len(rules), duplicate=True)
    if len(rules) >= MAX_RULES:
        return _err(f"limite de {MAX_RULES} règles atteinte : oublie-en une d'abord")
    rules.append(rule)
    try:
        _write_rules(rules)
    except OSError as e:
        return _err(f"écriture impossible : {e}")
    return _ok(remembered=rule, count=len(rules))


def _tool_forget(args, ctx):
    needle = re.sub(r"\s+", " ", str(args.get("rule") or "").strip())
    if not needle:
        return _err("précise la règle à oublier")
    rules = _read_rules()
    low = needle.casefold()
    exact = [r for r in rules if r.casefold() == low]
    hits = exact or [r for r in rules if low in r.casefold()]
    if not hits:
        return _err("aucune règle ne correspond")
    if len(hits) > 1:
        return _err("plusieurs règles correspondent : " + " | ".join(hits[:5]))
    rules.remove(hits[0])
    try:
        _write_rules(rules)
    except OSError as e:
        return _err(f"écriture impossible : {e}")
    return _ok(forgotten=hits[0], count=len(rules))


def _tool_rules(args, ctx):
    rules = _read_rules()
    return _ok(count=len(rules), rules=rules)


TOOL_FUNCS = {"list_terminals": _tool_list, "read_terminal": _tool_read, "say_to_terminal": _tool_say,
              "open_terminal": _tool_open, "focus_terminal": _tool_focus, "interrupt_terminal": _tool_interrupt,
              "close_terminal": _tool_close, "rename_terminal": _tool_rename, "send_now_terminal": _tool_send_now,
              "move_terminal": _tool_move,
              "list_projects": _tool_projects, "list_models": _tool_models, "reset_conversation": _tool_reset,
              "remember_rule": _tool_remember, "forget_rule": _tool_forget, "list_rules": _tool_rules}


_RESET_RE = re.compile(
    r"^(?:bon )?(?:(?:nouvelle|nouveau) (?:conversation|session|sujet|chat)|reset|"
    r"(?:on )?(?:recommence|repart|repars|remets?|recommence?ons) (?:a zero|de zero|du debut|a partir de zero)|"
    r"oublie (?:tout|le contexte|ce qui precede|ce qu on a dit|ca)|"
    r"efface (?:le |tout le )?contexte|remets? (?:a|le) zero|nouvelle conversation)$")


def _reset_phrase(text):
    s = re.sub(r"[^a-z0-9 ]+", " ", _deaccent(text))
    s = re.sub(r"\s+", " ", s).strip()
    return bool(_RESET_RE.match(s))


class Context:
    def __init__(self, page):
        self.page = page

    def send_json(self, obj):
        try:
            self.page.send(json.dumps(obj, ensure_ascii=False).encode(), 1)
        except Exception:
            pass

    def focus(self, tid):
        self.send_json({"type": "focus", "id": tid})


def run_tool(name, args, ctx):
    fn = TOOL_FUNCS.get(name)
    if not fn:
        return _err(f"outil inconnu : {name}")
    try:
        return fn(args if isinstance(args, dict) else {}, ctx)
    except Exception as e:
        return _err(f"erreur de l'outil {name} : {e}")


def _session_update():
    return {"type": "session.update", "session": {
        "modalities": ["text", "audio"],
        "instructions": _instructions(),
        "turn_detection": {"type": "server_vad", "threshold": 0.3, "prefix_padding_ms": 300, "silence_duration_ms": 600},
        "audio": {"input": {"format": {"type": "pcm", "sample_rate": 16000, "sample_format": "s16le", "channels": 1,
                                       "packing": "interleaved", "channel_layout": "mono"}},
                  "output": {"voice": VOICE, "format": {"type": "pcm", "sample_rate": 24000}}},
        "input_audio_transcription": {"model": "qwen3-asr-flash-realtime"},
        "tools": TOOLS,
    }}


def bridge(page):
    """Relay one voice session between the page and the realtime model."""
    if not SLOTS.acquire(blocking=False):
        try:
            page.send(json.dumps({"type": "error", "message": "Deux sessions Talk sont déjà ouvertes : réessaie dans un instant."}).encode(), 1)
            page.close()
        except Exception:
            pass
        return
    try:
        _bridge(page)
    finally:
        SLOTS.release()



def _bridge(page):
    ctx = Context(page)
    if not URL:
        ctx.send_json({"type": "error", "message": "Voix non configurée (DASH_TALK_URL manquant)."})
        page.close()
        return
    try:
        first = connect()
    except Exception as e:
        ctx.send_json({"type": "error", "message": f"Modèle vocal injoignable : {e}"})
        page.close()
        return
    conn = {"up": first}
    stop, ready = threading.Event(), threading.Event()
    state = {"responding": False, "calls": [], "last_audio": 0.0}

    def up_send(obj):
        u = conn["up"]
        if not u:
            return
        try:
            u.send(json.dumps(obj, ensure_ascii=False).encode(), 1)
        except Exception:
            pass

    def reconnect():
        """Fresh model conversation, same page call: closes the old socket and opens a new session."""
        ready.clear()
        old = conn["up"]
        conn["up"] = None
        ctx.send_json({"type": "reset"})
        try:
            if old:
                old.close()
                old.cut()
        except Exception:
            pass
        try:
            u = connect()
        except Exception as e:
            ctx.send_json({"type": "error", "message": f"Modèle vocal injoignable : {e}"})
            stop.set()
            return False
        conn["up"] = u
        return True

    def reader():
        try:
            while not stop.is_set():
                u = conn["up"]
                if not u:
                    time.sleep(0.02)
                    continue
                try:
                    op, data = u.recv()
                except Exception:
                    if stop.is_set():
                        break
                    raise
                if op == 8:
                    break
                if op != 1:
                    continue
                try:
                    ev = json.loads(data)
                except ValueError:
                    continue
                t = ev.get("type", "")
                if t == "session.created":
                    up_send(_session_update())
                elif t == "session.updated":
                    ready.set()
                    ctx.send_json({"type": "ready"})
                elif t == "error":
                    e = ev.get("error") or {}
                    msg = e.get("message") if isinstance(e, dict) else str(e)
                    ctx.send_json({"type": "error", "message": str(msg or "erreur du modèle vocal")})
                elif t == "response.audio.delta":
                    try:
                        page.send(base64.b64decode(ev.get("delta", "")), 2)
                        state["last_audio"] = time.time()
                    except Exception:
                        pass
                elif t in ("response.audio_transcript.delta", "response.text.delta"):
                    ctx.send_json({"type": "assistant_delta", "text": ev.get("delta", "")})
                elif t in ("response.audio_transcript.done", "response.text.done"):
                    ctx.send_json({"type": "assistant_done", "text": ev.get("transcript") or ev.get("text") or ""})
                elif t == "conversation.item.input_audio_transcription.delta":
                    preview = (ev.get("text") or "") + (ev.get("stash") or "")
                    ctx.send_json({"type": "user_delta", "text": preview})
                elif t == "conversation.item.input_audio_transcription.completed":
                    text = ev.get("transcript", "")
                    if _reset_phrase(text):
                        if not reconnect():
                            break
                        continue
                    ctx.send_json({"type": "user_text", "text": text})
                elif t == "input_audio_buffer.speech_started":
                    ctx.send_json({"type": "speech_started"})
                elif t == "response.created":
                    state["responding"] = True
                    state["calls"] = []
                    ctx.send_json({"type": "responding"})
                elif t == "response.function_call_arguments.done":
                    state["calls"].append(ev)
                elif t == "response.done":
                    state["responding"] = False
                    calls, state["calls"] = [c for c in state["calls"] if c], []
                    reset_now = False
                    if calls:
                        for c in calls:
                            name = c.get("name", "")
                            try:
                                args = json.loads(c.get("arguments") or "{}")
                            except ValueError:
                                args = {}
                            ctx.send_json({"type": "tool_start", "name": name, "args": args})
                            result = run_tool(name, args, ctx)
                            try:
                                summary = json.loads(result)
                            except ValueError:
                                summary = {"ok": False, "error": "résultat illisible"}
                            shown = ("failed" if not summary.get("ok") else
                                     f"{summary.get('count')} terminals" if name == "list_terminals" and "count" in summary else
                                     f"{summary.get('count')} rules" if name == "list_rules" and "count" in summary else "done")
                            ctx.send_json({"type": "tool_result", "name": name, "ok": bool(summary.get("ok")), "summary": shown})
                            if name == "reset_conversation":
                                reset_now = True
                                continue
                            up_send({"type": "conversation.item.create", "item": {
                                "type": "function_call_output", "call_id": c.get("call_id", ""), "output": result}})
                        if reset_now:
                            if not reconnect():
                                break
                            continue
                        up_send({"type": "response.create"})
                    else:
                        ctx.send_json({"type": "done"})
        except Exception as e:
            if not stop.is_set():
                ctx.send_json({"type": "error", "message": f"Session vocale interrompue : {e}"})
        finally:
            ready.set()
            stop.set()
            try:
                page.close()
            except Exception:
                pass
            u = conn.get("up")
            try:
                if u:
                    u.cut()
            except Exception:
                pass

    def client():
        try:
            while not stop.is_set():
                op, data = page.recv()
                if op == 8:
                    break
                if op == 2:
                    if not ready.is_set():
                        continue
                    for i in range(0, len(data), 3200):
                        chunk = data[i:i + 3200]
                        if chunk:
                            up_send({"type": "input_audio_buffer.append", "audio": base64.b64encode(chunk).decode("ascii")})
                elif op == 1:
                    try:
                        m = json.loads(data)
                    except ValueError:
                        continue
                    if m.get("type") == "text" and str(m.get("text") or "").strip():
                        if not ready.is_set():
                            continue
                        up_send({"type": "conversation.item.create", "item": {
                            "type": "message", "role": "user", "content": [{"type": "input_text", "text": str(m["text"])}]}})
                        up_send({"type": "response.create"})
        except Exception:
            pass
        finally:
            stop.set()
            u = conn.get("up")
            try:
                if u:
                    u.close()
            except Exception:
                pass
            try:
                if u:
                    u.cut()
            except Exception:
                pass

    threading.Thread(target=reader, daemon=True).start()
    t = threading.Thread(target=client, daemon=True)
    t.start()
    t.join()

