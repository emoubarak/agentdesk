# Chat view open-canvas before / after

Captured with headless Chrome against the synthetic demo instance (4 terminals, chat conversation, done status), at 1440x900 and 390x844 (touch), in light and dark themes, plus the hub iframe (`in-hub`) at 1440x900.

| View | Before | After |
| :--- | :--- | :--- |
| 1440 light | [before-1440-light.png](before-1440-light.png) | [after-1440-light.png](after-1440-light.png) |
| 1440 dark | [before-1440-dark.png](before-1440-dark.png) | [after-1440-dark.png](after-1440-dark.png) |
| 390 light | [before-390-light.png](before-390-light.png) | [after-390-light.png](after-390-light.png) |
| 390 dark | [before-390-dark.png](before-390-dark.png) | [after-390-dark.png](after-390-dark.png) |
| Hub iframe (1440 dark) | [before-hub-1440-dark.png](before-hub-1440-dark.png) | [after-hub-1440-dark.png](after-hub-1440-dark.png) |

Checked in the captures and DOM measurements:

- Chat header: single line at 1440 (tabs scroll inside their own strip, action buttons fit) and at 390 (compact selector truncates the title, no overlap between the selector, view toggle and ghost actions; no horizontal page overflow).
- Floating composer: `pointer-events: none` bottom wrapper over a soft canvas fade, `auto` on the card, theme shadow token, no top divider; desktop stays one row (`flex-wrap: nowrap`) and narrow touch switches to wrap (`flex-wrap: wrap`) with 44px controls and 16px input.
- Inline statuses: green dot + "Done 3 h ago" (no tinted full-width card, no repeated model name); quiet/waiting state is inline as well.
- Hub iframe: `.in-hub` hides the brand and theme rows without clipping the chat header or composer.

The first pass revealed the 390px selector overflowing under the view toggle because its "1 waiting" badge was never shrinking; the after captures include the compact-header fix (hidden count badge in chat mode, truncating title, non-wrapping controls, hidden long notification prompt on narrow chat headers).
