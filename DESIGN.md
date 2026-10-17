# Design

<!-- impeccable:design-schema 1 -->

## Identity

The Night-Ops Console: a dark private-monitoring surface with sharp red accents. Dominant surface near-black card on dark background, accent Trace Red #E60023 (active states tint #FF4D67 on red/10). Light mode mirrors the same structure on paper-white surfaces. Serif display greeting paired with mono readouts (rhythm, counts, tooltips); UI text is a neutral sans.

## Tokens

- Accent: `#E60023` (brand red), active tint `#FF4D67`, error text `#9e0a0a` light / `red-400` dark.
- Success: emerald-500 dot/pulse; warning amber; muted foreground for secondary text.
- Radius: cards `rounded-2xl`, pills `rounded-full`; borders `border-border`, surfaces alternate `bg-card` / `bg-background` / `bg-muted`.
- Type: serif display for page titles and the dashboard greeting; `font-mono tabular-nums` for rhythm, counts, chips, and tooltips.

## Components

- Sidebar: 272px (72px icon-only collapsed), Monitoring/System cards with count badges, red-tinted active row, icon-only theme/logout squares, instant custom mono tooltips (no native `title`).
- Dashboard header: big serif greeting, scheduler pill (Live/Paused + mono rhythm readout), status line right-aligned above the pill.
- Tables (ag-grid): bold default-text usernames with avatar or initial, status pills (Active green, Private amber, Session expired red), edit/delete icon actions.
- Sessions: monitor cards with slot bars (green live, red expired), target rows with Watching/Login-needed/Paused dots, Replace session button.
- Login: orbit world — rotating Instagram mark, od3 rail hero, kv3 terminal card, minimal pw3 header, dr2 meter rail; light/dark toggle with instant tooltip.
- Cycle page: per-monitor boxes each with own progress bar, target chips (done struck through, current pulsing green, queued grey), short English guide cards.

## Rules

- All user-facing copy in English. No fake statuses or events anywhere.
- Sidebar nav icons never change; tooltips stay instant custom pills.
- No CSP in dev; nothing in this file reaches production auth or scraping logic.
