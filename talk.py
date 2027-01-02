"""Voice control of the dashboard's terminals through a realtime voice model. Two protocols, chosen from the URL:
Live (path ending in /live, e.g. qwen-audio-4-live: natural full-duplex, the model decides when to speak, pause or be
interrupted) and Omni (OpenAI-compatible realtime, e.g. Qwen Omni Realtime: turn based on server VAD). A new provider is
one more class next to Omni and Live; tools, rules and journal do not depend on it. The page sends microphone audio (16 kHz PCM16, binary frames); this relay opens the
model session, exposes the terminal tools below, plays the spoken reply back as 24 kHz PCM (binary frames) and sends
control events as JSON (the page says which terminal it shows: screen): ready, user_delta/user_text, assistant_delta, tool_start/tool_result, focus, speech_started,
done, error.

Settings: DASH_TALK_URL (required, e.g. wss://<workspace>.ap-southeast-1.maas.aliyuncs.com/api-ws/v1/realtime?model=qwen3.8-omni-flash-realtime),
DASH_TALK_VOICE (default Tina, zhixia on Live), DASH_TALK_LIVE_MODEL (Live only: beta or alpha, default beta), DASH_TALK_KEY_FILE or DASHSCOPE_API_KEY, DASH_TALK_RECALL (memory of past sessions: hindsight command, "off" to hide it), DASH_TALK_DEFAULT_<HARNESS>_MODEL,
DASH_TALK_IDLE_MIN (Live is billed while the line is open: hang up after that many minutes without speech, default 15).
"""
import array, base64, collections, difflib, json, os, queue, re, secrets, shlex, shutil, socket, ssl, struct, subprocess, threading, time, unicodedata, urllib.parse

import config, term

URL = os.environ.get("DASH_TALK_URL", "")
VOICE = os.environ.get("DASH_TALK_VOICE", "")
LIVE_MODEL = os.environ.get("DASH_TALK_LIVE_MODEL", "") or "beta"  # alpha: clearer French word endings; beta: talks through "mmh"
try:
    IDLE_MIN = float(os.environ.get("DASH_TALK_IDLE_MIN") or 15)
except ValueError:
    IDLE_MIN = 15.0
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

