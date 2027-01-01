# Product: agentdesk

## Surface & Mode
- Platform: web (desktop 1440, mobile 390 / tactile 448, iframe in the hub)
- Mode: Operate (daily cockpit: triage, run agents, read the calendar)

## Users & Job
- Primary user: a solo developer running agents across many GitHub accounts and projects from one PC.
- Core job: in one glance know what needs a decision, what an agent is doing, and what is due today, then act (open, assign, run, close).
- Day-1 experience: a calm empty list with one clear next step per view ("New issue", "Run Claude", "New event"); nothing looks broken at zero.

## Mental Model (<= 4 objects)
1. Issues: all open issues across accounts, triaged by owner, status, priority and due date.
2. Calendar: deadlines, your moves, agent checks and routines, today first.
3. Terminals: live tmux terminals for any CLI agent, with task state; they open in the Chat view, where every decision is taken, and keep the terminal view one click away.
4. Projects (sidebar): every GitHub account and cloned repository, searchable; settings at the foot.

## Real Volume & Constraints (measured 2026-12-28 on the live instance)
- 293 open issues, 60 repositories across 9 accounts (25 repos carry issues; 2 accounts and 57 repos hidden by default).
- 5 to 7 live terminal sessions during the refonte (opencode, Antigravity), 53 calendar events over two months, 3 agent pull requests.
- Views: All issues (list / board), project and account pages, Calendar (agenda, day, week, month, 6 months),
  Terminals (tmux + xterm.js + Chat), To push, optional Agent loop, Settings dialog, issue / event / repository dialogs.
- Preserved capabilities: every action, shortcut, endpoint and keyboard path of v1 stays reachable; zero build step, stdlib server.
- Cut or folded from primary view: filters stay in the right rail (mobile: above the list); advanced agent-loop
  models, guards and repair terminals live on their own tab; hidden accounts/repos stay behind "Show / hide projects".

## Surfaces
- Standalone page and iframe embedded in the hub (`in-hub`: hub owns the frame and theme; no section hidden besides brand/theme row).
- Touch: 44 px targets, bottom tab bar, composer with dictation; keyboard: `/`, `n`, Ctrl+B, F2, Escape.
