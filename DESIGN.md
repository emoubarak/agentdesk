---
name: agentdesk
mode: operate
colors:
  bg-rail: { light: "#f5f5f5", dark: "#050505" }
  bg-canvas: { light: "#fcfcfc", dark: "#09090b" }
  bg-sidebar: { light: "#f5f5f5", dark: "#050505" }
  bg-surface: { light: "#f1f1f2", dark: "#121215" }
  bg-recessed: { light: "#f2f2f4", dark: "#0e0e11" }
  bg-control: { light: "rgba(9,9,11,0.06)", dark: "#1b1b1f" }
  border-hairline: { light: "rgba(9,9,11,0.08)", dark: "rgba(255,255,255,0.08)" }
  border-strong: { light: "rgba(9,9,11,0.15)", dark: "rgba(255,255,255,0.15)" }
  text-primary: { light: "#09090b", dark: "#fafafa" }
  text-secondary: { light: "#52525b", dark: "#a1a1aa" }
  text-faint: { light: "#63636e", dark: "#82828c" }
  action-primary: { light: "#09090b", dark: "#fafafa" }
  action-primary-ink: { light: "#fafafa", dark: "#09090b" }
  ok: { light: "#15803d", dark: "#22c55e" }
  warn: { light: "#b45309", dark: "#f59e0b" }
  danger: { light: "#dc2626", dark: "#ef4444" }
  violet: { light: "#6b4fc4", dark: "#b392f0" }
typography:
  body: "'Geist', -apple-system, BlinkMacSystemFont, 'Segoe UI', system-ui, sans-serif"
  mono: "'Geist Mono', ui-monospace, 'SF Mono', Menlo, monospace"
  weights: [400, 500, 600]
  scale: "title 24/600, section 13.5/600, body 14/400, row title 14/500, mono meta 12/400-500"
spacing: [4, 8, 10, 12, 16, 20, 24, 32]
radii:
  control: "8px"
  surface: "12px"
  modal: "14px"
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
- Chat turn hierarchy: the answer is the only text in a card; progress written between actions is smaller muted text without a card; reasoning is always a folded "Thinking" row among the actions. Never label a progress note as thinking.
- Terminal chat view follows the open-canvas rule: no divider bars; the header and composer float over soft canvas fades (pointer-events none wrapper, auto on controls), header actions are ghost, ended/quiet states use an inline dot with short text, and the working indicator is inline and stops under `prefers-reduced-motion`. On narrow touch screens the chat header shows a single truncating terminal selector beside the view toggle and icon actions (before/after captures in `docs/chat-open-canvas/`).
- Decision card (Chat): a window the agent opens (question, permission, plan, menu) replaces the composer, never adds to it: title and state dot, text, one full-width row per choice, one text field for an own answer, then the remaining keys as quiet buttons with the action that moves on in accent at the right. A screen that cannot be read is shown as it is, in mono, with a row of keys. What is approved is shown whole; if it cannot be, the number of missing lines comes first, in the warning color. Nothing in the Chat sends to the terminal view. While the same question stays open, only what changes in it is redrawn (a countdown): scroll, selection, press and text in progress stay.

## References Measured (2026-12-28)
- `openbot-hub/openbot` `packages/brand/src/tokens.css`: canvas `#141414` / `#1a1a1a`, surface `#212121`, raised `#242424`, borders `rgba(255,255,255,.035)`/`.045`, action `#f0f0f0` ink `#141414`, text `#ffffff`/`#dcdcdc`/`#979797`.
- `shadcn-ui/ui` `apps/v4/app/globals.css`: token-only palette, radius scale, `--muted-foreground` for metadata, single `--primary`/`--primary-foreground` pair.

## Non-negotiable Don'ts
- Zero raw color or font-family outside the token blocks (`:root`, `[data-theme]`, dark media block).
- Zero Unicode glyph or emoji as a UI icon; zero native `<select>` or visible file input.
- Zero uppercase + tracked eyebrows, zero weight 800/900, zero em-dash in UI copy, no "A · B · C" chains as design.
- Zero card-in-card, zero colored left stripe, zero shadow on dark cards.
- Text stays readable: muted and faint text are calibrated to at least 4.5:1 on canvas and card, both themes; nothing below 12 px.
