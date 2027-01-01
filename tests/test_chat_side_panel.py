"""Chat left side panel: state persistence, responsive drawer class, info and shared media without churn."""
import json
import os
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _function(src, name):
    marker = f"function {name}("
    i = src.find(marker)
    if i < 0:
        raise AssertionError(f"function {name} not found in index.html")
    if src[max(0, i - 6):i] == "async ":
        i -= 6
    depth, j = 0, src.find("{", i)
    while j < len(src):
        ch = src[j]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
        j += 1
    raise AssertionError(f"unclosed function {name}")


class ChatSidePanel(unittest.TestCase):
    def test_panel_state_defaults_to_phone_breakpoint_and_persists(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        funcs = "\n".join(_function(html, n) for n in (
            "chatSideOpen", "chatSideApply", "chatSideSet",
        ))
        js = funcs + r"""
const store={}; global.localStorage=store;
let phone=false; const isPhone=()=>phone;
class CL{constructor(){this.s=new Set()}toggle(n,f){(f===undefined?!this.s.has(n):f)?this.s.add(n):this.s.delete(n)}contains(n){return this.s.has(n)}}
const CM=new Map();
const document={querySelectorAll:()=>[]};
const c={id:"t1",el:{classList:new CL(),querySelectorAll:()=>[]},side:{setAttribute(){}}};
CM.set("t1",c);
const out={};
out.desktopDefault=chatSideOpen();
chatSideSet(false);
out.storedClosed=store.chatSide;
out.closedClass=c.el.classList.contains("side-closed");
out.stillClosed=chatSideOpen();
phone=true;
chatSideSet(true);
out.mobileClass=c.el.classList.contains("side-mobile");
out.mobileOpenClass=c.el.classList.contains("side-open")&&!c.el.classList.contains("side-closed");
out.storedOpen=store.chatSide;
delete store.chatSide;
out.mobileDefault=chatSideOpen();
chatSideApply(c);
out.mobileDefaultDrawer=c.el.classList.contains("side-mobile")&&c.el.classList.contains("side-closed");
console.log(JSON.stringify(out));
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout.strip())
        self.assertTrue(got["desktopDefault"], "desktop panel is open by default")
        self.assertEqual(got["storedClosed"], "0", "closing persists the state")
        self.assertTrue(got["closedClass"], "the panel starts closed after it was hidden")
        self.assertFalse(got["stillClosed"], "the hidden state is restored on the next visit")
        self.assertTrue(got["mobileClass"], "the drawer mode follows isPhone(), including 701-800px touch")
        self.assertTrue(got["mobileOpenClass"], "reopening the panel clears the closed state")
        self.assertEqual(got["storedOpen"], "1", "opening persists the state")
        self.assertFalse(got["mobileDefault"], "the default on phone/touch is closed")
        self.assertTrue(got["mobileDefaultDrawer"], "phone default is the closed drawer, not an in-flow panel")

    def test_side_panel_lists_info_and_media_and_skips_unchanged_repaints(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        funcs = "\n".join(_function(html, n) for n in (
            "chatSideOpen", "chatSideApply", "chatPanelMedia", "chatSideSig",
            "chatSideMediaHtml", "chatSideInfoHtml", "chatSidePaint",
        ))
        js = funcs + r"""
const store={}; global.localStorage=store;
let phone=false; const isPhone=()=>phone;
class CL{constructor(){this.s=new Set()}toggle(n,f){(f===undefined?!this.s.has(n):f)?this.s.add(n):this.s.delete(n)}contains(n){return this.s.has(n)}}
const document={querySelectorAll:()=>[]};
const CM=new Map();
const TS=[{id:"t1",repo:"acme/web",chat:"opencode",state:"busy",name:"Checkout Bot"}];
const TSTATE={busy:"is working",wait:"is waiting for you",done:"has finished"}; const tstate=s=>s.state;
const TERM_HOME="~/repos";
const repoTerms=()=>[];
const termName=s=>s.name||s.id;
const cWho=s=>({claude:"Claude",opencode:"opencode",pi:"Pi",agy:"Antigravity"})[s.chat]||s.agent||"Agent";
const tRepo=full=>String(full).split("/").pop();
const fKind=p=>{const e=String(p).split(".").pop().toLowerCase();return ["png","jpg","jpeg","gif","webp"].includes(e)?"image":["mp4","webm","mov"].includes(e)?"video":e==="pdf"?"pdf":"file"};
const fBase=p=>String(p).split("/").pop()||String(p);
const fLabel=p=>String(p).split(".").pop().toUpperCase().slice(0,5);
const fIcon=k=>({image:"image",video:"play",pdf:"file",file:"file"})[k]||"file";
const fURL=(id,p,dirs=[])=>`/api/term/${fKind(p)==="image"||fKind(p)==="video"?"media":"file"}?id=${encodeURIComponent(id)}&p=${encodeURIComponent(p)}`+(dirs.length?dirs.map(d=>"&d="+encodeURIComponent(d)).join(""):"");
const canonP=p=>String(p).replace(/^\/home\/[^/]+\//,"").replace(/^\/+/,"");
const si=k=>`<svg class="i" data-i="${k}"></svg>`;
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const J=JSON.stringify;
const c2={id:"t1",session:"ses_123",items:[{},{},{}],el:{classList:new CL(),querySelectorAll:()=>[]},side:{setAttribute(){}}};
let nodes=[];
c2.msgs={querySelectorAll:()=>nodes};
let mediaHtml="",mediaWrites=0,infoHtml="",infoWrites=0,countText="";
c2.sideMedia={get innerHTML(){return mediaHtml},set innerHTML(v){mediaHtml=v;mediaWrites++},scrollTop:0};
c2.sideInfo={get innerHTML(){return infoHtml},set innerHTML(v){infoHtml=v;infoWrites++}};
c2.sideCount={get textContent(){return countText},set textContent(v){countText=v}};
const figure=(p,d,kind)=>({dataset:{p,d:JSON.stringify(d||[]),id:"t1",name:fBase(p),kind},title:p});
const fileChip=(p,kind)=>({dataset:{cfile:p,kind},title:p});
const nA=figure("/home/u/chat/a.png",[],"image");
const nC=fileChip("/home/u/report.pdf","pdf");
nodes=[nA,nC];
chatSidePaint(c2);
const out={};
out.mediaWrites1=mediaWrites;
out.openable=mediaHtml.includes("data-fopen")&&mediaHtml.includes('data-p="/home/u/chat/a.png"')&&mediaHtml.includes("data-id=\"t1\"")&&mediaHtml.includes("report.pdf");
out.info=infoHtml.includes("opencode")&&infoHtml.includes("Checkout Bot")&&infoHtml.includes("ses_123")&&infoHtml.includes("is working");
out.count=countText;
out.hasDirInSig=chatSideSig([{id:"t1",p:"a.png",dirs:["/a"],name:"a.png",kind:"image"}])!==chatSideSig([{id:"t1",p:"a.png",dirs:["/b"],name:"a.png",kind:"image"}]);
c2.panelVer=(c2.panelVer||0)+1;
chatSidePaint(c2);
chatSidePaint(c2);
out.mediaWritesStable=mediaWrites;
out.infoWritesStable=infoWrites;
TS[0].state="wait";
chatSidePaint(c2);
out.mediaWritesAfterInfoChange=mediaWrites;
out.infoUpdated=infoHtml.includes("is waiting for you");
nA.dataset.d=JSON.stringify(["/tmp/other"]);
chatSidePaint(c2);
out.mediaWritesDirChange=mediaWrites;
out.dirShown=mediaHtml.includes("/tmp/other");
nodes=[nA,nC,figure("/tmp/clip.webm",["/tmp"],"video")];
chatSidePaint(c2);
out.mediaWritesAdd=mediaWrites;
out.videoShown=mediaHtml.includes("clip.webm")&&mediaHtml.includes("/tmp");
nodes=[];
chatSidePaint(c2);
out.mediaWritesEmpty=mediaWrites;
out.emptyShown=mediaHtml.includes("No media shared yet.");
out.countEmpty=countText;
console.log(JSON.stringify(out));
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout.strip())
        self.assertEqual(got["mediaWrites1"], 1, "first paint fills the shared media list")
        self.assertTrue(got["openable"], "media entries are openable buttons with the file identity")
        self.assertTrue(got["info"], "panel shows the current chat info")
        self.assertEqual(got["count"], " (2)", "shared media count is shown")
        self.assertTrue(got["hasDirInSig"], "the media signature includes resolution dirs")
        self.assertEqual(got["mediaWritesStable"], got["mediaWrites1"], "unchanged media list must not replace innerHTML")
        self.assertEqual(got["infoWritesStable"], 1, "unchanged info must not replace innerHTML")
        self.assertEqual(got["mediaWritesAfterInfoChange"], got["mediaWrites1"], "info refresh must keep the media list intact")
        self.assertTrue(got["infoUpdated"], "chat status changes are reflected in the panel info")
        self.assertEqual(got["mediaWritesDirChange"], got["mediaWrites1"] + 1, "a dirs change repaints the list")
        self.assertTrue(got["dirShown"], "the updated dirs are used")
        self.assertEqual(got["mediaWritesAdd"], got["mediaWritesDirChange"] + 1, "a new shared file repaints the list")
        self.assertTrue(got["videoShown"], "added media is listed")
        self.assertEqual(got["mediaWritesEmpty"], got["mediaWritesAdd"] + 1, "removing media repaints the list")
        self.assertTrue(got["emptyShown"], "an empty chat shows the empty state")
        self.assertEqual(got["countEmpty"], "", "the media count clears with the list")


if __name__ == "__main__":
    unittest.main()
