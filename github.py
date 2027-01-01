"""Read and write GitHub issues of the account and all its organisations."""
import json, os, re, threading, time, urllib.error, urllib.parse, urllib.request
import config

DIR = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(config.path("DASH_SECRETS", "secrets"), "github-token")
API = "https://api.github.com"
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
LABEL = re.compile(r"^[^,\n]{1,50}$")
OWNER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}$")
NEWREPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
TTL = 300
CACHE = config.path("DASH_GH_CACHE", "gh-cache.json")
AUTONOMY = {
    config.LABELS["ai"]: ("2da44e", "An AI can do it and finish it alone (reversible, within scope)"),
    config.LABELS["ai_me"]: ("e3891d", "An AI does it, you approve before it goes live"),
    config.LABELS["me"]: ("0969da", "For you: money, production, publishing, accounts, 2FA"),
}
# board columns: one label per column (no label = to do, closed = done)
STATUS = {
    config.LABELS["doing"]: ("fbca04", "Board: in progress"),
    config.LABELS["review"]: ("a371f7", "Board: to be reviewed"),
}
# priority (no label = normal)
PRIO = {
    config.LABELS["high"]: ("d73a4a", "High priority"),
    config.LABELS["low"]: ("c5def5", "Low priority"),
}
GROUPS = {"autonomy": AUTONOMY, "status": STATUS, "prio": PRIO}

ISSUE = """number title body url createdAt updatedAt author{login} repository{nameWithOwner}
  labels(first:10){nodes{name color}} comments{totalCount}"""
REPOF = "name nameWithOwner description url isPrivate isArchived isFork pushedAt hasIssuesEnabled viewerPermission"
REPOS = "repositories(first:100,%sorderBy:{field:PUSHED_AT,direction:DESC}){nodes{" + REPOF + "}}"
ME = ("{viewer{login avatarUrl " + REPOS % "ownerAffiliations:OWNER," + " collab:" + REPOS % "ownerAffiliations:COLLABORATOR,"
      + " organizations(first:50){nodes{login}}}}")
OTHER = "other"
ORG = "query($l:String!){organization(login:$l){login name avatarUrl viewerCanCreateRepositories " + REPOS % "" + "}}"
SEARCH = "query($q:String!,$c:String){search(query:$q,type:ISSUE,first:100,after:$c){issueCount pageInfo{hasNextPage endCursor} nodes{... on Issue{" + ISSUE + "}}}}"
PRF = """number title url isDraft createdAt updatedAt author{login} repository{nameWithOwner} reviewDecision
  commits(last:1){nodes{commit{statusCheckRollup{state}}}}"""
PRS = "query($q:String!){search(query:$q,type:ISSUE,first:50){nodes{... on PullRequest{" + PRF + "}}}}"
PRS_EVERY = 300
AGENT_LABEL = os.environ.get("DASH_AGENT_LABEL") or "agent-local"
APPROVAL_LABEL = os.environ.get("DASH_APPROVAL_LABEL") or "needs-approval"
AGENT_PRS = "query($q:String!){search(query:$q,type:ISSUE,first:50){nodes{... on PullRequest{body " + PRF + "}}}}"
# open pull requests GitHub links to an issue ("Fixes #n"), with what says an attempt failed
ISSUE_PRS = """query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){issue(number:$n){
  closedByPullRequestsReferences(first:20,includeClosedPrs:false){nodes{number url viewerDidAuthor labels(first:20){nodes{name}}
    latestOpinionatedReviews(first:20,writersOnly:true){nodes{state submittedAt}}
    commits(last:1){nodes{commit{oid statusCheckRollup{state}}}}}}}}}"""
CLOSED = "query($q:String!){search(query:$q,type:ISSUE,first:100){issueCount nodes{... on Issue{number title url createdAt closedAt stateReason author{login} repository{nameWithOwner} labels(first:10){nodes{name color}}}}}}"
CLOSED_EVERY = 60
REPOS_EVERY = 600
RECENT = 180


