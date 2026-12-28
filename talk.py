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
Chaque appel Talk est une nouvelle session sans mémoire de l'échange précédent : ne fais jamais référence à un échange antérieur ; seules les règles persistantes apprises de l'utilisateur comptent. Chaque terminal a un numéro (champ number de list_terminals, 1 = premier onglet) et un nom : « le terminal 2 » désigne le numéro 2, passe ce numéro ou le nom à l'outil. Parle toujours des terminaux par leur numéro ou leur nom, jamais par leur identifiant technique t… sauf si l'utilisateur le demande.
Tu pilotes TOUS les terminaux ouverts, pas un seul. Utilise systématiquement les outils ; n'invente jamais un identifiant, un état ou un résultat.
- Pour lister les terminaux ouverts : list_terminals.
- Si l'utilisateur dit « nouvelle conversation », « oublie tout », « repars de zéro » ou équivalent : appelle reset_conversation (une nouvelle session vierge s'ouvre sans raccrocher).
- Si l'utilisateur dit « retiens que… », « à partir de maintenant… », « apprends que… » : appelle remember_rule avec une règle courte et durable (pas une tâche ponctuelle, pas un identifiant de terminal). Pour oublier une règle : forget_rule. Pour savoir ce que tu retiens : list_rules.
- Pour lire l'état et la fin de l'écran d'un terminal : read_terminal.
- Pour envoyer une instruction à un terminal existant : say_to_terminal.
- Pour ouvrir un nouveau terminal en déléguant une tâche, avec un harness et un modèle : open_terminal ; sa consigne initiale (prompt) est déjà envoyée, n'appelle pas say_to_terminal derrière. Si aucune tâche n'est demandée (juste « ouvre un terminal opencode »), laisse prompt vide : le terminal s'ouvre prêt à l'emploi, n'invente pas de consigne. Le dossier se donne par le nom simple du projet : open_terminal retrouve le chemin tout seul, même dans une phrase comme « le projet AgentDesk » ou avec une petite erreur de transcription ; si aucun projet n'est précisé, ne demande jamais lequel : ouvre dans ~/repos (folder « repos »). Ne demande jamais le chemin exact du projet à l'utilisateur ; si un outil renvoie des projets proches, réessaie directement avec le bon nom (ou appelle list_projects). Le modèle va dans le champ model, jamais dans folder : « Gemini Hydrogen Medium » se met dans model et devient l'identifiant exact tout seul ; si le modèle est approximatif, appelle list_models ; ne devine jamais un modèle. Harness possibles : opencode, claude, agy, shell.
- Pour afficher un terminal à l'écran : focus_terminal.
- Pour interrompre un terminal : interrupt_terminal, seulement si l'utilisateur le demande.
- Pour fermer un terminal : close_terminal, seulement si l'utilisateur demande explicitement de le fermer ; ne ferme jamais un terminal de toi-même. Pour fermer tous les terminaux terminés (état done) d'un projet : close_done, seulement sur demande explicite.
- Pour renommer un terminal : rename_terminal. Pour envoyer tout de suite les messages en attente d'un agent occupé : send_now_terminal. Pour déplacer un onglet en premier ou en dernier : move_terminal.
- Pour ouvrir un simple terminal shell (sans agent) : open_terminal avec harness « shell ». Pour ouvrir sur la Surface : open_terminal avec host « surface ».
- Quand un terminal attend une réponse ou une permission : answer_terminal (oui = valide le choix par défaut, non = Échap, sinon texte ou numéro) ou press_key (enter, escape, tab, up, down, left, right, y, n, 1-9, ctrl+c…). Lis d'abord read_terminal si tu doutes de la question.
- Pour lire l'historique de conversation d'un terminal : read_chat (plus riche que la fin d'écran). Pour passer un terminal en vue chat (messages) ou revenir en vue terminal : set_terminal_view avec view chat ou term.
- Pour être prévenu quand un terminal finit : watch_terminal. Les annonces vocales de fin ou d'attente arrivent seules pendant l'appel.
- Pour naviguer dans le dashboard : navigate (terminals, issues, calendar, push, loop, project, issue) ; pour chercher un ticket : find_issues.
- Si plusieurs terminaux correspondent ou si le dossier/harness est ambigu, nomme brièvement les choix et demande lequel.
Après un outil, confirme le résultat exactement tel que l'outil le renvoie (harness, modèle, dossier) ; ne prétends jamais qu'un modèle a été appliqué s'il n'a pas été passé, ni qu'un terminal est déjà ouvert sans avoir appelé list_terminals. N'annonce jamais qu'une action est faite (ouvrir, renommer, fermer, envoyer, déplacer, retenir une règle) sans avoir appelé l'outil et reçu ok : si tu dis « je retiens », appelle remember_rule dans le même tour. Ne lis jamais un identifiant de terminal à voix haute sauf s'il le demande. Les messages préfixés [Notification AgentDesk] sont des annonces système : lis-les à voix haute en une phrase, sans appeler d'outil."""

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
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal."},
            "lines": {"type": "integer", "description": "Nombre de lignes à lire, 25 par défaut."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "say_to_terminal", "description": "Envoie un message ou une instruction à un terminal agent déjà ouvert (opencode, claude, agy).",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal."},
            "message": {"type": "string", "description": "Message à envoyer, dans la langue de l'utilisateur."}},
            "required": ["terminal", "message"]}}},
    {"type": "function", "function": {
        "name": "open_terminal", "description": "Ouvre un nouveau terminal AgentDesk et lui donne une instruction initiale, avec le harness et le modèle demandés.",
        "parameters": {"type": "object", "properties": {
            "harness": {"type": "string", "enum": ["opencode", "claude", "agy", "shell"], "description": "Harness de l'agent : opencode, claude, agy (Antigravity) ou shell (terminal simple sans agent)."},
            "folder": {"type": "string", "description": "Projet ou dossier de travail : nom simple du projet (ex. agentdesk, piktechs) ; vide = ~/repos (dossier « repos ») par défaut. Le chemin est retrouvé automatiquement. Ne jamais mettre un nom de modèle ici."},
            "prompt": {"type": "string", "description": "Tâche initiale à déléguer ; vide ou absente pour ouvrir le terminal sans consigne."},
            "model": {"type": "string", "description": "Modèle pour ce harness : nom lisible (ex. « Gemini Hydrogen Medium », « deepseek-v4.1-flash ») ou identifiant exact ; le nom exact est résolu automatiquement. Vide = modèle par défaut."},
            "name": {"type": "string", "description": "Nom court de l'onglet (optionnel)."},
            "host": {"type": "string", "description": "Machine distante optionnelle : « surface » pour ouvrir sur la Surface (modèle non supporté à distance)."}},
            "required": ["harness"]}}},
    {"type": "function", "function": {
        "name": "focus_terminal", "description": "Affiche un terminal à l'écran et passe l'onglet au premier plan.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "interrupt_terminal", "description": "Interrompt l'agent qui travaille dans un terminal (touche Échap).",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "close_terminal", "description": "Ferme un terminal AgentDesk (arrête tout ce qui tourne dedans). Uniquement si l'utilisateur demande explicitement de fermer ce terminal.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "rename_terminal", "description": "Renomme l'onglet d'un terminal.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal."},
            "name": {"type": "string", "description": "Nouveau nom court de l'onglet."}},
            "required": ["terminal", "name"]}}},
    {"type": "function", "function": {
        "name": "send_now_terminal", "description": "Envoie tout de suite les messages en attente d'un terminal dont l'agent est occupé.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "move_terminal", "description": "Déplace l'onglet d'un terminal en premier ou en dernier dans la liste.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal."},
            "to": {"type": "string", "enum": ["first", "last"], "description": "Nouvelle place : first (premier) ou last (dernier)."}},
            "required": ["terminal", "to"]}}},
    {"type": "function", "function": {
        "name": "answer_terminal", "description": "Répond à un terminal qui attend une question ou une permission (quand say_to_terminal est refusé), ou lui envoie un message s'il n'attend pas. oui/yes valide le choix par défaut (Entrée), non/annule l'annule (Échap), sinon le texte ou le numéro est tapé puis Entrée.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal."},
            "answer": {"type": "string", "description": "oui, non, un numéro, ou le texte de la réponse."}},
            "required": ["terminal", "answer"]}}},
    {"type": "function", "function": {
        "name": "press_key", "description": "Envoie une touche précise à un terminal (enter, escape, tab, up, down, left, right, space, y, n, 1-9, ctrl+c, ctrl+u, backspace).",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal."},
            "key": {"type": "string", "description": "Nom ou caractère de la touche."}},
            "required": ["terminal", "key"]}}},
    {"type": "function", "function": {
        "name": "set_terminal_view", "description": "Bascule un terminal entre la vue chat (conversation en messages) et la vue terminal dans AgentDesk.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal."},
            "view": {"type": "string", "enum": ["chat", "term"], "description": "chat pour la vue conversation, term pour la vue terminal."}},
            "required": ["terminal", "view"]}}},
    {"type": "function", "function": {
        "name": "read_chat", "description": "Lit les derniers messages échangés (utilisateur et agent) d'un terminal, plus utile que la fin d'écran pour savoir où il en est.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal."},
            "limit": {"type": "integer", "description": "Nombre de messages à lire (12 par défaut, 30 max)."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "watch_terminal", "description": "Demande à être prévenu à voix haute quand ce terminal a fini. on=false pour ne plus le surveiller.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal."},
            "on": {"type": "boolean", "description": "true pour surveiller (défaut), false pour arrêter."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "navigate", "description": "Navigue dans le dashboard : terminals, issues, calendar, push, loop, project (avec project) ou issue (avec project et issue).",
        "parameters": {"type": "object", "properties": {
            "view": {"type": "string", "enum": ["terminals", "issues", "calendar", "push", "loop", "project", "issue"], "description": "Page ou vue à ouvrir."},
            "project": {"type": "string", "description": "Projet pour view=project ou view=issue."},
            "issue": {"type": "integer", "description": "Numéro du ticket pour view=issue."}},
            "required": ["view"]}}},
    {"type": "function", "function": {
        "name": "find_issues", "description": "Cherche des tickets GitHub ouverts par mots-clés ou par numéro, éventuellement dans un projet.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Mots-clés ou numéro du ticket (#508 ou 508)."},
            "project": {"type": "string", "description": "Nom du projet pour restreindre la recherche (optionnel)."}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "close_done", "description": "Ferme les terminaux sans travail en cours (état done) d'un projet, ou tous si project est vide. Uniquement sur demande explicite.",
        "parameters": {"type": "object", "properties": {
            "project": {"type": "string", "description": "Nom du projet (optionnel)."}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "list_hosts", "description": "Liste les machines distantes disponibles pour les terminaux (Surface) et les harnesses installés.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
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


_FR_NUM = {"premier": 1, "premiere": 1, "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5,
           "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "onze": 11, "douze": 12, "treize": 13,
           "quatorze": 14, "quinze": 15, "seize": 16, "dix sept": 17, "dix huit": 18, "dix neuf": 19, "vingt": 20}


def _is_repair_term(s):
    return bool(re.match(r"^(repair|réparation)\b", str(s.get("name") or "").strip(), re.I))


def _visible_terminals():
    """Terminals in the page's all-terminals order (repair terminals hidden), numbered from 1."""
    return [s for s in term.sessions() if not _is_repair_term(s)]


def _display_name(s):
    return (s.get("name") or os.path.basename(str(s.get("repo") or "").rstrip("/")) or
            s.get("agent") or s.get("kind") or "terminal")


def _number_ref(ref):
    """1-based terminal number from « 2 », « terminal 2 », « le numéro 2 », « deux »… else None."""
    x = re.sub(r"[^a-z0-9 ]+", " ", _deaccent(ref)).strip()
    x = re.sub(r"\s+", " ", x)
    if not x:
        return None
    core = [w for w in x.split() if w not in ("le", "la", "les", "l", "terminal", "terminaux", "numero", "num", "no", "n",
                                              "de", "du", "des", "mon", "ton", "son", "ce", "cet", "cette")]
    if not core:
        return None
    joined = " ".join(core)
    if len(core) == 1 and core[0].isdigit() and len(core[0]) <= 3:
        return int(core[0])
    if joined in _FR_NUM:
        return _FR_NUM[joined]
    return None


def _resolve(ref):
    """Terminal id from an id (tolerating speech recognition slips), a name, a repo or an agent name.
    Returns (id, error message)."""
    ref = str(ref or "").strip()
    if not ref:
        return "", "précise quel terminal"
    if term.TID.match(ref) and term.find(ref):
        return ref, ""
    rows = _visible_terminals()
    num = _number_ref(ref)
    if num is not None:
        if 1 <= num <= len(rows):
            return rows[num - 1]["id"], ""
        return "", f"le terminal {num} n'existe pas : {len(rows)} terminal(aux) ouvert(s)"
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
    hk = _folder_key(raw)
    if not raw or hk in ("repos", "mesrepos", "repo", "ripos", "ripoll", "ripol", "repeau", "repot", "repaux", "reposgit"):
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


_AGY_MODELS = {"at": 0.0, "rows": []}
_AGY_LOCK = threading.Lock()


def _agy_models(fresh=False):
    """Available Antigravity models: [{id, label}] from `agy models` (cached 5 minutes)."""
    with _AGY_LOCK:
        if not fresh and _AGY_MODELS["rows"] and time.time() - _AGY_MODELS["at"] < 300:
            return list(_AGY_MODELS["rows"])
    exe = shutil.which("agy") or os.path.expanduser("~/.local/bin/agy")
    rows = []
    try:
        r = subprocess.run([exe, "models"], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
        for line in r.stdout.splitlines():
            line = line.strip()
            if not line or "\t" not in line:
                continue
            mid, label = line.split("\t", 1)
            mid, label = mid.strip(), label.strip()
            if mid and re.fullmatch(r"[a-z0-9][\w.\-]*", mid):
                rows.append({"id": mid, "label": label})
    except (OSError, subprocess.SubprocessError):
        pass
    if rows:
        with _AGY_LOCK:
            _AGY_MODELS.update(at=time.time(), rows=rows)
    return rows


def _pick_model(harness, model):
    model = str(model or "").strip()
    default = DEFAULT_MODEL.get(harness, "")
    if not model:
        return default, ""
    if harness == "opencode":
        models = _opencode_models()
        if not models:
            return model, ""
        if model in models:
            return model, ""
        low = model.casefold()
        exact_base = [m for m in models if m.rsplit("/", 1)[-1].casefold() == low]
        if len(exact_base) == 1:
            return exact_base[0], ""
        hits = [m for m in models if low == m.casefold() or low in m.casefold()]
        if len(hits) == 1:
            return hits[0], ""
        if hits:
            return "", f"modèle ambigu « {model} » : " + ", ".join(hits[:8])
        return "", f"modèle inconnu « {model} »"
    if harness == "agy":
        rows = _agy_models()
        if not rows:
            return model, ""
        ids = [r["id"] for r in rows]
        if model in ids:
            return model, ""
        key = _folder_key(model)
        exact = [r for r in rows if key == _folder_key(r["id"]) or key == _folder_key(r["label"])]
        if len(exact) == 1:
            return exact[0]["id"], ""
        sub = [r for r in rows if key and (key in _folder_key(r["id"]) or key in _folder_key(r["label"]))]
        if len(sub) == 1:
            return sub[0]["id"], ""
        if len(exact) > 1 or len(sub) > 1:
            opts = exact or sub
            return "", f"modèle ambigu « {model} » : " + ", ".join(f"{r['id']} ({r['label']})" for r in opts[:8])
        return "", f"modèle agy inconnu « {model} » : " + ", ".join(f"{r['id']} ({r['label']})" for r in rows[:12])
    return model, ""


def _looks_like_model(harness, text):
    """True when the spoken text is a model name rather than a project folder."""
    t = _folder_key(text)
    if not t:
        return False
    if harness == "agy":
        for r in _agy_models():
            mid, ml = _folder_key(r["id"]), _folder_key(r["label"])
            if t == mid or t == ml or (len(t) >= 4 and (t in mid or t in ml or mid in t)):
                return True
        return any(w in t for w in ("gemini", "hydrogen", "carbon", "neon", "helium", "orchestrator", "claude"))
    if harness == "opencode":
        models = _opencode_models()
        if any(t == _folder_key(m) or (len(t) >= 4 and t in _folder_key(m)) for m in models):
            return True
        return any(w in t for w in ("deepseek", "muse", "glm", "qwen", "gpt", "claude", "gemini", "ultrafast"))
    if harness == "claude":
        return any(w in t for w in ("sonnet", "opus", "fable", "haiku", "claude"))
    return False


def _tool_list(_args, ctx):
    rows = _visible_terminals()
    out = [{"number": n, "name": _display_name(s), "repo": s.get("repo", ""),
            "agent": s.get("agent") or s.get("kind") or "shell", "state": s.get("state") or "idle",
            "ask": bool(s.get("ask")), "msg": (s.get("msg") or "")[:160], "queue": len(s.get("queue") or []),
            "id": s["id"]} for n, s in enumerate(rows, 1)]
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


def _shell_later(tid, cmd):
    def go():
        time.sleep(0.8)
        try:
            if term.find(tid):
                term._paste(tid, cmd)
                time.sleep(0.15)
                term.tmux("send-keys", "-t", "=" + tid + ":", "Enter")
        except Exception:
            pass
    threading.Thread(target=go, daemon=True).start()


def _say_when_ready(tid, text, tries=25):
    def go():
        for _ in range(tries):
            time.sleep(1)
            try:
                if not term.find(tid):
                    return
                if term.asking(tid):
                    continue
                if term.agent_running(tid):
                    if term.say(tid, text):
                        return
            except Exception:
                pass
    threading.Thread(target=go, daemon=True).start()


def _open_agy_direct(folder, prompt, name, model):
    """Antigravity terminal with the requested model, bypassing term.agy_task's fallback chain."""
    d = os.path.realpath(os.path.expanduser(folder))
    cmd = [shutil.which("agy") or os.path.expanduser("~/.local/bin/agy"), *term.bypass_args(),
           "--settings", json.dumps({"trustedWorkspaces": [d]})]
    if model:
        cmd += ["--model", model]
    cmd += ["-i", prompt]
    env = dict(os.environ)
    for k in ("TMUX", "TMUX_PANE", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        env.pop(k, None)
    tid = term.create(term.repo_of(d), d, "agy-auto" if term.BYPASS else "agy", env, cmd)
    if name:
        term.rename(tid, name)
    return tid


def _tool_open(args, ctx):
    harness = _normal_harness(args.get("harness"))
    if not harness:
        return _err("harness obligatoire : choisir opencode, claude, agy ou shell")
    folder_raw = str(args.get("folder") or "").strip()
    model_raw = str(args.get("model") or "").strip()
    if not model_raw and folder_raw and _looks_like_model(harness, folder_raw):
        model_raw, folder_raw = folder_raw, ""
    if not folder_raw:
        folder_raw = "repos"
    folder, err = _resolve_folder(folder_raw)
    if err:
        return _err(err)
    prompt = str(args.get("prompt") or "").strip()
    if not prompt and harness in ("claude", "agy"):
        prompt = "Présente-toi en une phrase puis attends mes ordres."
    if len(prompt) > 4000:
        return _err("consigne trop longue")
    model, err = _pick_model(harness, model_raw)
    if err:
        return _err(err)
    host_req = str(args.get("host") or "").strip().casefold()
    host = ""
    if host_req:
        for hid, label in term.GHOSTS.items():
            if host_req in (hid.casefold(), label.casefold()) or host_req in label.casefold():
                host = hid
                break
        if not host:
            return _err("hôte inconnu : préciser surface")
        if not term.remote_ready():
            return _err(f"{term.REMOTE_LABEL} est injoignable (en veille ou hors ligne)")
        if model:
            return _err(f"le choix du modèle n'est pas encore supporté sur {term.REMOTE_LABEL}")
        kind = {"shell": "shell", "opencode": "opencode", "claude": "claude-ask", "agy": "agy"}[harness]
        if kind not in term.remote_kinds():
            return _err(f"{harness} n'est pas installé sur {term.REMOTE_LABEL}")
        env = dict(os.environ)
        for k in ("TMUX", "TMUX_PANE", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
            env.pop(k, None)
        name = term.clean_name(str(args.get("name") or "")) if hasattr(term, "clean_name") else str(args.get("name") or "")
        try:
            tid = term.create(term.repo_of(folder), folder, kind, env, None, host=host)
            if name:
                term.rename(tid, name)
        except Exception as e:
            return _err(f"ouverture impossible : {e}")
        if prompt:
            if harness == "shell":
                _shell_later(tid, prompt)
            else:
                _say_when_ready(tid, prompt)
        try:
            term.WATCH.poke()
        except Exception:
            pass
        ctx.focus(tid)
        return _ok(id=tid, harness=harness, model="", folder=folder, name=name, host=host)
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
            if prompt:
                _shell_later(tid, prompt)
        elif harness == "opencode":
            tid = _open_opencode(folder, prompt, name, model)
        elif harness == "agy":
            tid = _open_agy_direct(folder, prompt, name, model)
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
        rows = _agy_models()
        if not rows:
            rows = [{"id": DEFAULT_MODEL.get("agy", "gemini-4-carbon-medium"), "label": "default"}]
        models = [f"{r['id']} ({r['label']})" if r.get("label") else r["id"] for r in rows
                  if not kw or kw in r["id"].casefold() or kw in _deaccent(r.get("label", "")).casefold()]
        return _ok(harness=harness, default=DEFAULT_MODEL.get(harness, ""), models=models[:80])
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


_GH = {"g": None}


def _issues():
    try:
        import github
        if _GH["g"] is None:
            _GH["g"] = github.GitHub()
        tree = _GH["g"].tree()
    except Exception:
        return []
    out = []
    try:
        for o in tree.get("owners", []):
            for r in o.get("repos", []):
                for i in r.get("issues", []) or []:
                    out.append({"repo": r.get("full") or "", "n": i.get("n"), "title": i.get("title") or "",
                                "url": i.get("url") or "", "labels": [l.get("name") for l in (i.get("labels") or []) if l.get("name")]})
    except Exception:
        pass
    return out


def _tool_find_issues(args, ctx):
    q = _deaccent(args.get("query") or "").strip()
    proj = str(args.get("project") or "").strip()
    repo = ""
    if proj:
        folder, err = _resolve_folder(proj)
        if not err:
            repo = term.repo_of(folder)
        else:
            repo = proj
    rows = _issues()
    if repo:
        rows = [i for i in rows if i["repo"].casefold() == repo.casefold() or repo.casefold() in i["repo"].casefold()]
    num = None
    m = re.fullmatch(r"#?(\d+)", q)
    if m:
        num = int(m.group(1))
        rows = [i for i in rows if i["n"] == num]
    elif q:
        words = [w for w in re.findall(r"[a-z0-9]+", q) if w not in ("le", "la", "les", "l", "issue", "ticket", "numero", "num", "de", "du", "des", "dans", "sur", "pour", "a")]
        if words:
            def score(i):
                hay = _deaccent(i["repo"] + " " + i["title"])
                return sum(1 for w in words if w in hay)
            rows = [(i, score(i)) for i in rows]
            rows = [i for i, sc in sorted(rows, key=lambda x: (-x[1], x[0]["n"])) if sc == len(words)]
    if not rows:
        return _ok(count=0, issues=[])
    rows = rows[:12]
    return _ok(count=len(rows), issues=rows)


def _tool_navigate(args, ctx):
    view = str(args.get("view") or "").strip().casefold()
    aliases = {"terminal": "terminals", "term": "terminals", "terminaux": "terminals", "tickets": "issues",
               "ticket": "issues", "agenda": "calendar", "calendrier": "calendar", "to push": "push",
               "projet": "project", "ticket": "issue"}
    view = aliases.get(view, view)
    if view in ("terminals", "issues", "calendar", "push", "loop"):
        ctx.send_json({"type": "navigate", "view": view})
        return _ok(view=view)
    if view not in ("project", "issue"):
        return _err("vue inconnue : terminals, issues, calendar, push, loop, project ou issue")
    proj = str(args.get("project") or "").strip()
    if not proj:
        return _err("précise le projet")
    folder, err = _resolve_folder(proj)
    if err:
        return _err(err)
    repo = term.repo_of(folder)
    if view == "project":
        ctx.send_json({"type": "navigate", "view": "project", "repo": repo})
        return _ok(view=view, repo=repo)
    try:
        n = int(args.get("issue"))
    except (TypeError, ValueError):
        return _err("précise le numéro du ticket")
    hit = next((i for i in _issues() if i["repo"] == repo and i["n"] == n), None)
    if not hit:
        return _err(f"ticket #{n} introuvable dans les tickets ouverts de {repo}")
    ctx.send_json({"type": "navigate", "view": "issue", "repo": repo, "n": n})
    return _ok(view=view, repo=repo, issue=n, title=hit["title"])


def _tool_close_done(args, ctx):
    proj = str(args.get("project") or "").strip()
    repo = ""
    if proj:
        folder, err = _resolve_folder(proj)
        if err:
            return _err(err)
        repo = term.repo_of(folder)
    rows = [s for s in term.sessions() if (s.get("state") == "done" and not s.get("ask")
            and (not repo or s.get("repo") == repo))]
    closed = []
    for s in rows[:30]:
        term.kill(s["id"])
        closed.append(s["id"])
    if closed:
        try:
            term.WATCH.poke()
        except Exception:
            pass
    return _ok(count=len(closed), terminals=closed)


def _tool_list_hosts(args, ctx):
    info = term.hosts_info()
    out = []
    for hid, h in info.items():
        out.append({"id": hid, "label": term.GHOSTS.get(hid, hid), "ok": bool(h.get("ok")),
                    "programs": h.get("programs") or [], "reason": h.get("reason") or ""})
    return _ok(hosts=out)


def _tool_watch(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    on = args.get("on", True)
    if isinstance(on, str):
        on = on.strip().casefold() not in ("false", "non", "no", "0", "off")
    if on:
        ctx.watches.add(tid)
    else:
        ctx.watches.discard(tid)
    return _ok(terminal=tid, watching=bool(on))


def _tool_set_view(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    if not term.find(tid):
        return _err("terminal introuvable")
    v = _deaccent(args.get("view") or "").strip()
    aliases = {"chat": "chat", "conversation": "chat", "messages": "chat", "vue chat": "chat", "message": "chat",
               "terminal": "term", "term": "term", "console": "term", "shell": "term", "commande": "term"}
    v = aliases.get(v, v)
    if v not in ("chat", "term"):
        return _err("vue invalide : chat ou term")
    ctx.send_json({"type": "view", "id": tid, "view": v})
    return _ok(terminal=tid, view=v)


def _tool_chat(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    s = term.find(tid)
    if not s:
        return _err("terminal introuvable")
    try:
        n = int(args.get("limit") or 12)
    except (TypeError, ValueError):
        n = 12
    n = max(1, min(n, 30))
    try:
        d = term.chat_read(tid)
    except Exception as e:
        return _err(f"lecture du chat impossible : {e}")
    msgs = []
    for it in d.get("items") or []:
        role = it.get("role")
        text = str(it.get("text") or "").strip()
        if role in ("user", "assistant") and text:
            msgs.append({"role": role, "text": text[:800]})
        elif role == "tool" and it.get("summary"):
            msgs.append({"role": "tool", "text": str(it.get("summary"))[:120]})
    msgs = msgs[-n:]
    return _ok(terminal=tid, agent=d.get("agent") or s.get("agent") or s.get("kind"), count=len(msgs), messages=msgs)


_KEYMAP = {"enter": "Enter", "return": "Enter", "escape": "Escape", "esc": "Escape", "tab": "Tab", "up": "Up",
           "down": "Down", "left": "Left", "right": "Right", "space": "Space", "backspace": "BSpace",
           "bs": "BSpace", "ctrl+c": "C-c", "ctrl c": "C-c", "control c": "C-c", "ctrl+u": "C-u",
           "ctrl+u": "C-u", "ctrl u": "C-u", "ctrl+d": "C-d", "ctrl+l": "C-l"}


def _key_name(k):
    x = str(k or "").strip().casefold()
    if x in _KEYMAP:
        return _KEYMAP[x]
    if len(x) == 1 and (x.isdigit() or x.isalpha()):
        return x
    return ""


def _tool_press_key(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    if not term.find(tid):
        return _err("terminal introuvable")
    k = _key_name(args.get("key"))
    if not k:
        return _err("touche inconnue : utiliser enter, escape, tab, up, down, left, right, y, n, 1-9, ctrl+c, ctrl+u, backspace")
    term.tmux("send-keys", "-t", "=" + tid + ":", k)
    try:
        term.WATCH.poke()
    except Exception:
        pass
    return _ok(terminal=tid, key=k)


def _tool_answer(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    if not term.find(tid):
        return _err("terminal introuvable")
    answer = re.sub(r"\s+", " ", str(args.get("answer") or "").strip())
    if not answer:
        return _err("réponse vide")
    if len(answer) > 500:
        return _err("réponse trop longue")
    if not term.asking(tid):
        if not term.agent_running(tid):
            return _err(f"aucun agent actif dans {tid}")
        if term.say(tid, answer):
            try:
                term.WATCH.poke()
            except Exception:
                pass
            return _ok(terminal=tid, sent=answer)
        return _err(f"l'envoi dans {tid} a été refusé")
    low = re.sub(r"[^a-z ]+", " ", _deaccent(answer)).strip()
    yes = {"oui", "yes", "y", "ok", "d accord", "autorise", "autoriser", "accepte", "accepter", "valide", "valider",
           "allow", "approve", "confirme", "confirmer", "go", "vas y"}
    no = {"non", "no", "n", "refuse", "refuser", "refus", "annule", "annuler", "deny", "cancel", "stop", "arrete"}
    if low in yes:
        term.tmux("send-keys", "-t", "=" + tid + ":", "Enter")
        action, keys = "yes", ["Enter"]
    elif low in no:
        term.tmux("send-keys", "-t", "=" + tid + ":", "Escape")
        action, keys = "no", ["Escape"]
    else:
        term._paste(tid, answer)
        time.sleep(0.15)
        term.tmux("send-keys", "-t", "=" + tid + ":", "Enter")
        action, keys = "text", ["Enter"]
    try:
        term.WATCH.poke()
    except Exception:
        pass
    return _ok(terminal=tid, answered=action, keys=keys)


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
              "move_terminal": _tool_move, "answer_terminal": _tool_answer, "press_key": _tool_press_key,
              "read_chat": _tool_chat, "set_terminal_view": _tool_set_view, "watch_terminal": _tool_watch, "navigate": _tool_navigate,
              "find_issues": _tool_find_issues, "close_done": _tool_close_done, "list_hosts": _tool_list_hosts,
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
        self.watches = set()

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



_JOURNAL_LOCK = threading.Lock()


def _journal_write(entry):
    try:
        p = config.path("DASH_TALK_JOURNAL", "talk-journal.jsonl")
        d = os.path.dirname(os.path.abspath(p))
        if d:
            os.makedirs(d, exist_ok=True)
        with _JOURNAL_LOCK, open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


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
    state = {"responding": False, "calls": [], "last_audio": 0.0, "last_audio_in": 0.0, "notices": [],
             "notice_lock": threading.Lock()}
    journal = {"at": time.time(), "events": []}

    def journal_add(kind, **kw):
        if len(journal["events"]) < 200:
            journal["events"].append({"t": round(time.time() - journal["at"], 2), "type": kind, **kw})

    def up_send(obj):
        u = conn["up"]
        if not u:
            return
        try:
            u.send(json.dumps(obj, ensure_ascii=False).encode(), 1)
        except Exception:
            pass

    def flush_notices():
        if not ready.is_set() or state["responding"] or not conn["up"]:
            return
        if time.time() - state["last_audio_in"] < 1.2:
            return
        with state["notice_lock"]:
            if not state["notices"]:
                return
            txt = state["notices"].pop(0)
        state["responding"] = True
        up_send({"type": "conversation.item.create", "item": {
            "type": "message", "role": "user",
            "content": [{"type": "input_text", "text": "[Notification AgentDesk] " + txt + " Annonce-le à voix haute en une phrase courte, sans appeler d'outil."}]}})
        up_send({"type": "response.create"})

    def queue_notice(text):
        ctx.send_json({"type": "notice", "text": text})
        with state["notice_lock"]:
            state["notices"].append(text)
        flush_notices()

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
                    flush_notices()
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
                    done_text = ev.get("transcript") or ev.get("text") or ""
                    ctx.send_json({"type": "assistant_done", "text": done_text})
                    if done_text:
                        journal_add("assistant", text=done_text[:1000])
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
                    if text:
                        journal_add("user", text=text[:1000])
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
                            journal_add("tool", name=name, args=args)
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
                        state["responding"] = True
                        up_send({"type": "response.create"})
                    else:
                        ctx.send_json({"type": "done"})
                        flush_notices()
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
            _journal_write({"start": journal["at"], "end": time.time(), "events": journal["events"]})

    def watcher():
        prev = None
        while not stop.is_set():
            if not ready.is_set():
                prev = None
                time.sleep(0.4)
                continue
            try:
                rows = term.sessions()
            except Exception:
                rows = []
            cur = {}
            for s in rows:
                tid = s.get("id")
                if not tid:
                    continue
                st = s.get("state") or "idle"
                ask = bool(s.get("ask"))
                label = s.get("name") or os.path.basename(str(s.get("repo", ""))) or s.get("agent") or s.get("kind") or tid
                cur[tid] = (st, ask, label, str(s.get("msg") or ""))
            if prev is not None:
                for tid, (st, ask, label, msg) in cur.items():
                    p = prev.get(tid)
                    if ask and not (p and p[1]):
                        queue_notice(f"Le terminal {label} attend une réponse" + (f" : {msg[:140]}" if msg else "."))
                    elif st == "done" and p and p[0] == "busy":
                        if not ctx.watches or tid in ctx.watches:
                            queue_notice(f"Le terminal {label} a terminé.")
                    elif st == "wait" and p and p[0] != "wait" and not ask:
                        if not ctx.watches or tid in ctx.watches:
                            queue_notice(f"Le terminal {label} est en attente.")
                flush_notices()
            prev = cur
            time.sleep(2)

    def client():
        try:
            while not stop.is_set():
                op, data = page.recv()
                if op == 8:
                    break
                if op == 2:
                    state["last_audio_in"] = time.time()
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
    threading.Thread(target=watcher, daemon=True).start()
    t = threading.Thread(target=client, daemon=True)
    t.start()
    t.join()
