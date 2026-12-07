# Browser Client (`web/`)

The frontend is a React + TypeScript single-page app built with Vite and CodeMirror 6. It compiles into `web/dist/`, which the gateway serves directly.

## Directory Layout

- [`web/src/api/`](../../web/src/api/) (re-exported via [`web/src/moot.ts`](../../web/src/moot.ts)) — Sole network layer:
  - [`types.ts`](../../web/src/api/types.ts) — REST & WebSocket domain types and normalizers.
  - [`client.ts`](../../web/src/api/client.ts) — Fetch wrapper, `ApiError`, `NetworkError`, and endpoint helpers.
  - [`events.ts`](../../web/src/api/events.ts) & [`messages.ts`](../../web/src/api/messages.ts) — Inbound WebSocket event parser and inbox/letter card validators.
  - [`socket.ts`](../../web/src/api/socket.ts) — Reconnecting `WorldSocket` with single-tab coordination (`?page=`) and presence grace handling.
  - [`guides.ts`](../../web/src/api/guides.ts) & [`format.ts`](../../web/src/api/format.ts) — Guide fetching and display helpers.
- [`web/src/components/`](../../web/src/components/) — Feature-organized UI components:
  - `auth/` — Login, OIDC/name step, passkeys, account menu, consent, logout/left screens.
  - `workspace/` — Main Play/Build shell (`Workspace.tsx`), responsive column layout & resizing (`LayoutMenu.tsx`), tab bar (`WorkspacePanes.tsx`).
  - `console/` — Transcript stream (`Console.tsx`), room/examine/prompt cards (`ConsoleCards.tsx`), command input with Tab completion and `;` eval mode (`CommandLine.tsx`), and direct-message cards/composer (`Letters.tsx`).
  - `objects/` — Object search/gallery/history (`ObjectBrowser.tsx`), single-object inspector (`ObjectView.tsx`), properties/verbs/forms (`PropRow.tsx`, `VerbItem.tsx`, `AddForms.tsx`, `ObjectControls.tsx`, `DeclaredForm.tsx`, `DeclarationsEditor.tsx`, `ValueEditor.tsx`), and clickable object chips (`ObjChip.tsx`, `Parts.tsx`).
  - `editor/` — Python verb editor (`VerbEditor.tsx`, `VerbControls.tsx`), plain/JSON text property editor (`TextEditor.tsx`), and cron/interval schedules (`ScheduleControl.tsx`).
  - `admin/` — World settings & core lock (`SettingsForm.tsx`), player management (`PlayerRow.tsx`), invites (`Invites.tsx`), and moderation reports (`Reports.tsx`).
  - `guide/` & `tasks/` — Embedded searchable Guide pane (`GuidePane.tsx`) and live Tasks pane (`TasksPane.tsx`).
  - `common/` — Shared icons, menus, confirmation hooks, status dots, and retry helpers.
- [`web/src/editor/`](../../web/src/editor/) — CodeMirror 6 integration (`CodeEditor.tsx`, `EvalLine.tsx`, Python syntax highlighting, server-backed diagnostics, and builtin/`this.` autocompletion).
- [`web/src/mock/`](../../web/src/mock/) — Complete in-browser mock server (`MockBase` → `MockAccounts` → `MockConsole` → `MockServer`) powering Vitest unit tests and `npm run dev:mock` without a backend process.

## Code Splitting & Performance Invariants

Vite splits the bundle deliberately so the initial screen (login and Play-mode console) loads fast, enforced automatically by [`buildChunk.test.ts`](../../web/src/buildChunk.test.ts) and [`editorChunk.test.tsx`](../../web/src/editorChunk.test.tsx):

- **Main chunk**: React, API client, auth screens, `Workspace`, `Console`, `CommandLine`, and `VerbEditor` shell (under 520 kB).
- **`editor-*.js`** ([`editorChunk.tsx`](../../web/src/editorChunk.tsx)): CodeMirror 6 and Python grammar, loaded lazily when a verb/text editor opens or a programmer types `;` in the command line.
- **`buildPanes-*.js`** ([`buildChunk.ts`](../../web/src/buildChunk.ts) / [`buildPanes.ts`](../../web/src/components/buildPanes.ts)): `ObjectBrowser`, `GuidePane`, and `TasksPane`, loaded on demand when entering Build mode or prefetched while idle for programmers.
- **Admin & Account dialogs**: `AdminPane`, `Passkeys`, and `RemovePassword` are lazy-loaded only for users who open them.

## Layout, Mobile Viewport, and Accessibility

- **Play vs. Build mode**: Play mode centers the console with adjustable reading width; Build mode reveals side panes in 1, 2, or 3 resizable columns based on viewport width (`layout.ts`).
- **Mobile keyboard handling** ([`viewport.ts`](../../web/src/viewport.ts)): tracks `visualViewport` height and sets `data-keyboard="open"` / `data-short` on `:root` so non-essential chrome collapses cleanly above virtual keyboards while preserving safe-area padding (`--home-bar`).
- **Copy enforcement**: [`writing.test.ts`](../../web/src/writing.test.ts) parses every non-test TypeScript/TSX file via the TypeScript compiler AST and checks every player-facing string against [`docs/writing.md`](../writing.md).