class GitHubError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def token():
    t = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not t and os.path.exists(TOKEN_FILE):
        t = open(TOKEN_FILE).read().strip()
    if not t:
        raise GitHubError(401, f"no GitHub token: put it in {TOKEN_FILE}")
    return t


def call(method, path, body=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + token(), "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "dashboard"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read())
            msg = d.get("message", "")
            det = next((x.get("message") or x.get("code") for x in (d.get("errors") or []) if isinstance(x, dict)), "")
            if det and det not in msg:
                msg = f"{msg} ({det})" if msg else det
        except (ValueError, AttributeError):
            msg = ""
        code = 429 if e.code == 403 and "rate limit" in msg.lower() else e.code
        raise GitHubError(code, f"GitHub {e.code}: {msg or e.reason}")
    except OSError as e:
        raise GitHubError(502, f"GitHub unreachable: {e}")


def gql(query, variables=None):
    d = call("POST", "/graphql", {"query": query, "variables": variables or {}})
    data = d.get("data") or {}
    if d.get("errors") and (not data or any(v is None for v in data.values())):
        e = d["errors"][0]
        raise GitHubError(429 if e.get("type") == "RATE_LIMITED" else 502, "GitHub: " + e.get("message", ""))
    return data


def _repo(n):
    return {"full": n["nameWithOwner"], "name": n["name"], "desc": n["description"] or "", "url": n["url"],
            "private": n["isPrivate"], "archived": n["isArchived"], "fork": n["isFork"], "pushed": n["pushedAt"],
            "issuesOn": n["hasIssuesEnabled"],
            "write": n["viewerPermission"] in ("ADMIN", "MAINTAIN", "WRITE", "TRIAGE")}


def _rest_repo(r):
    """A created repository (REST answer) in the shape of the GraphQL read, to show it at once."""
    return {"full": r["full_name"], "name": r["name"], "desc": r.get("description") or "", "url": r["html_url"],
            "private": r["private"], "archived": r.get("archived", False), "fork": r.get("fork", False),
            "pushed": r.get("pushed_at") or r.get("created_at"), "issuesOn": r.get("has_issues", True), "write": True}


def _labels(nodes):
    return [{"name": l["name"], "color": l["color"]} for l in nodes]


def _issue(i):
    return {"n": i["number"], "title": i["title"], "body": i["body"], "url": i["url"],
            "created": i["createdAt"], "updated": i["updatedAt"], "repo": i["repository"]["nameWithOwner"],
            "author": (i["author"] or {}).get("login", ""), "comments": i["comments"]["totalCount"],
            "labels": _labels(i["labels"]["nodes"])}


def _rest_issue(r, repo):
    return {"n": r["number"], "title": r["title"], "body": r.get("body") or "", "url": r["html_url"],
            "created": r["created_at"], "updated": r["updated_at"], "repo": repo,
            "author": (r.get("user") or {}).get("login", ""), "comments": r.get("comments", 0),
            "labels": _labels(r.get("labels", []))}


def _pr(p):
    c = (p["commits"]["nodes"] or [{}])[0].get("commit") or {}
    return {"n": p["number"], "title": p["title"], "url": p["url"], "draft": p["isDraft"], "created": p["createdAt"],
            "updated": p["updatedAt"], "repo": p["repository"]["nameWithOwner"], "author": (p["author"] or {}).get("login", ""),
            "review": p["reviewDecision"] or "", "ci": ((c.get("statusCheckRollup") or {}).get("state") or "").lower()}


# lines the agent loop writes in a pull request body; override to match your own loop
AGENT_MODEL_RE = os.environ.get("DASH_AGENT_MODEL_RE") or r"(?im)^\s*Written by the agent\s*\([^,\n]*,\s*([^)\n]+)\)"
AGENT_REVIEW_RE = os.environ.get("DASH_AGENT_REVIEW_RE") or r"(?m)^\s*-\s*Local review(?:\s*\(([^)\n]+)\))?[ \t]*:[ \t]*(\S.*)$"
AGENT_CHECK_RE = os.environ.get("DASH_AGENT_CHECK_RE") or r"(?m)^\s+-\s*to check[ \t]*:[ \t]*(\S.*)$"


def _agent_pr(p):
    """A pull request of the agent loop, with the issue it fixes, the model that wrote it and the reviewer's verdict,
    read from its body."""
    b = p.get("body") or ""
    fix = re.search(r"(?im)^\s*(?:fixes|closes|resolves)\s+#(\d+)", b)
    mod = re.search(AGENT_MODEL_RE, b)
    rev = re.search(AGENT_REVIEW_RE, b)
    return {**_pr(p), "fixes": int(fix[1]) if fix else None, "model": mod[1].strip()[:80] if mod else "",
            "reviewModel": rev[1].strip()[:80] if rev and rev[1] else "", "verdict": rev[2].strip()[:600] if rev else "",
            "checks": [c.strip()[:400] for c in re.findall(AGENT_CHECK_RE, b)][:10]}


def _scope(owners):
    return " ".join(" ".join("repo:" + r["full"] for r in o["repos"]) if o.get("other")
                    else ("user:" if o["me"] else "org:") + o["login"] for o in owners)


EDITOR = "query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){issue(number:$n){title body lastEditedAt editor{login} timelineItems(last:1,itemTypes:RENAMED_TITLE_EVENT){nodes{... on RenamedTitleEvent{actor{login}}}}}}}"


def _editors(i):
    """Last accounts to edit the description and the title (a rename does not count in lastEditedAt)."""
    gone = "an unknown account"
    out = {(i.get("editor") or {}).get("login") or gone} if i.get("lastEditedAt") or i.get("editor") else set()
    return out | {((e or {}).get("actor") or {}).get("login") or gone for e in (i.get("timelineItems") or {}).get("nodes") or []}


class GitHub:
    def __init__(self):
        self.lock = threading.Lock()
        self.cached, self.at = None, 0
        self.owners, self.owners_at = None, 0
        self.recent = {}
        self.pause, self.total, self.refreshing, self.bg = 0, 0, False, False
        self.closed_lock = threading.Lock()
        self.closed_all, self.gen, self.written, self.prs, self.aprs, self.err, self.err_at = None, 0, False, None, None, None, 0
        self.wlock = threading.Lock()
        try:
            d = json.load(open(CACHE))
            self.cached, self.owners = d["tree"], d["owners"]
        except (OSError, ValueError, KeyError):
            pass

    def _save(self):
        try:
            os.makedirs(os.path.dirname(CACHE), exist_ok=True)
            with open(CACHE + ".tmp", "w") as f:
                json.dump({"tree": self.cached, "owners": self.owners}, f, ensure_ascii=False)
            os.replace(CACHE + ".tmp", CACHE)
        except OSError:
            pass

    def _owners(self):
        if getattr(self, "owners_now", False):
            self.owners_now = False
            return self._load_owners()
        if self.owners and time.time() - self.owners_at < REPOS_EVERY:
            return self.owners
        if self.owners:
            if not self.refreshing:
                self.refreshing = True
                threading.Thread(target=self._reload_owners, daemon=True).start()
            return self.owners
        return self._load_owners()

    def _reload_owners(self):
        try:
            self._load_owners()
            self.at = 0
            self._background()
        except GitHubError:
            self.owners_at = time.time() - REPOS_EVERY + 60
        finally:
            self.refreshing = False

    def _load_owners(self):
        v = gql(ME)["viewer"]
        owners = [{"login": v["login"], "name": v["login"], "avatar": v["avatarUrl"], "me": True, "canCreate": True,
                   "repos": [_repo(r) for r in v["repositories"]["nodes"] if not r["isArchived"]]}]
        partial = False
        for login in [o["login"] for o in v["organizations"]["nodes"]]:
            try:
                o = gql(ORG, {"l": login})["organization"]
                owners.append({"login": o["login"], "name": o["name"] or o["login"], "avatar": o["avatarUrl"], "me": False,
                               "canCreate": bool(o.get("viewerCanCreateRepositories")),
                               "repos": [_repo(r) for r in o["repositories"]["nodes"] if not r["isArchived"]]})
            except GitHubError as e:
                if e.code == 429:
                    raise
                partial = True
                old = next((o for o in (self.owners or []) if o["login"] == login and not o.get("error")), None)
                owners.append({**old, "error": str(e)} if old else {"login": login, "name": login, "avatar": "", "me": False, "repos": [], "error": str(e)})
        known = {o["login"].lower() for o in owners}
        collab = [_repo(r) for r in v["collab"]["nodes"] if not r["isArchived"] and r["nameWithOwner"].split("/")[0].lower() not in known]
        if collab:
            owners.append({"login": OTHER, "name": OTHER, "avatar": "", "me": False, "other": True, "canCreate": False, "repos": collab})
        self.owners, self.owners_at = owners, time.time() - (REPOS_EVERY - 60 if partial else 0)
        return owners

    def current(self, repo, n):
        """Title, description and last editors of an issue, read from GitHub now."""
        o, r = repo.split("/", 1)
        i = (gql(EDITOR, {"o": o, "r": r, "n": n}).get("repository") or {}).get("issue")
        if not i:
            raise GitHubError(404, "issue not found on GitHub")
        return {"title": i.get("title") or "", "body": i.get("body") or "", "by": _editors(i)}

    def agent_stats(self):
        """Agent pull requests of the last 7 days: merged, closed unmerged, and open ones waiting for approval."""
        if getattr(self, "astats", None) and time.time() - self.astats[0] <= PRS_EVERY:
            return self.astats[1]
        scope = _scope(self.tree()["owners"])
        depuis = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 7 * 86400))
        qs = {"merged": f"is:pr is:merged merged:>={depuis}", "closed": f"is:pr is:closed is:unmerged closed:>={depuis}",
              "needs_approval": f'is:pr is:open label:"{APPROVAL_LABEL}"'}
        q = "query(" + ",".join(f"${k}:String!" for k in qs) + "){" + " ".join(
            f"{k}:search(type:ISSUE,query:${k},first:0){{issueCount}}" for k in qs) + "}"
        d = gql(q, {k: f"{v} label:{AGENT_LABEL} {scope}" for k, v in qs.items()})
        self.astats = (time.time(), {k: d[k]["issueCount"] for k in qs})
        return self.astats[1]

    def issue_prs(self, repo, n):
        """Open pull requests that fix issue n, written by this account or carrying the agent label: someone else's is
        not an attempt. asked: date of the last request for changes that still stands, from someone who can write."""
        owner, name = repo.split("/")
        found = ((gql(ISSUE_PRS, {"o": owner, "r": name, "n": n}).get("repository") or {}).get("issue") or {})
        out = []
        for p in (found.get("closedByPullRequestsReferences") or {}).get("nodes") or []:
            if not p or not (p["viewerDidAuthor"] or AGENT_LABEL in [x["name"] for x in p["labels"]["nodes"]]):
                continue
            c = (p["commits"]["nodes"] or [{}])[0].get("commit") or {}
            asked = [r["submittedAt"] for r in p["latestOpinionatedReviews"]["nodes"] if r["state"] == "CHANGES_REQUESTED"]
            out.append({"n": p["number"], "url": p["url"], "head": c.get("oid") or "", "asked": max(asked, default=""),
                        "ci": ((c.get("statusCheckRollup") or {}).get("state") or "").lower()})
        return out

    def agent_prs(self):
        owners = self.tree()["owners"]
        if not self.aprs or time.time() - self.aprs[0] > PRS_EVERY:
            q = f"is:pr is:open archived:false label:{AGENT_LABEL} " + _scope(owners)
            self.aprs = (time.time(), [_agent_pr(p) for p in gql(AGENT_PRS, {"q": q})["search"]["nodes"] if p])
        return {"prs": self.aprs[1]}

    def _issues(self, owners):
        scope = _scope(owners)
        q, c, out = "is:issue is:open archived:false " + scope, None, []
        self.total = 0
        for _ in range(10):
            s = gql(SEARCH, {"q": q, "c": c})["search"]
            self.total = s["issueCount"]
            out += [_issue(i) for i in s["nodes"] if i]
            if not s["pageInfo"]["hasNextPage"]:
                break
            c = s["pageInfo"]["endCursor"]
        if not self.prs or time.time() - self.prs[0] > PRS_EVERY:
            try:
                self.prs = (time.time(), [_pr(p) for p in gql(PRS, {"q": "is:pr is:open archived:false " + scope})["search"]["nodes"] if p])
            except GitHubError as e:
                if e.code == 429:
                    raise
                self.prs = (time.time() - PRS_EVERY + 60, (self.prs or (0, []))[1])
        return out, self.prs[1]

    def tree(self, fresh=False):
        """Accounts with their repositories, open issues and pull requests. Without fresh: last reading at once
        (refreshed in the background past TTL); after a write made here, that copy with the change applied, since a
        full read can take long. With fresh: full read first."""
        if fresh:
            self.owners_now = True
        if not fresh and self.cached:
            if time.time() - self.at >= TTL and not (self.err and time.time() - self.err_at < 60):
                self._background()
            extra = {}
            if time.time() < self.pause:
                extra["stale"] = f"GitHub is limiting calls: reading paused until {time.strftime('%H:%M', time.localtime(self.pause))}"
            if self.err:
                extra["error"] = self.err
            tree = self._with_recent(self.cached) if self.written else self.cached
            return {**tree, **extra} if extra else tree
        return self._read()

    def _read(self):
        with self.lock:
            if time.time() < self.pause:
                if self.cached:
                    return {**self._with_recent(self.cached), "stale": f"GitHub is limiting calls: reading paused until {time.strftime('%H:%M', time.localtime(self.pause))}"}
                raise GitHubError(429, "GitHub is limiting calls, try again in a few minutes")
            if not self.written and self.cached and time.time() - self.at < 2:
                return self.cached
            try:
                res = self._tree()
                self.err = None
                return res
            except GitHubError as e:
                if e.code == 429:
                    self.pause = time.time() + 300
                self.err, self.err_at = {"code": e.code, "message": str(e)}, time.time()
                raise

    def _background(self):
        """Background refresh, one at a time."""
        if self.bg:
            return
        self.bg = True

        def run():
            try:
                self._read()
            except GitHubError:
                pass
            finally:
                self.bg = False
        threading.Thread(target=run, daemon=True).start()

    def _tree(self):
        """Full read, called under self.lock."""
        gen = self.gen
        owners = self._owners()
        found, prs = self._issues(owners)
        issues = {f'{i["repo"]}#{i["n"]}': i for i in found}
        now = time.time()
        for k, (t, i) in list(self.recent.items()):
            if now - t > RECENT:
                del self.recent[k]
            elif i is None:
                issues.pop(k, None)
            else:
                issues[k] = i
        by, pby = {}, {}
        for i in sorted(issues.values(), key=lambda x: x["updated"], reverse=True):
            by.setdefault(i["repo"], []).append(i)
        for p in prs:
            pby.setdefault(p["repo"], []).append(p)
        res = []
        for o in owners:
            res.append({**o, "repos": [{**r, "issues": by.get(r["full"], []), "open": len(by.get(r["full"], [])),
                                        "prs": pby.get(r["full"], [])} for r in o["repos"]]})
        got = sum(len(r["issues"]) for o in res for r in o["repos"])
        missing = max(0, self.total - got)
        at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        if self.cached and self.cached.get("owners") == res and self.cached.get("missing") == missing:
            at = self.cached.get("at", at)  # unchanged content: keep the stamp, so clients revalidating /api/gh get a 304
        self.cached = {"owners": res, "at": at, "missing": missing}
        with self.wlock:
            if gen == self.gen:
                self.at, self.written = time.time(), False
            else:
                self.at = 0
        self._save()
        return self.cached

    def _with_recent(self, tree):
        """Copy served during a pause: issues created, closed or edited here since are applied to it."""
        now = time.time()
        rec = {k: i for k, (t, i) in list(self.recent.items()) if now - t <= RECENT}
        if not rec:
            return tree
        out = []
        for o in tree["owners"]:
            repos = []
            for r in o["repos"]:
                l = [rec.get(f'{r["full"]}#{i["n"]}', i) for i in r["issues"]]
                l = [i for i in l if i is not None]
                l += [i for k, i in rec.items() if i and k.startswith(r["full"] + "#") and not any(x["n"] == i["n"] for x in l)]
                repos.append({**r, "issues": l, "open": len(l)})
            out.append({**o, "repos": repos})
        return {**tree, "owners": out}

    def forget(self, repos=False):
        """After a write: the cached copy must not be served again before a new read."""
        with self.wlock:
            self.gen += 1
            self.written = True
            self.at = 0
            self.closed_all = None
        if repos:
            self.owners_at = 0

    def create_repo(self, owner, name, desc="", private=True, readme=True):
        """Create a repository on GitHub, then refresh the project list. auto_init gives a README and a first commit (an
        empty repository has no default branch)."""
        owners = self.owners or self._owners()
        mine = next((o for o in owners if o["login"].lower() == owner.lower()), None)
        if mine is None:
            raise GitHubError(400, f"unknown account here: {owner}")
        if mine.get("canCreate") is False:
            raise GitHubError(403, f"your GitHub token cannot create a repository in {mine['login']}")
        if any(r["name"].lower() == name.lower() for r in mine["repos"]):
            raise GitHubError(409, f"a repository named “{name}” already exists for {mine['login']}")
        body = {"name": name, "description": desc.strip()[:350], "private": bool(private),
                "has_issues": True, "auto_init": bool(readme)}
        r = call("POST", "/user/repos" if mine.get("me") else f"/orgs/{mine['login']}/repos", body)
        out = _rest_repo(r)
        for o in self.owners or []:
            if o["login"] == mine["login"]:
                o["repos"] = [out] + [x for x in o["repos"] if x["full"] != out["full"]]
                break
        self.forget(repos=True)
        return {"full": out["full"], "name": out["name"], "url": out["url"], "private": out["private"]}

    def _ensure_label(self, repo, name):
        color, desc = (AUTONOMY | STATUS | PRIO)[name]
        try:
            call("POST", f"/repos/{repo}/labels", {"name": name, "color": color, "description": desc})
        except GitHubError as e:
            if e.code != 422:
                raise

    def create(self, repo, title, body="", autonomy=""):
        body_ = {"title": title, "body": body}
        if autonomy:
            self._ensure_label(repo, autonomy)
            body_["labels"] = [autonomy]
        r = call("POST", f"/repos/{repo}/issues", body_)
        self.recent[f"{repo}#{r['number']}"] = (time.time(), _rest_issue(r, repo))
        self.forget()
        return {"n": r["number"], "url": r["html_url"], "issue": _rest_issue(r, repo)}

    def set_state(self, repo, n, state, reason=None):
        b = {"state": state}
        if reason:
            b["state_reason"] = reason
        r = call("PATCH", f"/repos/{repo}/issues/{n}", b)
        self.recent[f"{repo}#{n}"] = (time.time(), None if state == "closed" else _rest_issue(r, repo))
        self.forget()

    def _relabel(self, repo, n, add, drop):
        """Add and remove labels one at a time (never replace the list), so two quick changes do not overwrite each
        other."""
        labels = None
        for x in drop:
            try:
                labels = call("DELETE", f"/repos/{repo}/issues/{n}/labels/" + urllib.parse.quote(x, safe=""))
            except GitHubError as e:
                if e.code != 404:
                    raise
        if add:
            labels = call("POST", f"/repos/{repo}/issues/{n}/labels", {"labels": add})
        if labels is None:
            labels = call("GET", f"/repos/{repo}/issues/{n}/labels")
        self._refresh_recent(repo, n, _labels(labels))

    def set_group(self, repo, n, group, value):
        """Replace the label of one group (autonomy, status, priority) on an issue, or remove it if value is empty."""
        names = GROUPS[group]
        cur = [l["name"] for l in call("GET", f"/repos/{repo}/issues/{n}/labels")]
        if value:
            self._ensure_label(repo, value)
        self._relabel(repo, n, [value] if value and value not in cur else [], [x for x in cur if x in names and x != value])

    def set_labels(self, repo, n, free):
        """Free labels of an issue; the dashboard's own labels are left alone."""
        ours = AUTONOMY | STATUS | PRIO
        cur = [l["name"] for l in call("GET", f"/repos/{repo}/issues/{n}/labels")]
        want = [x for x in dict.fromkeys(free) if x not in ours]
        self._relabel(repo, n, [x for x in want if x not in cur], [x for x in cur if x not in ours and x not in want])

    def repo_labels(self, repo):
        return [{"name": l["name"], "color": l["color"]} for l in call("GET", f"/repos/{repo}/labels?per_page=100")]

    def comments(self, repo, n):
        return [{"author": (c.get("user") or {}).get("login", ""), "body": c.get("body") or "", "created": c["created_at"], "url": c["html_url"]}
                for c in call("GET", f"/repos/{repo}/issues/{n}/comments?per_page=100")]

    def comment(self, repo, n, body):
        c = call("POST", f"/repos/{repo}/issues/{n}/comments", {"body": body})
        self._refresh_recent(repo, n)
        return {"author": (c.get("user") or {}).get("login", ""), "body": c.get("body") or "", "created": c["created_at"], "url": c["html_url"]}

    def delete(self, repo, n):
        """Delete the issue for good (GraphQL, needs admin on the repository)."""
        node = call("GET", f"/repos/{repo}/issues/{n}")["node_id"]
        gql("mutation($i:ID!){deleteIssue(input:{issueId:$i}){clientMutationId}}", {"i": node})
        self.recent[f"{repo}#{n}"] = (time.time(), None)
        self.forget()

    def edit(self, repo, n, title, body):
        call("PATCH", f"/repos/{repo}/issues/{n}", {"title": title, "body": body})
        self._refresh_recent(repo, n)

    def _refresh_recent(self, repo, n, labels=None):
        """After a change, the REST version wins over search until search catches up."""
        r = call("GET", f"/repos/{repo}/issues/{n}")
        i = _rest_issue(r, repo) if r.get("state") == "open" else None
        if i and labels is not None:
            i["labels"] = labels
        self.recent[f"{repo}#{n}"] = (time.time(), i)
        self.forget()

    def closed(self, repo):
        l = call("GET", f"/repos/{repo}/issues?state=closed&sort=updated&per_page=60")
        return [{"n": i["number"], "title": i["title"], "url": i["html_url"], "closed": i["closed_at"], "created": i["created_at"],
                 "reason": i.get("state_reason") or "", "labels": _labels(i["labels"]), "repo": repo}
                for i in l if "pull_request" not in i and i.get("closed_at") and i.get("state") == "closed"][:15]

    def closed_recent(self, days=14):
        """Recently closed issues of all accounts, in one search. The last reading is served at once and refreshed in the
        background when old."""
        got = self.closed_all
        if got and time.time() - got[0] < 600:   # older than 10 min (page long unused): read before answering
            if time.time() - got[0] >= CLOSED_EVERY and self.closed_lock.acquire(blocking=False):
                gen = self.gen

                def go():
                    try:
                        self._closed_read(days, gen)
                    except Exception as e:
                        print("closed_recent:", e, flush=True)
                    finally:
                        self.closed_lock.release()
                threading.Thread(target=go, daemon=True).start()
            return got[1]
        return self._closed_read(days, self.gen)

    def _closed_read(self, days, gen):
        owners = self.owners or self._owners()
        since = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
        s = gql(CLOSED, {"q": f"is:issue is:closed closed:>={since} " + _scope(owners)})["search"]
        res = {"since": since, "issues": [{"n": i["number"], "title": i["title"], "url": i["url"], "created": i["createdAt"],
                                           "closed": i["closedAt"], "reason": (i["stateReason"] or "").lower(),
                                           "author": (i["author"] or {}).get("login", ""),
                                           "repo": i["repository"]["nameWithOwner"], "labels": _labels(i["labels"]["nodes"])}
                                          for i in s["nodes"] if i and i.get("closedAt")]}
        with self.wlock:
            if gen == self.gen:
                self.closed_all = (time.time(), res)
        return res
