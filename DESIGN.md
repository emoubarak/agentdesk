---
name: agentdesk
mode: operate
colors:
  bg-canvas: { light: "#f5f5f6", dark: "#141414" }
  bg-sidebar: { light: "#efeff1", dark: "#141414" }
  bg-surface: { light: "#ffffff", dark: "#1a1a1a" }
  bg-recessed: { light: "#f1f1f3", dark: "#181818" }
  bg-control: { light: "rgba(20,20,20,0.06)", dark: "rgba(255,255,255,0.07)" }
  border-hairline: { light: "rgba(20,20,20,0.075)", dark: "rgba(255,255,255,0.065)" }
  border-strong: { light: "rgba(20,20,20,0.13)", dark: "rgba(255,255,255,0.11)" }
  text-primary: { light: "#1c1c1e", dark: "#f2f2f2" }
  text-secondary: { light: "#5f5f64", dark: "#a3a3a7" }
  text-faint: { light: "#6c6c71", dark: "#8c8c91" }
  action-primary: { light: "#1a1a1a", dark: "#f0f0f0" }
  action-primary-ink: { light: "#ffffff", dark: "#141414" }
  accent: { light: "#0071e3", dark: "#2f8fff" }
  ok: { light: "#1f8a4c", dark: "#4cc38a" }
  warn: { light: "#b25e09", dark: "#e8a13d" }
  danger: { light: "#cc2f27", dark: "#ff6b63" }
  violet: { light: "#6b4fc4", dark: "#b392f0" }
typography:
  body: "InterVar, -apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Segoe UI', system-ui, sans-serif"
  mono: "ui-monospace, 'SF Mono', Menlo, monospace"
  weights: [400, 500, 600]
  scale: "title 26/600, section 15/600, body 14/400, row title 14/500, meta 12/400-500"
spacing: [4, 8, 10, 12, 14, 16, 20, 24, 32]
radii:
  control: "8px"
  card: "14px"
  modal: "16px"
  chip: "6px"
icons: "inline Lucide-style SVG · 1.6px stroke · 14/16px · currentColor"
---

# Design System: agentdesk

## North Star
A calm workbench: neutral chrome, dense but scannable rows, one place where color carries meaning (the live terminal and agent state, project avatars, calendar categories).

## Chrome vs Moments
- **Chrome (95 %)**: one neutral ramp per theme (light canvas `#f5f5f6`, surface `#ffffff`; dark canvas `#141414`, surface `#1a1a1a`), borders 6.5–13 % opacity, zero shadows on cards, primary action solid neutral (light: black/white, dark: light/black).
- **Moment signature**: the terminal and chat view (theme-following panel with its own accent, link, code and strong colors; live xterm output stays dark) and real GitHub avatars; calendar event dots keep their category color.

## Token Intent (when to use / never)
- `action-primary`: one solid neutral action per view (New issue, New event, Save, Send). Secondary and ghost actions stay quiet.
- `accent`: links, focus ring, active nav mark, working-agent pulse, selected filter. Never as a background wash on cards or rows.
- `ok` / `warn` / `danger` / `violet`: real state only (agent waiting, CI failed, overdue, Browsie task), as dot, text or a quiet tinted chip. Never decorative.
- `mono`: terminal, code, paths, tokens; never on labels.

## Controls & Components
- Buttons: 32 px (40–44 touch), radius 8, weight 500. Pickers: one theme-matched popover (`.pick`) replacing every native select; date/time keep native inputs.
- Rows: flat list items inside one surface panel separated by hairlines (no nested cards, no colored left stripes). Status and owner are quiet text pickers with a state dot.
- Chips: radius 6, neutral; filters toggle with text contrast + accent border, not colored backgrounds.

## References Measured (2026-12-28)
- `openbot-hub/openbot` `packages/brand/src/tokens.css`: canvas `#141414` / `#1a1a1a`, surface `#212121`, raised `#242424`, borders `rgba(255,255,255,.035)`/`.045`, action `#f0f0f0` ink `#141414`, text `#ffffff`/`#dcdcdc`/`#979797`.
- `shadcn-ui/ui` `apps/v4/app/globals.css`: token-only palette, radius scale, `--muted-foreground` for metadata, single `--primary`/`--primary-foreground` pair.

## Non-negotiable Don'ts
- Zero raw color or font-family outside the token blocks (`:root`, `[data-theme]`, dark media block).
- Zero Unicode glyph or emoji as a UI icon; zero native `<select>` or visible file input.
- Zero uppercase + tracked eyebrows, zero weight 800/900, zero em-dash in UI copy, no "A · B · C" chains as design.
- Zero card-in-card, zero colored left stripe, zero shadow on dark cards.
- Text stays readable: muted and faint text are calibrated to at least 4.5:1 on canvas and card, both themes; nothing below 12 px.