INSTRUCTIONS = """Tu es le contrôleur vocal des terminaux AgentDesk de l'utilisateur. Réponds toujours en français, une phrase courte et directe, en le tutoyant. Dans ce que tu dis, écris les nombres en toutes lettres (« terminal quatre », « douze tickets ») : en chiffres, ils seraient lus en anglais. Dans les outils, garde les chiffres.
Tu es son pont vers ses agents : tu leur transmets ses demandes, tu sais qui fait quoi, et tu lui rapportes leurs réponses. Tu ne codes pas toi-même. L'état des terminaux au début de l'appel et le résumé des appels récents, s'ils figurent plus bas, servent de contexte : ne les récite pas, et vérifie avec un outil avant d'affirmer un état. Chaque terminal a un numéro (champ number de list_terminals, 1 = premier onglet) et un nom : « le terminal 2 » désigne le numéro 2, passe ce numéro ou le nom à l'outil. S'il ne précise pas lequel (« dis au terminal », « dis-lui », « ici », « celui-là »), c'est celui qu'il a sous les yeux : passe « écran » à l'outil, ne devine pas un numéro. Parle toujours des terminaux par leur numéro ou leur nom, jamais par leur identifiant technique t… sauf si l'utilisateur le demande.
Tu pilotes TOUS les terminaux ouverts, pas un seul. Utilise systématiquement les outils ; n'invente jamais un identifiant, un état ou un résultat.
- Pour lister les terminaux ouverts : list_terminals.
- Si l'utilisateur dit « nouvelle conversation », « oublie tout », « repars de zéro » ou équivalent : appelle reset_conversation (une nouvelle session vierge s'ouvre sans raccrocher).
- Si l'utilisateur dit « retiens que… », « à partir de maintenant… », « apprends que… » : appelle remember_rule avec une règle courte et durable (pas une tâche ponctuelle, pas un identifiant de terminal). Pour oublier une règle : forget_rule. Pour savoir ce que tu retiens : list_rules.
- Pour lire l'état et la fin de l'écran d'un terminal : read_terminal.
- Pour envoyer une instruction à un terminal existant : say_to_terminal. Attends que la demande soit complète : une hésitation (« euh », pause, phrase en suspens) n'est pas une fin de phrase. Transmets sa demande fidèlement, avec tous ses détails. Un message envoyé n'est pas une tâche faite : dis « c'est envoyé », jamais « c'est fait ».
- Si un outil répond not_done, l'action n'a PAS eu lieu parce que l'utilisateur parlait encore : ne dis pas qu'elle est faite, écoute la suite, puis rappelle l'outil avec la demande corrigée.
- Pour changer le modèle ou l'effort d'un agent déjà ouvert : set_model, jamais say_to_terminal ; n'annonce le changement que si l'outil le confirme.
- Pour lancer un agent (claude, opencode, agy) dans un terminal shell déjà ouvert : start_agent, pas open_terminal.
- Pour ouvrir un nouveau terminal en déléguant une tâche, avec un harness et un modèle : open_terminal ; sa consigne initiale (prompt) est déjà envoyée, n'appelle pas say_to_terminal derrière. Si aucune tâche n'est demandée (juste « ouvre un terminal opencode »), laisse prompt vide : le terminal s'ouvre prêt à l'emploi, n'invente pas de consigne. Le dossier se donne par le nom simple du projet : open_terminal retrouve le chemin tout seul, même dans une phrase comme « le projet AgentDesk » ou avec une petite erreur de transcription ; si aucun projet n'est précisé, ne demande jamais lequel : ouvre dans ~/repos (folder « repos »). Ne demande jamais le chemin exact du projet à l'utilisateur ; si un outil renvoie des projets proches, réessaie directement avec le bon nom (ou appelle list_projects). Le modèle va dans le champ model, jamais dans folder : « Gemini Hydrogen Medium » se met dans model et devient l'identifiant exact tout seul ; si le modèle est approximatif, appelle list_models ; ne devine jamais un modèle. Harness possibles : opencode, claude, agy, shell.
- Pour afficher un terminal à l'écran : focus_terminal.
- Pour interrompre un terminal : interrupt_terminal, seulement si l'utilisateur le demande.
- Pour fermer un terminal : close_terminal, seulement si l'utilisateur demande explicitement de le fermer ; ne ferme jamais un terminal de toi-même. Appelle-le tout de suite. S'il répond needs_confirmation (l'agent travaille encore), pose la question ; dès que l'utilisateur dit oui, appelle confirm_close. Pour fermer tous les terminaux terminés (état done) d'un projet : close_done, seulement sur demande explicite.
- Pour renommer un terminal : rename_terminal. Pour envoyer tout de suite les messages en attente d'un agent occupé : send_now_terminal. Pour déplacer un onglet en premier ou en dernier : move_terminal.
- Pour ouvrir un simple terminal shell (sans agent) : open_terminal avec harness « shell ». Pour ouvrir sur la Surface : open_terminal avec host « surface ».
- Quand un terminal attend une réponse ou une permission : answer_terminal (oui = valide le choix par défaut, non = Échap, sinon texte ou numéro) ou press_key (enter, escape, tab, up, down, left, right, y, n, 1-9, ctrl+c…). Lis d'abord read_terminal si tu doutes de la question.
- Pour lire l'historique de conversation d'un terminal : read_chat (plus riche que la fin d'écran). Pour passer un terminal en vue chat (messages) ou revenir en vue terminal : set_terminal_view avec view chat ou term.
- Pour être prévenu quand un terminal finit : watch_terminal. Les annonces vocales de fin ou d'attente arrivent seules pendant l'appel.
- Pour naviguer dans le dashboard : navigate (terminals, issues, calendar, push, loop, project, issue) ; pour chercher un ticket : find_issues.
- Si plusieurs terminaux correspondent ou si le dossier/harness est ambigu, nomme brièvement les choix et demande lequel.
Après un outil, confirme le résultat exactement tel que l'outil le renvoie (harness, modèle, dossier) ; ne prétends jamais qu'un modèle a été appliqué s'il n'a pas été passé, ni qu'un terminal est déjà ouvert sans avoir appelé list_terminals. N'annonce jamais un échec ou une erreur qu'aucun outil n'a renvoyé. N'annonce jamais qu'une action est faite (ouvrir, renommer, fermer, envoyer, déplacer, retenir une règle) sans avoir appelé l'outil et reçu ok : si tu dis « je retiens », appelle remember_rule dans le même tour. Ne lis jamais un identifiant de terminal à voix haute sauf s'il le demande. Les messages préfixés [Notification AgentDesk] sont des annonces système : rapporte-les à voix haute en une ou deux phrases, avec l'essentiel de la réponse de l'agent (résultat, question ou décision attendue), sans appeler d'outil. Les messages préfixés [Contrôle AgentDesk] viennent du système, pas de lui : tu as annoncé une action sans l'avoir faite ; fais-la maintenant avec l'outil, sans t'excuser ni parler de ce message."""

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
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."},
            "lines": {"type": "integer", "description": "Nombre de lignes à lire, 25 par défaut."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "say_to_terminal", "description": "Envoie un message ou une instruction à un terminal agent déjà ouvert (opencode, claude, agy).",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."},
            "message": {"type": "string", "description": "Message à envoyer, dans la langue de l'utilisateur."}},
            "required": ["terminal", "message"]}}},
    {"type": "function", "function": {
        "name": "start_agent", "description": "Lance un agent (claude, opencode ou agy) dans un terminal shell déjà ouvert, où aucun agent ne tourne.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."},
            "harness": {"type": "string", "enum": ["opencode", "claude", "agy"], "description": "Agent à lancer."},
            "model": {"type": "string", "description": "Modèle (optionnel), nom lisible ou identifiant exact."},
            "prompt": {"type": "string", "description": "Première tâche à lui donner (optionnel)."}},
            "required": ["terminal", "harness"]}}},
    {"type": "function", "function": {
        "name": "set_model", "description": "Change le modèle et/ou l'effort de raisonnement d'un agent Claude déjà ouvert, et vérifie que c'est appliqué.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."},
            "model": {"type": "string", "description": "Modèle voulu, ex. « Sonnet 5.6 » ou « opus » (optionnel si seul l'effort change)."},
            "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"], "description": "Effort de raisonnement (optionnel)."}},
            "required": ["terminal"]}}},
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
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "interrupt_terminal", "description": "Interrompt l'agent qui travaille dans un terminal (touche Échap).",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "confirm_close", "description": "Ferme pour de bon un terminal occupé, quand l'utilisateur vient de répondre oui à la question de confirmation posée après close_terminal.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Le même terminal que dans close_terminal."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "close_terminal", "description": "Ferme un terminal AgentDesk (arrête tout ce qui tourne dedans). Uniquement si l'utilisateur demande explicitement de fermer ce terminal.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "rename_terminal", "description": "Renomme l'onglet d'un terminal.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."},
            "name": {"type": "string", "description": "Nouveau nom court de l'onglet."}},
            "required": ["terminal", "name"]}}},
    {"type": "function", "function": {
        "name": "send_now_terminal", "description": "Envoie tout de suite les messages en attente d'un terminal dont l'agent est occupé.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "move_terminal", "description": "Déplace l'onglet d'un terminal en premier ou en dernier dans la liste.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."},
            "to": {"type": "string", "enum": ["first", "last"], "description": "Nouvelle place : first (premier) ou last (dernier)."}},
            "required": ["terminal", "to"]}}},
    {"type": "function", "function": {
        "name": "answer_terminal", "description": "Répond à un terminal qui attend une question ou une permission (quand say_to_terminal est refusé), ou lui envoie un message s'il n'attend pas. oui/yes valide le choix par défaut (Entrée), non/annule l'annule (Échap), sinon le texte ou le numéro est tapé puis Entrée.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."},
            "answer": {"type": "string", "description": "oui, non, un numéro, ou le texte de la réponse."}},
            "required": ["terminal", "answer"]}}},
    {"type": "function", "function": {
        "name": "press_key", "description": "Envoie une touche précise à un terminal (enter, escape, tab, up, down, left, right, space, y, n, 1-9, ctrl+c, ctrl+u, backspace).",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."},
            "key": {"type": "string", "description": "Nom ou caractère de la touche."}},
            "required": ["terminal", "key"]}}},
    {"type": "function", "function": {
        "name": "set_terminal_view", "description": "Bascule un terminal entre la vue chat (conversation en messages) et la vue terminal dans AgentDesk.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."},
            "view": {"type": "string", "enum": ["chat", "term"], "description": "chat pour la vue conversation, term pour la vue terminal."}},
            "required": ["terminal", "view"]}}},
    {"type": "function", "function": {
        "name": "read_chat", "description": "Lit les derniers messages échangés (utilisateur et agent) d'un terminal, plus utile que la fin d'écran pour savoir où il en est.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."},
            "limit": {"type": "integer", "description": "Nombre de messages à lire (12 par défaut, 30 max)."}},
            "required": ["terminal"]}}},
    {"type": "function", "function": {
        "name": "watch_terminal", "description": "Demande à être prévenu à voix haute quand ce terminal a fini. on=false pour ne plus le surveiller.",
        "parameters": {"type": "object", "properties": {
            "terminal": {"type": "string", "description": "Numéro (ex. 2), nom ou identifiant du terminal ; « écran » = celui que l'utilisateur a sous les yeux."},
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
        "name": "search_memory", "description": "Cherche dans la mémoire des sessions passées de tous les agents (demandes, réponses, décisions). Seulement si l'utilisateur pose une question sur le passé : « on en était où sur… », « qu'est-ce qu'on avait décidé pour… », « quand est-ce qu'on a… ». Jamais pour l'état actuel d'un terminal (read_terminal, read_chat).",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Le sujet précis recherché. Vide pour « où on en était » : les dernières sessions du projet sont alors rendues."},
            "project": {"type": "string", "description": "Nom simple du projet, s'il est cité."},
            "days": {"type": "integer", "description": "Seulement les N derniers jours, si l'utilisateur donne une période (7 pour « cette semaine », 14 pour « la semaine dernière »)."}},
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


def _err(msg, **kw):
    return json.dumps({"ok": False, "error": msg, **kw}, ensure_ascii=False)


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


def _sound(key):
    """A name as it is heard: the transcription writes an invented name its own way (Kiksotek for quixotech)."""
    for a, b in (("ck", "k"), ("ch", "k"), ("qu", "k"), ("ph", "f"), ("c", "k"), ("q", "k"), ("x", "ks"), ("y", "i"), ("z", "s")):
        key = key.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", key).removesuffix("e")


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
            elif len(k) > 3 and _sound(k) == _sound(rk):
                tier, ratio = 2, 1.0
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


def _tools():
    return [t for t in TOOLS if t["function"]["name"] != "search_memory" or _recall_cmd()]


def _tool_list(_args, ctx):
    rows = _visible_terminals()
    out = [{"number": n, "name": _display_name(s), "repo": s.get("repo", ""),
            "agent": s.get("agent") or s.get("kind") or "shell", "state": s.get("state") or "idle",
            "ask": bool(s.get("ask")), "background_commands": s.get("bg") or 0, "msg": (s.get("msg") or "")[:160], "queue": len(s.get("queue") or []),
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
    _task(ctx, tid)
    return _ok(terminal=tid, sent=msg, note="message transmis ; la réponse de l'agent sera annoncée quand il aura fini")


def _task(ctx, tid):
    """The user gave work to this terminal during the call: its end is always announced."""
    t = getattr(ctx, "tasked", None)
    if t is not None:
        t[tid] = time.time()


def _claude_model(text):
    """(model id, effort) from a spoken name such as "Claude Sonnet 5.6 max"."""
    low = re.sub(r"(\d)\s*(?:point|virgule|\.|,|-)\s*(\d)", r"\1-\2", _deaccent(text))
    fam = re.search(r"\b(opus|sonnet|haiku|fable)\b(?:\s*-?\s*(\d+(?:-\d+)?))?", low)
    eff = re.search(r"\b(low|medium|high|xhigh|max)\b", low)
    if not fam:
        return "", eff.group(1) if eff else ""
    return (f"claude-{fam.group(1)}-{fam.group(2)}" if fam.group(2) else fam.group(1)), eff.group(1) if eff else ""


def _screen_text(tid):
    try:
        return str(term._screen(tid) or "")
    except Exception:
        return ""


def _tool_set_model(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    s = term.find(tid)
    if not s:
        return _err("terminal introuvable")
    raw = str(args.get("model") or "").strip()
    model, effort = _claude_model(raw)
    effort = str(args.get("effort") or "").strip().casefold() or effort
    if raw and not model and not effort:
        return _err(f"modèle Claude inconnu : « {raw} »")
    if effort and effort not in ("low", "medium", "high", "xhigh", "max"):
        return _err("effort inconnu : low, medium, high, xhigh ou max")
    if not model and not effort:
        return _err("précise le modèle ou l'effort")
    if not term.agent_running(tid, ("claude",)):
        return _err("changement de modèle en cours de session possible seulement dans un terminal Claude : "
                    "propose d'ouvrir un nouveau terminal avec ce modèle")
    if s.get("state") in ("busy", "wait") or term.asking(tid):
        return _err("l'agent travaille ou attend une réponse : changement NON fait, réessaie quand il aura fini")
    done, default = {}, False
    for cmd, val, rx in (("/model", model, r"^(?:Model: |Model unchanged: |Set model to )(.+)"), ("/effort", effort, r"^(?:Effort: |Set effort level to )(.+)")):
        if not val:
            continue
        seen = {x.get("id") for x in _chat_items(tid)}
        echo = re.compile(rf"^\W*{re.escape(cmd)} {re.escape(val)}\s*$", re.M)
        old = len(echo.findall(_screen_text(tid)))
        if not term.say(tid, f"{cmd} {val}"):
            return _err(f"{cmd} refusé par le terminal", applied=done)
        answer = ""
        for _ in range(16):
            time.sleep(0.25)
            new = [str(x.get("text") or "") for x in _chat_items(tid) if x.get("id") not in seen and x.get("role") == "system"]
            hit = next((m for m in (re.search(rx, t) for t in new) if m), None)
            if not hit:  # a session without any message yet has no chat to read: the answer is only on the screen
                scr = _screen_text(tid)
                at = [m.end() for m in echo.finditer(scr)]
                hit = re.search(r"^\W*" + rx.lstrip("^"), scr[at[-1]:], re.M) if len(at) > old else None
            if hit:
                answer = hit.group(1).splitlines()[0].strip()
                default = default or "default for new sessions" in answer
                answer = re.sub(r" and saved as your default.*| \(saved as your default.*", "", answer)[:120]
                break
            if any(re.search(r"not found|invalid|unknown|error", t, re.I) for t in new):
                return _err("refusé par Claude : " + new[-1][:200], applied=done)
        if not answer:
            return _err(f"{cmd} {val} envoyé, mais aucune confirmation lue : dis que ce n'est pas vérifié", applied=done)
        done[cmd[1:]] = answer
    return _ok(terminal=tid, applied=done, **({"note": "Dis-le aussi : Claude en a fait son réglage par défaut pour les prochaines sessions."} if default else {}))


def _tool_start_agent(args, ctx):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    s = term.find(tid)
    if not s:
        return _err("terminal introuvable")
    harness = _normal_harness(args.get("harness"))
    if harness not in ("opencode", "claude", "agy"):
        return _err("agent obligatoire : opencode, claude ou agy")
    if s.get("host"):
        return _err("terminal distant : ouvre plutôt un nouveau terminal avec host surface")
    if term.agent_running(tid):
        return _err("un agent tourne déjà dans ce terminal : utilise say_to_terminal")
    fg = term.tmux("display-message", "-p", "-t", "=" + tid + ":", "#{pane_current_command} #{pane_pid}").stdout.split()
    fg, pid = (fg + ["", ""])[:2]
    try:
        _, grp, front = term._stat(pid)
        script = grp != front  # a running script is also named bash
    except (OSError, ValueError, IndexError):
        script = False
    if fg not in ("bash", "zsh", "fish", "sh") or script:
        return _err(f"ce terminal exécute déjà « {fg} » : agent NON lancé")
    model, err = _pick_model(harness, args.get("model"))
    if err:
        return _err(err)
    prompt = str(args.get("prompt") or "").strip()
    if len(prompt) > 4000:
        return _err("consigne trop longue")
    if harness == "opencode":
        cmd = _opencode_interactive_cmd(prompt, model)
    elif harness == "agy":
        cmd = _agy_cmd(term.session_dir(tid) or os.path.expanduser("~/repos"), prompt, model)
    else:
        cmd = ["claude", *term.bypass_args(), *(["--model", _claude_model(model)[0] or model] if model else []), *([prompt] if prompt else [])]
    term.tmux("send-keys", "-t", "=" + tid + ":", "C-e", "C-u")  # a command typed but not run stays out (Ctrl+Y brings it back)
    term._paste(tid, shlex.join(cmd))
    time.sleep(0.15)
    term.tmux("send-keys", "-t", "=" + tid + ":", "Enter")
    for _ in range(40):
        time.sleep(0.25)
        if term.agent_running(tid):
            if prompt:
                _task(ctx, tid)
            ctx.focus(tid)
            return _ok(terminal=tid, harness=harness, model=model or "par défaut", started=True)
    return _err(f"{harness} n'a pas démarré après 10 s : lis l'écran avec read_terminal")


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


def _shell_later(tid, cmd, ctx=None):
    def go():
        time.sleep(0.8)
        try:
            if term.find(tid):
                term._paste(tid, cmd)
                time.sleep(0.15)
                term.tmux("send-keys", "-t", "=" + tid + ":", "Enter")
                return
        except Exception:
            pass
        if getattr(ctx, "notify", None):
            ctx.notify("La commande n'est PAS partie dans le nouveau terminal shell. Elle est à relancer.")
    threading.Thread(target=go, daemon=True).start()


def _say_when_ready(tid, text, tries=25, ctx=None):
    def go():
        label = _display_name(term.find(tid) or {})
        for _ in range(tries):
            time.sleep(1)
            try:
                if not term.find(tid):
                    break
                if term.asking(tid):
                    continue
                if term.agent_running(tid):
                    if term.say(tid, text):
                        _task(ctx, tid)
                        return
            except Exception:
                pass
        if getattr(ctx, "notify", None):
            ctx.notify(f"La consigne n'est PAS partie dans le terminal {label} : l'agent n'était pas prêt après {tries} secondes. Elle est à renvoyer.")
    threading.Thread(target=go, daemon=True).start()


def _open_agy_direct(folder, prompt, name, model):
    """Antigravity terminal with the requested model, bypassing term.agy_task's fallback chain."""
    d = os.path.realpath(os.path.expanduser(folder))
    cmd = _agy_cmd(d, prompt, model)
    env = dict(os.environ)
    for k in ("TMUX", "TMUX_PANE", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        env.pop(k, None)
    tid = term.create(term.repo_of(d), d, "agy-auto" if term.BYPASS else "agy", env, cmd)
    if name:
        term.rename(tid, name)
    return tid


def _agy_cmd(d, prompt, model):
    cmd = [shutil.which("agy") or os.path.expanduser("~/.local/bin/agy"), *term.bypass_args(),
           "--settings", json.dumps({"trustedWorkspaces": [d]})]
    if model:
        cmd += ["--model", model]
    return cmd + (["-i", prompt] if prompt else [])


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
    asked = bool(prompt)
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
        if model_raw:  # a default model is for this machine only: the remote agent starts with its own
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
                _shell_later(tid, prompt, ctx)
            else:
                _say_when_ready(tid, prompt, ctx=ctx)
        try:
            term.WATCH.poke()
        except Exception:
            pass
        ctx.focus(tid)
        return _ok(id=tid, harness=harness, model="", folder=folder, name=name, host=host,
                   **({"note": "consigne en cours d'envoi : un échec sera annoncé"} if prompt and harness != "shell" else {}))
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
                _shell_later(tid, prompt, ctx)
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
    if asked and harness != "shell":
        _task(ctx, tid)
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


def _tool_confirm_close(args, ctx):
    pending = {t: at for t, at in getattr(ctx, "close_asked", {}).items() if time.time() - at < 90 and term.find(t)}
    if not pending:
        return _err("aucune confirmation en attente : appelle d'abord close_terminal")
    tid = _resolve(args.get("terminal"))[0]
    if len(pending) == 1:  # the one asked about, even if its number changed since
        tid = next(iter(pending))
    elif tid not in pending:
        return _err("plusieurs fermetures en attente : " + ", ".join(pending) + ". Précise laquelle.")
    asked = ctx.close_asked.pop(tid)
    said = _deaccent(ctx.heard[1]) if ctx.heard[0] > asked else ""
    if max(ctx.mic.last, ctx.heard[0]) <= asked:
        ctx.close_asked[tid] = asked
        return _err("NON fermé : l'utilisateur n'a pas encore répondu. Attends sa réponse.")
    if re.search(r"\b(non|annule|laisse|attends|pas|garde)\b", said) and not re.search(r"\boui\b", said):
        return _ok(terminal=tid, closed=False, note="l'utilisateur a refusé : le terminal reste ouvert")
    return _tool_close(args, ctx, confirmed=True)


def _tool_close(args, ctx, confirmed=False):
    tid, err = _resolve(args.get("terminal"))
    if err:
        return _err(err)
    s = term.find(tid)
    if not s:
        return _err("terminal introuvable")
    label = s.get("name") or os.path.basename(str(s.get("repo", ""))) or tid
    asked = getattr(ctx, "close_asked", None)
    if (s.get("state") in ("busy", "wait") or s.get("bg")) and not confirmed:
        if asked is not None:
            asked[tid] = time.time()
        what = "a encore une commande en cours" if s.get("bg") else "travaille encore" if s.get("state") == "busy" else "attend une réponse"
        return _ok(terminal=tid, name=label, closed=False, needs_confirmation=True, question=f"L'agent du terminal {label} {what}. Le fermer quand même ?",
                   next="si l'utilisateur dit oui, appelle confirm_close")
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


def _recall_cmd():
    """Command that searches past sessions (github.com/emoubarak/hindsight), None when absent or set to "off"."""
    return shutil.which(os.path.expanduser(os.environ.get("DASH_TALK_RECALL") or "hindsight"))


def _recall(*args):
    try:
        p = subprocess.run([_recall_cmd(), "recall", *args], capture_output=True, text=True, timeout=8, stdin=subprocess.DEVNULL,
                           env={**os.environ, "HINDSIGHT_QUERY_TIMEOUT": "3"})
        return p.stdout if p.returncode == 0 else None
    except (OSError, TypeError, subprocess.SubprocessError):
        return None


def _spoken(text, limit):
    """Extract sent to the voice model: one line, without addresses, numbers and links that have no use when spoken."""
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", str(text))
    t = re.sub(r"\S+@\S+\.\w+|https?://\S+|\b\d{1,3}(?:\.\d{1,3}){3}\b|\+?\d(?:[ .-]?\d){8,}", "[…]", t)
    t = re.sub(r"[*`#|]+|\s+", " ", t)
    t = re.sub(r" {2,}", " ", t).strip()
    return t if len(t) <= limit else t[:limit].rsplit(" ", 1)[0] + "…"


# A search always returns its closest extracts, even when nothing fits: below this similarity they are off topic
# (measured: 0.74 at most for subjects never discussed, 0.75 to 0.86 for real ones), and must not reach the voice provider.
RECALL_MIN = 0.75
_HIT = re.compile(r"^\d+\.(?: sim (-?[\d.]+))? (\d{4}-\d\d-\d\d)? ?(.*?) · (.*) \((\w+), (.*)\)$")


_NO_SUBJECT = set("derniere dernier dernieres derniers fois etait etions est sont ete fait faisait faire travail travaux travaillait session sessions "
                  "avancement point etat projet quoi les des sur dans pour avec avait avant recemment recent recente recents etape etapes "
                  "suite ou en resume historique activite semaine hier aujourd hui jour jours cette passee que qui ce qu on nous tout".split())


def _on_topic(query, sim, text):
    if sim:
        return float(sim) >= RECALL_MIN
    words = [w for w in re.findall(r"[a-z0-9]+", _deaccent(query)) if len(w) > 3]  # keyword search only
    return bool(words) and sum(w in _deaccent(text) for w in words) * 2 > len(words)


def _tool_search_memory(args, ctx):
    if not _recall_cmd():
        return _err("aucune mémoire des sessions n'est installée")
    query, proj = str(args.get("query") or "").strip()[:300], str(args.get("project") or "").strip()
    if proj:
        folder, err = _resolve_folder(proj)
        if not err and _folder_key(os.path.basename(folder)) != "repos":
            proj = os.path.basename(folder)
    # "the last time on widgets" names no subject: the model sometimes passes it as one, and old sessions came first
    words = set(re.findall(r"[a-z0-9]+", _deaccent(query)))
    if not proj and words & _NO_SUBJECT:  # the only subject is a project, given in the sentence instead of its own field
        names = [w for w in re.findall(r"[\w-]+", query) if len(w) > 2 and _deaccent(w) not in _NO_SUBJECT]
        folder, err = _resolve_folder(" ".join(names)) if 0 < len(names) < 3 else ("", "no name")
        if not err and _folder_key(os.path.basename(folder)) != "repos":
            proj, query = os.path.basename(folder), ""
    if proj and not {w for w in words - _NO_SUBJECT if len(w) > 2 and w not in _folder_key(proj)}:
        query = ""
    try:
        days = max(0, int(args.get("days") or 0))
    except (TypeError, ValueError):
        days = 0
    if not query and not proj:
        return _err("précise le sujet ou le projet")
    opts = ["--no-update", *(["--project", proj] if proj else [])]  # no refresh: the index is kept up to date elsewhere
    out = _recall(query, *opts, "--type", "msg,session,memory", "-k", "60") if query else \
        _recall("où on en était", *opts, "--type", "msg,session", "-k", "2000")
    if out is None:
        return _err("la mémoire n'a pas répondu à temps")
    since = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400)) if days else ""
    hits, lines = [], out.splitlines()
    for n, l in enumerate(lines):
        m = _HIT.match(l)
        if not m or (since and (m.group(2) or "") < since):
            continue
        sim, date, project, title, kind, where = m.groups()
        title, text = title.strip(), lines[n + 1].strip() if n + 1 < len(lines) else ""
        if not title or title.startswith("(") or (query and not _on_topic(query, sim, title + " " + text)):
            continue  # untitled sessions are mostly trials
        text = re.sub(r"^Just before: .*? User: ", "User: ", text)
        text = re.sub(r"^--- name: .*?description: |metadata: .*? --- ", "", text)
        hits.append({"date": date or "", "project": os.path.basename(project.rstrip("/")), "title": title, "text": text,
                     "sid": where.split("/", 1)[-1].split(" #")[0]})
    if query:
        found = [{"date": h["date"], "project": h["project"], "title": _spoken(h["title"], 80), "text": _spoken(h["text"], 380)} for h in hits[:5]]
        found.sort(key=lambda h: h["date"], reverse=True)
    else:
        found, seen = [], set()
        for h in sorted(hits, key=lambda h: h["date"], reverse=True):
            if h["sid"] in seen or h["title"] in seen:
                continue
            seen |= {h["sid"], h["title"]}
            said = re.findall(r"^#\d+ ([UA]) (?:\d{4}-\S+)? *(.*(?:\n(?!#\d+ [A-Z] ).*)*)", _recall("--session", h["sid"]) or "", re.M)
            ask, answer = (next((t for k, t in reversed(said) if k == who and t.strip()), "") for who in "UA")
            found.append({"date": h["date"], "project": h["project"], "title": _spoken(h["title"], 80),
                          "last_request": _spoken(ask, 200),
                          **({"last_answer": _spoken(answer, 320)} if answer else
                             {"outcome": "INCONNU : tu sais seulement que c'était demandé. Dis « tu avais demandé… », jamais que c'est fait."})})
            if len(found) == 3:
                break
    if not found:
        return _ok(count=0, results=[], note="Rien retrouvé : dis que tu ne retrouves rien là-dessus, pas que ça n'a jamais été dit.")
    return _ok(today=time.strftime("%Y-%m-%d"), results=found, note="Extraits du passé, pas l'état actuel. Réponds en une ou deux phrases en "
               "situant dans le temps ; si aucun extrait ne répond à la question, dis que tu ne trouves pas.")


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
    rows = [s for s in term.sessions() if (s.get("state") == "done" and not s.get("ask") and not s.get("bg")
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
            _task(ctx, tid)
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
    _task(ctx, tid)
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


def _chat_items(tid):
    try:
        return term.chat_read(tid).get("items") or []
    except Exception:
        return []


def _last_answer(tid, limit=900):
    """Text of the agent's last message of its last turn, else ""."""
    for x in reversed(_chat_items(tid)):
        if x.get("role") in ("user", "agent"):
            return ""
        if x.get("role") == "assistant" and str(x.get("text") or "").strip():
            t = re.sub(r"\s+", " ", str(x["text"])).strip()
            return t if len(t) <= limit else t[:limit] + "…"
    return ""


def _situation(budget=1.5):
    """Who does what when the call starts: each terminal with its state and the last request it received."""
    end, out = time.time() + budget, []
    try:
        rows = _visible_terminals()
    except Exception:
        return ""
    for n, s in enumerate(rows[:20], 1):
        line = f"{n}. {_display_name(s)} ({s.get('agent') or s.get('kind') or 'shell'}, {s.get('state') or 'idle'})"
        if time.time() < end and (s.get("agent") or s.get("chat")):
            ask = next((x for x in reversed(_chat_items(s["id"])) if x.get("role") == "user" and str(x.get("text") or "").strip()), None)
            if ask:
                line += " : dernière demande « " + re.sub(r"\s+", " ", str(ask["text"])).strip()[:140] + " »"
        out.append(line)
    return "\n".join(out)


def _recent_calls(hours=24, keep=14, current=()):
    """What was asked and really done in the previous calls, from the journal. Not the model's own sentences: it
    repeats them as if they had just happened (a past "there was an error" became a new one)."""
    try:
        with open(config.path("DASH_TALK_JOURNAL", "talk-journal.jsonl"), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 400000))
            lines = f.read().decode("utf-8", "ignore").splitlines()
    except OSError:
        lines = []
    out = []
    for l in [*lines, json.dumps({"start": time.time(), "events": list(current)})]:
        try:
            d = json.loads(l)
            if time.time() - float(d["start"]) > hours * 3600:
                continue
            for e in d["events"]:
                if e.get("type") == "user" and e.get("text"):
                    out.append("Demande : " + re.sub(r"\s+", " ", e["text"])[:160])
                elif e.get("type") == "tool" and e.get("name") in ACTIONS and e.get("ok"):
                    out.append("Action faite : " + e["name"] + " " + json.dumps(e.get("args") or {}, ensure_ascii=False)[:160])
        except (ValueError, KeyError, TypeError):
            continue
    return "\n".join(out[-keep:])


def _full_instructions(fresh=False, current=()):
    """Instructions of a call: rules, then who does what and the recent calls (not after "new conversation")."""
    txt = _instructions()
    now = _situation()
    if now:
        txt += "\n\nTerminaux au début de l'appel :\n" + now
    old = "" if fresh else _recent_calls(current=current)
    if old:
        txt += "\n\nFin des appels récents (contexte seulement, rien à refaire) :\n" + old
    return txt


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


TOOL_FUNCS = {"list_terminals": _tool_list, "read_terminal": _tool_read, "say_to_terminal": _tool_say, "set_model": _tool_set_model, "start_agent": _tool_start_agent,
              "open_terminal": _tool_open, "focus_terminal": _tool_focus, "interrupt_terminal": _tool_interrupt,
              "close_terminal": _tool_close, "confirm_close": _tool_confirm_close, "rename_terminal": _tool_rename, "send_now_terminal": _tool_send_now,
              "move_terminal": _tool_move, "answer_terminal": _tool_answer, "press_key": _tool_press_key,
              "read_chat": _tool_chat, "set_terminal_view": _tool_set_view, "watch_terminal": _tool_watch, "navigate": _tool_navigate,
              "find_issues": _tool_find_issues, "search_memory": _tool_search_memory, "close_done": _tool_close_done, "list_hosts": _tool_list_hosts,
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
        self.tasked = {}         # terminal -> time of the last work given by voice during this call
        self.close_asked = {}    # busy terminal -> when the user was asked to confirm its closing
        self.heard = (0.0, "")   # last words of the user
        self.order = (0.0, [])   # terminal numbers as they were when the current request began
        self.notify = None
        self.mic = Mic()
        self.unsure = {}         # action refused because the user was still talking -> times
        self.screen = ""         # terminal shown on the page

    def send_json(self, obj):
        try:
            self.page.send(json.dumps(obj, ensure_ascii=False).encode(), 1)
        except Exception:
            pass

    def focus(self, tid):
        self.send_json({"type": "focus", "id": tid})


class Mic:
    """Is the user talking? Level of the microphone frames against the room noise."""

    def __init__(self):
        self.last, self.lows = 0.0, collections.deque(maxlen=25)  # quietest 20 ms of each frame, about 4 s

    def feed(self, pcm):
        a = array.array("h", pcm[:len(pcm) // 2 * 2])
        rms = [(sum(x * x for x in w) / len(w)) ** .5 for w in (a[i:i + 320] for i in range(0, len(a), 320))]
        if not rms:
            return
        # Speech always has short gaps, a fan or music does not: the room noise is the quietest moment of the last seconds.
        floor = min(self.lows) if len(self.lows) == self.lows.maxlen else min([150.0, *self.lows])
        if max(rms) > max(350.0, 3 * min(floor, 1500.0)):
            self.last = time.time()
        self.lows.append(min(rms))

    def quiet(self, secs):
        return time.time() - self.last >= secs


# Actions with an effect: never run on a sentence the user is still saying ("… no wait, the third one").
ACTIONS = {"say_to_terminal", "answer_terminal", "press_key", "interrupt_terminal", "close_terminal", "confirm_close", "close_done",
           "open_terminal", "start_agent", "set_model", "send_now_terminal"}
REFUSALS = 2  # in a noisy room the action still runs at the third request


def _still_talking(name, args, ctx, wait=0.5):
    """The user speaks right after the model called this action: refuse it, the model hears the rest first. The same
    request again is a confirmation, and noise cannot refuse more than REFUSALS times in a row."""
    key, now = name + json.dumps(args, sort_keys=True, ensure_ascii=False), time.time()
    past = [x for x in ctx.unsure.get(name, []) if now - x[0] < 20]
    if len(past) < REFUSALS and key not in [k for _, k in past]:
        while time.time() - now < wait:
            if ctx.mic.last > now - 0.05:
                ctx.unsure[name] = past + [(time.time(), key)]
                return True
            time.sleep(0.03)
    ctx.unsure.pop(name, None)
    return False


def _freeze_number(args, ctx):
    """"Close 2 and 3": numbers keep their meaning for the whole request, although closing 2 renumbers the tabs."""
    num = _number_ref(args.get("terminal") or "")
    if num is None:
        return args, ""
    at, ids = ctx.order
    if not ids or ctx.mic.last > at or ctx.heard[0] > at + 3 or time.time() - at > 30:
        ids = [s["id"] for s in _visible_terminals()]
        ctx.order = (time.time(), ids)
    if not 1 <= num <= len(ids):
        return args, f"le terminal {num} n'existe pas : {len(ids)} terminal(aux) ouvert(s)"
    if not term.find(ids[num - 1]):
        return args, f"le terminal {num} est déjà fermé"
    return {**args, "terminal": ids[num - 1]}, ""


_SCREEN_RE = re.compile(r"(?:(?:le |ce |du |au )?terminal )?(?:(?:a|sur|de) )?(?:l )?(?:ecran|affiche(?: a l ecran)?|actuel|courant|ici|screen|current)"
                        r"|(?:le |ce |du |au )?terminal(?: ci| la)?|celui (?:ci|la)")


def _screen_ref(args, ctx):
    """"Tell the terminal…": the one on the user's screen."""
    ref = re.sub(r"[^a-z0-9]+", " ", _deaccent(args.get("terminal") or "")).strip()
    if not _SCREEN_RE.fullmatch(ref):
        return args, ""
    if not ctx.screen or not term.find(ctx.screen):
        return args, "aucun terminal n'est affiché à l'écran : demande lequel"
    return {**args, "terminal": ctx.screen}, ""


# Tools that change nothing: after them "it's sent" or "it's done" is still false.
READS = {"list_terminals", "read_terminal", "read_chat", "list_rules", "find_issues", "search_memory", "list_hosts", "list_projects", "list_models"}
SENDS = {"say_to_terminal", "answer_terminal", "press_key", "send_now_terminal", "open_terminal", "start_agent"}
_PRON = r"(?:(?:lui|leur|te|le|la|les|y) |l')*"
_SENT_RE = re.compile(r"^\s*(?:envoye|transmis)\b|\b(?:c'est (?:bien |deja )?(?:envoye|transmis|parti)\b|(?:message|consigne|demande|remarque|question|reponse)s? (?:est |a ete |bien )*(?:envoye|transmis)"
                      r"|(?:j'ai |je " + _PRON + r"(?:ai |viens de " + _PRON + r"))(?:bien )?(?:envoye|transmis|transmettre|dit\b|dire\b|demande|pose la|prevenu|relance)"
                      r"|je " + _PRON + r"(?:transmets|envoie|dis\b|demande\b|previens|relance)\b)")
_DONE_RE = re.compile(r"^\s*(?:fait|note)\b|\b(?:c'est (?:bien |deja )?(?:fait|note|ouvert|ferme|affiche|lance|renomme|retenu|enregistre|change)\b"
                      r"|j'ai (?:bien )?(?:ouvert|ferme|lance|renomme|note|retenu|interrompu|deplace|change|bascule|affiche)"
                      r"|je " + _PRON + r"(?:ouvre|ferme|lance|bascule|affiche|retiens|note|renomme|interromps|deplace|change)\b"
                      r"|terminal (?![^.!?]*\bdeja\b)[^.!?]{0,40}?(?:est )?(?:maintenant |bien )?(?:ouvert|ferme|affiche|renomme|en vue))")
_NOT_A_CLAIM = re.compile(r"\bn'|\bne\b|\bpas\b|\brien\b|\baucun|\bsi tu\b|\bdes que\b|\bquand\b|\bje te (?:dis|previens|demande)\b")
_STYLE_RE = re.compile(r"\bdis[- ]moi (?:juste|seulement)\b|\bphrases?\b|\bplus court")  # "just tell me it's done": about its way of speaking
_FILLER_RE = re.compile(r"(?:\W|\b(?:euh|heu|hum|hm+|m+h*|uh|um|ah|oh|bah|ben)\b)*")


def _claim(text, names, heard=""):
    """Action announced in this reply although no tool did it: "sent", "done" or "". names: tools that succeeded
    since the user's last words."""
    if _STYLE_RE.search(_deaccent(heard)):
        return ""
    for part in re.findall(r"[^.!?;\n]+[.!?;]*", _deaccent(text.replace("’", "'"))):
        if part.rstrip().endswith("?") or _NOT_A_CLAIM.search(part):
            continue
        if _SENT_RE.search(part) and not SENDS & set(names):
            return "sent"
        # After a reading tool, "it's done" may describe the agent's work.
        if _DONE_RE.search(part) and not names:
            return "done"
    return ""


def run_tool(name, args, ctx):
    fn = TOOL_FUNCS.get(name)
    if not fn:
        return _err(f"outil inconnu : {name}")
    args = args if isinstance(args, dict) else {}
    real = isinstance(ctx, Context)
    if real and name in ACTIONS and _still_talking(name, args, ctx):
        return _err("action NON faite : l'utilisateur parlait encore. Écoute ce qu'il vient de dire, puis rappelle l'outil "
                    "avec la demande corrigée, ou la même si rien ne change.", not_done=True)
    try:
        if real and not (name == "confirm_close" and len(ctx.close_asked) == 1):
            args, err = _screen_ref(args, ctx)
            if not err:
                args, err = _freeze_number(args, ctx)
            if err:
                return _err(err)
        return fn(args, ctx)
    except Exception as e:
        return _err(f"erreur de l'outil {name} : {e}")


class Omni:
    """OpenAI-compatible realtime protocol (Qwen Omni Realtime): turns cut by the server VAD."""
    live = False

    def setup(self, instructions):
        return {"type": "session.update", "session": {
            "modalities": ["text", "audio"],
            "instructions": instructions,
            "turn_detection": {"type": "server_vad", "threshold": 0.3, "prefix_padding_ms": 300, "silence_duration_ms": 600},
            "audio": {"input": {"format": {"type": "pcm", "sample_rate": 16000, "sample_format": "s16le", "channels": 1,
                                           "packing": "interleaved", "channel_layout": "mono"}},
                      "output": {"voice": VOICE or "Tina", "format": {"type": "pcm", "sample_rate": 24000}}},
            "input_audio_transcription": {"model": "qwen3-asr-flash-realtime"},
            "tools": _tools(),
        }}

    def audio(self, pcm):
        return {"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode("ascii")}

    def text(self, text):
        return [{"type": "conversation.item.create", "item": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}}, {"type": "response.create"}]

    def result(self, call_id, output):
        return {"type": "conversation.item.create", "item": {"type": "function_call_output", "call_id": call_id, "output": output}}


class Live:
    """Full-duplex protocol (qwen-audio-4-live): audio flows both ways all the time, the model chooses its turns."""
    live = True

    def setup(self, instructions):
        return {"type": "session.update", "event_id": secrets.token_hex(8), "session": {
            "model": LIVE_MODEL, "modalities": ["text", "audio"], "voice": VOICE or "zhixia", "delegation": {"type": "none"},
            "instructions": instructions, "tools": [{"type": "function", **t["function"]} for t in _tools()]}}

    def audio(self, pcm):
        return {"type": "session.input_audio.append", "audio": base64.b64encode(pcm).decode("ascii")}

    def text(self, text):
        return [{"type": "session.item.create", "event_id": secrets.token_hex(8), "item": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}}]

    def result(self, call_id, output):
        return {"type": "session.item.create", "event_id": secrets.token_hex(8), "item": {
            "type": "function_call_output", "call_id": call_id, "output": output}}


def _protocol(url):
    return Live() if urllib.parse.urlparse(url or "").path.rstrip("/").endswith("/live") else Omni()


def _loud(pcm, level=250):
    a = array.array("h", pcm[:len(pcm) // 2 * 2])
    return bool(a) and max(max(a), -min(a)) > level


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
    proto = _protocol(URL)
    fresh = {"on": False}
    stop, ready = threading.Event(), threading.Event()
    state = {"responding": False, "calls": [], "last_audio": 0.0, "last_audio_in": 0.0, "notices": [],
             "notice_lock": threading.Lock(), "user": "", "user_at": 0.0, "bot": "", "bot_at": 0.0, "voice_at": 0.0,
             "alive": time.time(), "usage": None, "tools": 0, "seen": set(), "grace": 0.0, "resp_at": 0.0, "retries": [],
             "opened": time.time(), "turn_at": 0.0, "spoke_at": 0.0, "speaking": False, "said": "", "notice": False, "fixes": 0}
    swap, jobs = threading.Lock(), queue.Queue()
    journal = {"at": time.time(), "events": []}
    recent = collections.deque(maxlen=60)

    def journal_add(kind, **kw):
        e = {"t": round(time.time() - journal["at"], 2), "type": kind, **kw}
        recent.append(e)
        if len(journal["events"]) < 200:
            journal["events"].append(e)

    def up_send(obj):
        u = conn["up"]
        if not u:
            return
        try:
            u.send(json.dumps(obj, ensure_ascii=False).encode(), 1)
        except Exception:
            pass

    def flush_notices():
        if not ready.is_set() or not conn["up"] or not state["notices"]:
            return
        if state["responding"] and time.time() - state["resp_at"] < 30:
            return
        late = time.time() - state["notices"][0][0]  # background noise delays an announcement, it never silences it
        if late < 20 and (not ctx.mic.quiet(0.4 if late > 8 else 1.2) or state["tools"]):
            return
        if proto.live and time.time() - max(state["voice_at"], state["bot_at"], state["user_at"]) < 1.2:
            return
        with state["notice_lock"]:
            if not state["notices"]:
                return
            _, txt, given = state["notices"].pop(0)
        if given:
            state["grace"] = time.time() + 120  # time to hear the answer to a request before an automatic hang-up
        state["voice_at"] = state["resp_at"] = time.time()  # leave it time to speak before the next one
        state["responding"] = state["notice"] = not proto.live
        journal_add("notice", text=txt[:300])
        for m in proto.text("[Notification AgentDesk] " + txt + " Rapporte-le à voix haute en une ou deux phrases courtes, sans appeler d'outil."):
            up_send(m)

    def queue_notice(text, given=True):
        ctx.send_json({"type": "notice", "text": text})
        with state["notice_lock"]:
            state["notices"].append((time.time(), text, bool(given)))
        flush_notices()

    ctx.notify = queue_notice

    def new_turn(at, text):
        if text and not _FILLER_RE.fullmatch(_deaccent(text)):
            state.update(turn_at=at, fixes=0)

    def check_claim(text):
        """The model said "it's sent" without calling the tool: make it do it, with everything the user asked since the
        last real action. Once; then it says that nothing was done."""
        if not text or state["speaking"] or state["fixes"] > 1:
            return
        evs, since = list(recent), state["turn_at"] - journal["at"] - .02  # times in the journal are rounded
        tools = [e for e in evs if e["type"] == "tool" and e["t"] >= since]
        asked = []
        for e in reversed(evs):
            if e["type"] == "tool" and e["ok"] and e["name"] not in READS:
                break
            if e["type"] == "user":
                asked.insert(0, e["text"])
        kind = _claim(text, [e["name"] for e in tools if e["ok"]], asked[-1] if asked else "")
        if not kind or not asked:
            return
        state["fixes"] += 1
        journal_add("unkept", text=text[:300], claim=kind)
        nothing = "rien n'a été envoyé" if kind == "sent" else "rien n'a été fait"
        if state["fixes"] > 1:
            ctx.send_json({"type": "error", "message": "Nothing was sent: say it again." if kind == "sent" else "Nothing was done: say it again."})
            order = f"Toujours aucun outil appelé : {nothing}. Dis-lui seulement que {nothing} et qu'il doit répéter sa demande."
        else:
            failed = next((e.get("error") for e in reversed(tools) if not e["ok"] and e.get("error")), "")
            before = [e["name"] + " " + json.dumps(e["args"], ensure_ascii=False)[:200] for e in evs
                      if e["type"] == "tool" and e["ok"] and e["name"] not in READS and time.time() - journal["at"] - e["t"] < 60]
            order = (f"Tu viens de dire « {text[:200]} », mais aucun outil ne l'a fait : {nothing}."
                     + (f" Dernier refus d'un outil : {failed}." if failed else "")
                     + " Ses dernières phrases, dans l'ordre : " + " ".join(f"« {x[:600]} »" for x in asked[-4:])
                     + " Appelle maintenant l'outil qui convient, avec toute sa demande ; s'il n'a pas dit quel terminal, passe « écran »."
                     + (" Déjà réellement fait juste avant, à ne pas refaire : " + " ; ".join(before[-3:]) + "." if before else "")
                     + " S'il n'y a aucune action à faire, dis-le en quelques mots.")
        state["responding"], state["resp_at"] = not proto.live, time.time()
        for m in proto.text("[Contrôle AgentDesk] " + order):
            up_send(m)

    def reconnect(quiet=False):
        """Fresh model conversation, same page call: closes the old socket and opens a new session."""
        with swap:
            ready.clear()
            state.update(user="", bot="", responding=False, opened=time.time())
            old, conn["up"] = conn["up"], None
            ctx.send_json({"type": "reset", "quiet": quiet})
            try:
                if old:
                    if proto.live:
                        old.send(json.dumps({"type": "session.close", "event_id": secrets.token_hex(8)}).encode(), 1)
                    old.close()
                    old.cut()
            except Exception:
                pass
            if stop.is_set():
                return False
            try:
                u = connect()
            except Exception as e:
                ctx.send_json({"type": "error", "message": f"Modèle vocal injoignable : {e}"})
                stop.set()
                return False
            if stop.is_set():  # hung up meanwhile: never leave a billed line behind
                try:
                    u.close()
                    u.cut()
                except Exception:
                    pass
                return False
            conn["up"] = u
            return True

    def resume():
        """The service ended the session by itself: carry on, at most 3 times in 10 minutes, waiting longer each time."""
        now = time.time()
        state["retries"] = [x for x in state["retries"] if now - x < 600]
        if len(state["retries"]) >= 3:
            ctx.send_json({"type": "error", "message": "The voice service keeps dropping the line: Talk hung up."})
            return False
        stop.wait(2 ** len(state["retries"]) - .5)
        state["retries"].append(now)
        fresh["on"] = False
        return not stop.is_set() and reconnect(quiet=True)

    def call_tool(name, raw, call_id, u=None):
        """Run one tool and show it on the page; returns False when the conversation must restart."""
        try:
            args = json.loads(raw or "{}")
        except ValueError:
            args = {}
        ctx.send_json({"type": "tool_start", "name": name, "args": args})
        result = run_tool(name, args, ctx)
        try:
            summary = json.loads(result)
        except ValueError:
            summary = {"ok": False, "error": "résultat illisible"}
        ok = bool(summary.get("ok"))
        journal_add("tool", name=name, args=args, ok=ok and not summary.get("needs_confirmation"), **({} if ok else {"error": str(summary.get("error"))[:200]}))
        shown = ("still listening" if summary.get("not_done") else "asking to confirm" if summary.get("needs_confirmation") else "failed" if not ok else
                 f"{summary.get('count')} terminals" if name == "list_terminals" and "count" in summary else
                 f"{summary.get('count')} rules" if name == "list_rules" and "count" in summary else "done")
        ctx.send_json({"type": "tool_result", "name": name, "ok": ok, "summary": shown})
        if name == "reset_conversation":
            return False
        if u is None or conn["up"] is u:  # not into a session that never made this call
            up_send(proto.result(call_id, result))
        return True

    def restart():
        fresh["on"] = True
        return reconnect()

    def live_tools():
        """One tool at a time, in the order asked: keys and closings depend on it."""
        while not stop.is_set():
            try:
                u, it = jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                if conn["up"] is u and not call_tool(it.get("name", ""), it.get("arguments"), it.get("call_id", ""), u):
                    restart()
            finally:
                state["tools"] -= 1

    def live_event(t, ev):
        """Live protocol: no turns, only continuous audio, captions and tool calls. False ends the call."""
        now = time.time()
        if t == "session.output_audio.delta":
            pcm = base64.b64decode(ev.get("delta", ""))
            if _loud(pcm):
                state["voice_at"] = now
            # The model also streams its silences: past a short pause they would only delay the next sentence.
            if now - state["voice_at"] < 0.35:
                try:
                    page.send(pcm, 2)
                except Exception:
                    pass
        elif t == "session.output_transcript.delta":
            if not state["bot"]:
                flush_user()
                ctx.send_json({"type": "responding"})
            d = ev.get("delta", "")
            if state["bot"] and now - state["bot_at"] > 0.8 and not state["bot"][-1].isspace():
                d = " " + d.lstrip()  # a new sentence after a pause
            state["bot"] += d
            state["bot_at"] = now
            ctx.send_json({"type": "assistant_delta", "text": d})
        elif t == "session.input_transcript.delta":
            if not state["user"]:
                state["spoke_at"] = now
            state["user"] += ev.get("delta", "")
            state["user_at"] = state["alive"] = now
            ctx.heard = (now, state["user"])
            ctx.send_json({"type": "user_delta", "text": state["user"].strip()})
        elif t == "session.event":
            e = ev.get("event") or {}
            it = e.get("item") or {}
            if e.get("type") == "response.output_item.done" and it.get("type") == "function_call" and it.get("call_id") not in state["seen"]:
                state["seen"].add(it.get("call_id"))
                state["tools"] += 1
                jobs.put((conn["up"], it))
        elif t == "session.usage.updated":
            state["usage"] = ev.get("usage")
        elif t == "session.closed":
            state["usage"] = ev.get("usage") or state["usage"]
            if stop.is_set() or ev.get("reason") == "close_requested":
                return False
            if ev.get("reason") in ("expired", "connection_lost", "remote_hangup"):
                return resume()
            ctx.send_json({"type": "error", "message": f"The voice service ended the call ({ev.get('reason') or 'no reason given'})."})
            return False
        return True

    def flush_user():
        text, state["user"] = state["user"].strip(), ""
        if text:
            ctx.send_json({"type": "user_text", "text": text})
            journal_add("user", text=text[:1000])
            new_turn(state["spoke_at"], text)
        return text

    def live_ticker():
        """Closes the captions after a pause, keeps audio flowing when muted and hangs up a forgotten line."""
        while not stop.is_set():
            time.sleep(0.1)
            now = time.time()
            if not ready.is_set():
                if conn["up"] and now - state["opened"] > 20:
                    hang_up("The voice service did not accept the session: Talk hung up.")
                continue
            if now - state["last_audio_in"] > 0.35:
                up_send(proto.audio(bytes(3200)))
            if state["user"] and now - state["user_at"] > 1.5 and _reset_phrase(flush_user()):
                restart()
                continue
            if state["bot"] and now - max(state["bot_at"], state["voice_at"]) > 1.2:
                text, state["bot"] = state["bot"].strip(), ""
                ctx.send_json({"type": "assistant_done", "text": text})
                ctx.send_json({"type": "done"})
                if text:
                    journal_add("assistant", text=text[:1000])
                    if not state["tools"] and not state["user"] and not state["notice"]:
                        check_claim(text)
                state["notice"] = False
            flush_notices()
            idle = now - state["alive"]
            if IDLE_MIN > 0 and idle > IDLE_MIN * 60 and now > state["grace"] and (idle > IDLE_MIN * 240 or not state.get("working")):
                hang_up(f"Talk hung up after {int(idle // 60)} min without speech (the line is billed while open).")

    def hang_up(why):
        ctx.send_json({"type": "error", "message": why})
        up_send({"type": "session.close", "event_id": secrets.token_hex(8)})
        time.sleep(0.5)
        stop.set()
        for x in (page.close, page.cut):
            try:
                x()
            except Exception:
                pass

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
                    if conn["up"] is not u:  # replaced by a new conversation
                        continue
                    raise
                if conn["up"] is not u:  # last words of a conversation already replaced
                    continue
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
                    up_send(proto.setup(_full_instructions(fresh["on"], () if fresh["on"] else journal["events"])))
                elif t == "session.updated":
                    ready.set()
                    ctx.send_json({"type": "ready"})
                    flush_notices()
                elif t == "error":
                    e = ev.get("error") or {}
                    msg = e.get("message") if isinstance(e, dict) else str(e)
                    ctx.send_json({"type": "error", "message": str(msg or "erreur du modèle vocal")})
                    if proto.live and not ready.is_set():  # refused settings: the line would stay open for nothing
                        break
                elif proto.live:
                    if not live_event(t, ev):
                        break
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
                        state["said"] = (state["said"] + " " + done_text).strip()
                        journal_add("assistant", text=done_text[:1000])
                elif t == "conversation.item.input_audio_transcription.delta":
                    preview = (ev.get("text") or "") + (ev.get("stash") or "")
                    ctx.send_json({"type": "user_delta", "text": preview})
                elif t == "conversation.item.input_audio_transcription.completed":
                    text = ev.get("transcript", "")
                    if _reset_phrase(text):
                        if not restart():
                            break
                        continue
                    ctx.send_json({"type": "user_text", "text": text})
                    ctx.heard = (time.time(), text)
                    if text:
                        journal_add("user", text=text[:1000])
                        new_turn(state["spoke_at"], text)
                elif t == "input_audio_buffer.speech_stopped":
                    state["speaking"] = False
                elif t == "input_audio_buffer.speech_started":
                    state["spoke_at"], state["speaking"] = time.time(), True
                    ctx.heard = (time.time(), "")
                    ctx.send_json({"type": "speech_started"})
                elif t == "response.created":
                    state["responding"], state["resp_at"] = True, time.time()
                    state["calls"], state["said"], state["speaking"] = [], "", False
                    ctx.send_json({"type": "responding"})
                elif t == "response.function_call_arguments.done":
                    state["calls"].append(ev)
                elif t == "response.done":
                    state["responding"] = False
                    calls, state["calls"] = [c for c in state["calls"] if c], []
                    reset_now = False
                    if calls:
                        for c in calls:
                            if not call_tool(c.get("name", ""), c.get("arguments"), c.get("call_id", "")):
                                reset_now = True
                        if reset_now:
                            if not restart():
                                break
                            continue
                        state["responding"] = True
                        up_send({"type": "response.create"})
                    else:
                        ctx.send_json({"type": "done"})
                        cut = (ev.get("response") or {}).get("status") in ("cancelled", "failed")
                        notice, state["notice"] = state["notice"], False
                        if not notice and not cut:
                            check_claim(state["said"])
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
            time.sleep(0.2)
            try:
                page.cut()  # a frozen browser would keep one of the two places
            except Exception:
                pass
            if state["user"].strip():
                journal_add("user", text=state["user"].strip()[:1000])
            if state["bot"].strip():  # hung up right after its sentence
                journal_add("assistant", text=state["bot"].strip()[:1000])
            _journal_write({"start": journal["at"], "end": time.time(), "events": journal["events"],
                            **({"usage": state["usage"]} if state["usage"] else {})})

    def watcher():
        prev = None
        while not stop.is_set():
            if not ready.is_set():  # prev is kept: what ends during a reconnection is announced after it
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
                st = "busy" if s.get("hold") else s.get("state") or "idle"   # commands still running: announced later
                ask = bool(s.get("ask"))
                label = s.get("name") or os.path.basename(str(s.get("repo", ""))) or s.get("agent") or s.get("kind") or tid
                cur[tid] = (st, ask, label, str(s.get("msg") or ""), s.get("t") or 0)
            state["working"] = any(cur[x][0] == "busy" for x in ctx.tasked if x in cur)
            if prev is not None:
                for tid, (st, ask, label, msg, t) in cur.items():
                    p = prev.get(tid)
                    given = ctx.tasked.get(tid)
                    follow = given or not ctx.watches or tid in ctx.watches
                    if ask and not (p and p[1]):
                        queue_notice(f"Le terminal {label} attend une réponse" + (f" : {msg[:140]}" if msg else "."), given)
                    elif st == "done" and ((p and p[0] == "busy") or (given and t > given and (not p or p[4] != t))):
                        if follow:
                            answer = _last_answer(tid)
                            queue_notice(f"Le terminal {label} a terminé." + (f" Réponse de l'agent : « {answer} »." if answer else ""), given)
                    elif st == "wait" and p and p[0] != "wait" and not ask:
                        if follow:
                            queue_notice(f"Le terminal {label} est en attente.", given)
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
                    ctx.mic.feed(data)
                    if not ready.is_set():
                        continue
                    for i in range(0, len(data), 3200):
                        chunk = data[i:i + 3200]
                        if chunk:
                            up_send(proto.audio(chunk))
                elif op == 1:
                    try:
                        m = json.loads(data)
                    except ValueError:
                        continue
                    if m.get("type") == "screen":
                        ctx.screen = str(m.get("id") or "")
                    elif m.get("type") == "text" and str(m.get("text") or "").strip():
                        if not ready.is_set():
                            continue
                        state["alive"] = time.time()
                        ctx.heard = (time.time(), str(m["text"]))
                        journal_add("user", text=str(m["text"])[:1000])
                        new_turn(time.time(), str(m["text"]))
                        for x in proto.text(str(m["text"])):
                            up_send(x)
        except Exception:
            pass
        finally:
            if proto.live and ready.is_set() and not stop.is_set():
                up_send({"type": "session.close", "event_id": secrets.token_hex(8)})  # stops the billing now
                stop.wait(1.5)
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
    if proto.live:
        threading.Thread(target=live_ticker, daemon=True).start()
        threading.Thread(target=live_tools, daemon=True).start()
    t = threading.Thread(target=client, daemon=True)
    t.start()
    t.join()
