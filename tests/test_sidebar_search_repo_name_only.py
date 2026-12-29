"""Sidebar repo search results show only the repository name, without org or issue count."""
import json
import os
import subprocess
import unittest


class SidebarSearchRepoNameOnly(unittest.TestCase):
    def test_search_rows_omit_org_name_and_issue_count(self):
        ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        js = "\n".join([
            "const fs = require('fs');",
            "const HR = fs.readFileSync(process.argv[1], 'utf8');",
            "function fn(name){",
            "  const marker='function '+name+'(';",
            "  const i=HR.indexOf(marker);",
            "  if(i<0) throw new Error('missing '+name);",
            "  const j=HR.indexOf('{',i);",
            "  let depth=0;",
            "  for(let k=j;k<HR.length;k++){",
            "    if(HR[k]==='{') depth++;",
            "    else if(HR[k]==='}'){ depth--; if(depth===0) return HR.slice(i,k+1); }",
            "  }",
            "  throw new Error('unclosed '+name);",
            "}",
            "eval(fn('repoSearch')); eval(fn('renderSide'));",
            """
rQ = "cac";
const DATA = [
  { login: "demo-user", name: "demo-user", avatar: "", repos: [
    { full: "demo-user/cache", name: "cache", desc: "", open: 1, local: null, archived: false, fork: false, issues: [] },
    { full: "demo-user/tool", name: "tool", desc: "", open: 3, local: null, archived: false, fork: false, issues: [] }
  ]},
  { login: "Acme-Agency", name: "AGENCY-ACME", avatar: "", repos: [
    { full: "Acme-Agency/site", name: "site", desc: "", open: 7, local: "clean", archived: false, fork: false, issues: [] }
  ]}
];
const owners = () => DATA;
let gh = DATA;
let cur = "@all";
let editMode = false;
const treeEl = { innerHTML: "" };
const viewsEl = { innerHTML: "" };
const editBtn = { innerHTML: "", classList: { toggle() {} } };
const $ = sel => ({ "#tree": treeEl, "#views": viewsEl, "#editBtn": editBtn }[sel]);
const CFG = { loop: false };
const si = () => ""; const visRepos = () => []; const dirtyRepos = () => [];
const needs = () => ({ n: 0 }); const workTerms = () => []; const isPhone = () => false;
const termOK = false; const repairTerms = () => [];
const setHTML = (el, h) => { el.innerHTML = h; };
const esc = s => String(s == null ? "" : s);
const ricN = () => ""; const ldot = () => ""; const tdot = () => "";
const repoState = () => ""; const repoWho = () => ""; const locBtns = () => "";
const hidO = () => false; const hidR = r => r.name === "cache";
const db = { ui: { fold: {} } };
const strip = s => s.replace(/<[^>]*>/g, " ").replace(/\\s+/g, " ").trim();
const out = {};
for (const q of ["cac", "site", "acme site"]) {
  rQ = q; renderSide(); out[q] = strip(treeEl.innerHTML);
}
console.log(JSON.stringify(out));
""",
        ])
        r = subprocess.run(["node", "-e", js, os.path.join(ROOT, "index.html")], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout.strip())
        self.assertEqual(got["cac"], "cache hidden")
        self.assertEqual(got["site"], "site")
        self.assertEqual(got["acme site"], "site")


if __name__ == "__main__":
    unittest.main()
