"""Project icons: the repository's own icon asset when it has one, else a matching drawn icon.

A repository's clone is scanned (shallow, curated file names) for an app icon or favicon. The browser picks the
asset or a Lucide-style icon name from the catalogue in index.html; an instance can override either per repository
in its data.json (ui.repoIcons), see docs/instance.md.
"""
import hashlib
import os
import re
import time

IMAGE_TYPES = {".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
               ".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
MAX_BYTES = 2 * 1024 * 1024
MAX_DEPTH = 4
MAX_ENTRIES = 4000
NOISE_DIRS = {".git", "node_modules", "vendor", "dist", "build", ".output", ".next", ".nuxt", "coverage", "out",
              "target", ".venv", "venv", "env", "__pycache__", ".pytest_cache", ".cache", "tmp", "temp", "tests",
              "test", "site-packages", "bower_components", ".mypy_cache", ".ruff_cache", ".turbo"}
CANDIDATE = re.compile(r"^(?:favicon|apple-touch-icon|icon|icone|app-icon|maskable|logo|brandmark|symbol)"
                       r"(?:[-_.][\w.\- ]+)?\.(?:svg|png|ico|webp|jpe?g)$", re.I)
BAD_TOKENS = ("white", "blanc", "black", "noir", "dark", "sombre", "light", "mono", "outline", "line",
              "horizontal", "wordmark", "lockup", "entete", "entête", "header", "footer", "pied", "maskable")
GOOD_DIRS = {"public", "static", "assets", "icons", "img", "images", "web", "app", "brand", "branding",
             "marque", "board", "dashboard", "frontend", "src"}
LOW_DIRS = {"docs", "doc", "examples", "example", "sample", "samples", "fixtures", "backup", "backups",
            "old", "archive", "archives", "legacy", "scripts", "migrations"}

# Ordered: first the repository name alone, then name and description, first match wins. Generic words only.
RULES = [
    (r"^\.?github(?:[-_.]|$)", "github"),
    (r"router|routeur|gateway|proxy|network|r[ée]seau|load-?balanc", "route"),
    (r"trash|sweep|clean|garbage|orphan|purge", "trash"),
    (r"\bcar\b|\bauto\b|garage|diag|vehicle|moto", "car"),
    (r"hindsight|histor|memory|m[ée]moire|remember|archive", "history"),
    (r"physics|physique|\batom|simulation|simulate", "atom"),
    (r"video|film|clip|youtube|short|reel|motion|montage", "video"),
    (r"voice|speech|tts|stt|transcri|dictat|micro\b", "mic"),
    (r"music|song|guitar|tuner|audio|sound|beat", "music"),
    (r"phone|android|mobile|ios\b|scrcpy|pocket|tablet|app-?client", "smartphone"),
    (r"camera|webcam|face|photo|image|screenshot|shot\b|thumbnail|vision", "camera"),
    (r"prompter|teleprompt|display|screen|monitor|stream", "monitor"),
    (r"gpu|cpu|\bllm|\binference|flash|egpu|nvidia|llama|bench|strata", "cpu"),
    (r"systemd|systemctl|server|backend|service|deploy|infra|\bops\b|\badmin\b|linux", "server"),
    (r"database|\bsql|django|odata|\bdata|storage|dataset", "database"),
    (r"compta|accounting|invoice|facture|devis|receipt|budget|finance|billing|paie|\bemm\b", "receipt"),
    (r"coin|crypto|trade|market|pump|wallet|prediction|polymarket|trading", "coins"),
    (r"chart|graph|\bstats?\b|metric|analytics|dashboard|overview", "chart"),
    (r"game|gamepad|unity|godot|arcade|player", "gamepad"),
    (r"calendar|agenda|schedule|routine|cron|timer|reminder|clock|planning", "calendar"),
    (r"mail|email|inbox|gmail|newsletter|prospect|outreach", "mail"),
    (r"chat|\bbot\b|telegram|signal|whatsapp|message|discord|slack", "message"),
    (r"search|research|keyword|find|radar|veille|explore", "search"),
    (r"shield|security|auth|lock|password|secret|account|check|verif|quality|\bqa\b", "shield"),
    (r"brows|browser|navigat|playwright|puppeteer|crawl|scrap", "globe"),
    (r"agent|claude|skill|prompt|spark|assistant|workspace|harness", "sparkles"),
    (r"icon|logo|palette|design|brand|\bui\b|theme|style", "palette"),
    (r"profile|\buser\b|person", "user"),
    (r"team|tandem|customer|client", "users"),
    (r"doc|pdf|markdown|note|wiki|book|read|article|journal|blog", "book"),
    (r"\bbin\b|\bcli\b|shell|command|script", "terminal"),
    (r"tool|kit|wrench|saddle|install|setup|template", "wrench"),
    (r"site|web|www|landing|shop|store|commerce|vitrine", "globe"),
    (r"money|price|payment|stripe|cart", "wallet"),
    (r"\blab\b|experiment|flask|science|school|study|\btp\d*\b", "flask"),
    (r"issue|ticket|triage|inventory|list", "list"),
]
DEFAULT_ICON = "folder"

_CACHE = {}
_TTL = 120.0


def _walk(root):
    out, seen = [], 0
    queue = [("", 0)]
    while queue:
        rel, depth = queue.pop(0)
        d = os.path.join(root, rel) if rel else root
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            seen += 1
            if seen > MAX_ENTRIES:
                return out
            name = e.name
            if name.startswith("."):
                continue
            relp = f"{rel}/{name}" if rel else name
            try:
                if e.is_dir(follow_symlinks=False):
                    if name.lower() in NOISE_DIRS or depth >= MAX_DEPTH:
                        continue
                    queue.append((relp, depth + 1))
                elif e.is_file(follow_symlinks=False) and CANDIDATE.match(name):
                    st = e.stat()
                    if 0 < st.st_size <= MAX_BYTES:
                        out.append(relp)
            except OSError:
                pass
    return out


def _dims(path, ext):
    try:
        if ext == ".png":
            with open(path, "rb") as f:
                h = f.read(24)
            if len(h) >= 24 and h[:8] == b"\x89PNG\r\n\x1a\n":
                return int.from_bytes(h[16:20], "big"), int.from_bytes(h[20:24], "big")
        elif ext == ".ico":
            with open(path, "rb") as f:
                h = f.read(8)
            if len(h) >= 8 and h[:4] == b"\x00\x00\x01\x00":
                return h[6] or 256, h[7] or 256
        elif ext == ".svg":
            with open(path, "rb") as f:
                head = f.read(4096).decode("utf-8", "replace")
            m = re.search(r"viewBox\s*=\s*[\"']\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)", head, re.I)
            if m and float(m.group(1)) and float(m.group(2)):
                return float(m.group(1)), float(m.group(2))
            m = re.search(r"<svg[^>]*\swidth\s*=\s*[\"']([\d.]+)(?:px)?[\"'][^>]*\sheight\s*=\s*[\"']([\d.]+)", head, re.I)
            if m and float(m.group(1)) and float(m.group(2)):
                return float(m.group(1)), float(m.group(2))
    except Exception:
        pass
    return None


def _score(rel, root):
    low = rel.lower()
    name = os.path.basename(low)
    stem, ext = os.path.splitext(name)
    s = 0
    if "apple-touch-icon" in stem:
        s += 104
    elif "favicon" in stem:
        s += 112 if ext == ".svg" else 108 if ext in (".png", ".webp") else 100
    elif re.search(r"(?:^|[-_])(?:icon|icone|icône|app-icon)(?:$|[-_.])", stem):
        s += 106
    elif "maskable" in stem:
        s += 62
    elif "logo" in stem:
        s += 72
    elif any(x in stem for x in ("brandmark", "symbol", "mark")):
        s += 74
    else:
        s += 60
    if ext == ".svg":
        s += 8
    elif ext == ".ico":
        s += 2
    if ("icon" in stem or "icone" in stem or "icône" in stem):
        if "app" in stem:
            s += 6
        if "color" in stem or "colour" in stem or "couleur" in stem:
            s += 8
    if "192" in stem:
        s += 2
    for tok in BAD_TOKENS:
        if tok in stem:
            s -= 18
    parts = low.split("/")
    depth = len(parts) - 1
    s -= depth * 6
    if depth == 0:
        s += 18
    if any(p in GOOD_DIRS for p in parts[:-1]):
        s += 6
    if any(p in LOW_DIRS for p in parts[:-1]):
        s -= 14
    d = _dims(os.path.join(root, rel), ext)
    if d:
        w, h = d
        if w and h:
            ratio = w / h
            if ratio > 1.3 or ratio < 1 / 1.3:
                s -= 45
            elif ratio > 1.12 or ratio < 1 / 1.12:
                s -= 12
            if min(w, h) < 32:
                s -= 10
            elif min(w, h) >= 64:
                s += 4
    return s


def assets(folder):
    """Icon-like files of a clone folder, best first, as relative paths."""
    if not folder or not os.path.isdir(folder):
        return []
    found = _walk(folder)
    scored = []
    for rel in found:
        try:
            scored.append((-_score(rel, folder), rel.lower().count("/"), rel))
        except Exception:
            continue
    scored.sort()
    out, seen_names = [], set()
    for _, _, rel in scored:
        key = (os.path.basename(rel).lower(), rel.count("/"))
        if key in seen_names:
            continue
        seen_names.add(key)
        out.append(rel)
        if len(out) >= 12:
            break
    return out


def suggest(full, desc=""):
    """A drawn icon name that fits the repository, from its name first, then its description."""
    name = full.rsplit("/", 1)[-1].lower()
    for rx, icon in RULES:
        if re.search(rx, name):
            return icon
    text = (name + " " + (desc or "")).lower()
    for rx, icon in RULES:
        if re.search(rx, text):
            return icon
    return DEFAULT_ICON


def color(full):
    """A stable tint for the repository's drawn icon (same repository, same colour everywhere)."""
    palette = ("#e5484d", "#f76b15", "#d99a0b", "#30a46c", "#12a594", "#0090ff", "#6e56cf", "#d6409f",
               "#3b8ec2", "#8a8f98")
    h = int(hashlib.sha1(full.encode()).hexdigest()[:8], 16)
    return palette[h % len(palette)]


def meta(full, desc="", folder=None):
    """What the page needs to resolve this repository's icon: discovered assets, best asset, suggested icon, tint."""
    key = (full, folder)
    hit = _CACHE.get(key)
    now = time.time()
    if hit and now - hit[0] < _TTL:
        assets_list = hit[1]
    else:
        assets_list = assets(folder)
        _CACHE[key] = (now, assets_list)
    return {"assets": assets_list, "asset": assets_list[0] if assets_list else None,
            "suggest": suggest(full, desc), "color": color(full)}


def safe_file(folder, rel):
    """Absolute path of an image inside the clone, or None (no traversal, allowed types and size only)."""
    if not folder or not rel or os.path.isabs(rel) or "\x00" in rel:
        return None
    ext = os.path.splitext(rel)[1].lower()
    if ext not in IMAGE_TYPES:
        return None
    root = os.path.realpath(folder)
    path = os.path.realpath(os.path.join(root, rel))
    if not (path == root or path.startswith(root + os.sep)) or not os.path.isfile(path):
        return None
    try:
        if os.path.getsize(path) > MAX_BYTES:
            return None
    except OSError:
        return None
    return path, IMAGE_TYPES[ext]
