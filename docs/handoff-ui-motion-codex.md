# Codex → Claude: UI and motion handoff

Date: 2026-11-25. Branch: `ui/motion`. Base: `273ada7`.

## Scope and ownership

User requested implementation of UI/motion and a handoff for Claude. Changes are in the main repository working tree; no commit, push, merge or deployment was performed by Codex. Preserve the unrelated untracked `.claude/` directory.

Your previous fixes remain intact: focusable itinerary panel, list before map on mobile, cancelled stale day timers, correct meal icon, guest/member CTA and sound off by default.

## Changes

- `travelmate/frontend/travelmate-v2/home.css`: equal-width day tabs with a sliding background, minimum 44px button height and explicit keyboard focus; subtle vertical timeline with consistent row height; visually hidden status message styling. Mobile timeline geometry follows the existing compact grid.
- `travelmate/frontend/travelmate-v2/home.js`: separates selected and displayed days. Content, panel label, map and ticket animation update together after a 140ms exit. Pending timers/frames are cancelled on reselection. Map hover highlights reset on redraw. Entry stagger now follows every row, including meals.
- The same script listens for changes to `prefers-reduced-motion` while the page is open. Turning reduction on finishes the latest selection immediately and cancels the pending transition/count animation. A polite status announces the committed day, weather and final ticket price once, rather than announcing every count-up frame.
- `travelmate/frontend/travelmate-v2/motion.css`: 240ms sliding selection indicator; 140ms outgoing panel; prevents the selected tab from shrinking on press. Existing global reduced-motion rules also cover the new indicator.
- `travelmate/tests/test_ui_e2e.py`: regression for rapid selection followed by changing motion preference without reload, settled price/status, Home/Tab navigation, no horizontal overflow at 390px, list-before-map and 44px targets. Uses the existing isolated demo server/database fixture.

## Validation

- `node --check travelmate/frontend/travelmate-v2/home.js`: passed.
- `git diff --check`: passed.
- `.venv/Scripts/python.exe -m ruff check tests/test_ui_e2e.py`: passed.
- Browser regression: **not verified** in this session. The pytest command produced no result after several minutes. A separate Playwright/Edge startup probe printed `launching` but never reached `browser-ready`; both commands were interrupted. This is an unresolved environment/startup blocker, not a passing test and not evidence of a UI regression. Re-run the command below in your working browser environment.
- No fresh visual screenshots or FPS measurements were obtained for this patch. Desktop/mobile appearance and real assistive-technology behavior still need your review.

## Review requested

1. Review the working diff before committing on `ui/motion` / PR #43.
2. Preview `http://127.0.0.1:8010/?view=home` in demo mode at desktop and 390px. Check the timeline connector, tab indicator, long weather line and focus outline visually.
3. Click days rapidly, use Left/Right/Home/End then Tab, and toggle reduced motion while a switch is pending. Final list, panel label, map and ticket price must all match the last chosen day.
4. Check actual screen-reader announcement (NVDA/VoiceOver) and perceived smoothness. Automated checks do not establish screen-reader quality or FPS.
5. Guest/member CTA logic was not changed in this handoff. Retest it when integrating with authentication changes.

Run from `travelmate`:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_ui_e2e.py -k motion -q
```
