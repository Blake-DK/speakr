# The studio fork

This repository is a fork of [Speakr](https://github.com/murtaza-nasir/speakr)
with one add-on, **studio**, kept apart from upstream's code so that new
upstream releases merge cleanly. Speakr's own documentation is in
[README.md](README.md) and [docs/](docs/); everything below is about the fork.

The fork is published under the same licence as Speakr, the GNU AGPL v3
([LICENSE](LICENSE)). The Projects page links here, so the people who use a
site running this code can get its source.

## What the add-on adds

- `/studio`: the Projects page, linked from a Projects button in the top bar
  of every page. A project is a film or production: its recordings,
  materials (PDF, PowerPoint and image files) and voice references (examples
  of how it should sound) together, shared with the people its owner picks.
- On a project's page, the project's name opens the project switcher: the
  person's projects, the most recently opened first, with a filter box once
  there are more than seven. The Projects page uses the same order. When a
  person last opened each project is kept per person on the server
  (`studio_project_visit`), so every device shows the same order.
- The recordings page's own address is `/studio/recordings`; `/` shows it too
  (see "One address" below).
- Right after signing in, the recordings page's address opens the Projects page.
  With `STUDIO_LANDING_FROM_OUTSIDE=true` the bare address (`/`) also does so
  when it is typed, a bookmark or a link from another site (off by default:
  Speakr's own browser tests open `/` that way and expect the recordings
  page). A link inside the app, a reload, any other path and any query string
  still show Speakr's recordings page; the Projects page links there too ("All
  recordings"). The rule is in `src/studio/landing.py`.
- With single sign-on on and password sign-in off, the sign-in page goes on to
  the provider by itself (see "Signing in" below).
- With `STUDIO_SITE_URL` set to the address of the storyboards and tasks site, a
  project's page links to the same project there (Storyboards, Tasks). Off by
  default. The site decides for itself what the person may see
  (`src/studio/site_links.py`).
- An API token with the right scopes reads and changes projects, recordings,
  materials, documents, chats and voice references, so that another site can be
  the pages and this app the engine (see "What another site can do with a key"
  below). Everything not listed there stays closed to scoped tokens
  (`tests/test_studio_read_scope.py`).
- "What to share": on Speakr's recorder, "System audio" and "Microphone +
  system" first show a short dialog that says what to pick in the browser's
  share dialog on this computer and browser (Entire Screen with "Share system
  audio", or a tab with its audio switch on), then the browser asks. Continue,
  Cancel (reported as a cancelled share) and "Don't show this again" (kept in
  the browser). It wraps `navigator.mediaDevices.getDisplayMedia` from
  `static/js/studio/main-page.js` and uses Speakr's own capability check
  (`static/js/modules/utils/platform.js`); the logic is in
  `static/js/studio/share-help.js`, tested by `share-help.test.js` with
  Speakr's Vitest suite.
- A project's Chats tab: chats with a language model (Claude through
  Anthropic's SDK, or GPT through OpenAI's Responses API), and eight guided
  workflows (marketing scripts, campaign bundle, investor materials,
  planning, script coverage, pitch deck, press kit, competitor comparison
  with web research). See "The chats" below.
- A project's Documents tab: answers saved from a chat and documents written
  there, which the model reads as project knowledge in every chat, each
  downloadable as Markdown, Word, PDF or PowerPoint slides. See "The
  documents" below.
- "Generate an image" on the Materials tab: poster concepts and social
  visuals from OpenAI's image API, stored as materials.
- `/studio/settings` (site admins only, linked from the Projects page): each
  provider's model, on or off, its live model list and a connection test,
  and the image model.
- `GET /api/studio/health`: `{"status": "ok"}`, for monitoring.
- `whisper/`: a Whisper transcription service for Intel Arc (and NVIDIA) GPUs
  with an OpenAI-compatible route, which Speakr reaches through its `openasr`
  connector. See [whisper/README.md](whisper/README.md).

### How a project uses Speakr

- Speakr's Folders feature must stay on (Admin, System settings, "Folders"):
  while it is off, Speakr puts new recordings in no folder, so none reaches its
  project, and a folder's hints do not apply. A new database has it off.
- Each project has a Speakr folder of its own, owned by the project's owner.
  Recordings added on the project page go into it through Speakr's own upload
  route, so Speakr's queue transcribes them. The project's transcription
  hints are the folder's hotwords and initial prompt.
- "Teams transcript" on a finished or failed recording (for whoever may edit it)
  replaces its transcript with a Teams meeting transcript downloaded as
  .vtt, with each speaker's name (`static/js/studio/teams-transcript.js`).
  It is saved through Speakr's own transcript route
  (`/recording/<id>/update_transcript`), which also writes the summary again.
  The transcriber cannot tell voices apart, so this is how a Teams meeting
  gets real speakers.
- Sharing a project creates a Speakr group for it (the owner as group admin,
  each person added as a member) and makes the folder that group's folder,
  so Speakr shares the folder's recordings with the group itself. This needs
  `ENABLE_INTERNAL_SHARING=true`. Removing a person ends their membership and
  takes the recordings they added out of the folder; removing the last
  person makes the project private and deletes the group. When someone deletes
  the group in Speakr's screens, Speakr deletes the group's folders with it; a
  project's folder goes back to its owner first (`keep_folders_of` in
  `src/studio/sharing.py`), so the project becomes private and keeps its
  recordings.
- Who sees a project: its owner; the people on its People list who are still
  members of its group; and site admins. Everyone else gets "not found".
  Changes made to the group in Speakr's group screens can narrow that list,
  never widen it. A project lists only the recordings Speakr lets the viewer
  open, and says how many others it holds and whose they are. The rule is in
  `src/studio/access.py`.
- Site admins see every project, but Speakr opens a recording only to its
  owner and the people it is shared with. With
  `STUDIO_ADMINS_SEE_RECORDINGS=true` (off by default) every project keeps a
  Speakr group and group folder, private projects included, and every site
  admin other than the owner is a member of each project's group, so Speakr
  shares the folder's recordings with them read-only and keeps that in step
  (`src/studio/admin_access.py`). The memberships it makes are recorded in
  `studio_admin_grant` and taken back exactly: when someone stops being an
  admin (after the request that changed it, or before their next request),
  and for everyone when the setting goes off (at the next start, which also
  makes a project with an empty People list private again). The owner and the
  people on the People list are told on the project page. Being in the group
  also lets an admin add recordings of their own to the project. Needs
  `ENABLE_INTERNAL_SHARING=true`; without it the rule waits.
  The rule never takes a request down. If giving an admin their memberships
  fails, the change is rolled back, the error is logged, and the request goes
  on as if the rule had not run (the next request tries again). If taking
  access back from someone who is no longer an admin fails, the change is
  rolled back, the error is logged, and that person's requests are refused
  with a plain 503 until the take-back succeeds, so a former admin never
  keeps reading because of the error. A request that needs no take-back is
  never refused.
- Materials are stored through Speakr's storage service (local disk or S3)
  under `studio/materials/`. Accepted: PDF, PPTX, PNG, JPG, WebP and GIF, up
  to 30 MB each, checked by their first bytes as well as their names.
- When Speakr deletes a folder, group, recording or account, the studio rows
  that point at it are let go of in the same transaction
  (`src/studio/cleanup.py`).

### The chats

- A chat belongs to its project (`studio_chat`, `studio_message`). Everyone
  who sees the project sees its chats and may write in them; the chat's
  maker or the project's owner renames and deletes it.
- Keys come from the environment only, never the database or a page:
  `STUDIO_ANTHROPIC_API_KEY` and `STUDIO_OPENAI_API_KEY`. A provider without
  a key shows as unavailable. Models: `STUDIO_CLAUDE_MODEL` (default
  `claude-opus-5-5`) and `STUDIO_OPENAI_MODEL`, unless an admin picks another
  on the settings page (`studio_setting`, nothing secret in it).
- An answer streams as Server-Sent Events from a generator that holds its own
  app context, as Speakr's own chat does. One answer at a time per chat:
  the chat is held while an answer is written (a second send gets 409) and
  let go when it ends, or two minutes after a worker died. Stop, or a lost
  connection, keeps what was written so far, marked "(stopped)". A provider
  error is kept in the chat (role `error`), never sent to a provider.
- A message can carry the project's materials (PDF and images as files, slide
  decks as their text) and the transcripts of its recordings that the sender
  may open, up to 20 attachments and 20 MB. When the history goes to a
  provider, each attachment is read again with the access of the person
  sending that turn; one they may not open, or that is gone, becomes a
  one-line note.
- The system prompt: the project's name, logline and notes, the workflow's
  instructions, the project's saved documents (a 16,000-character budget,
  the most recently changed first, older ones by title only) and its voice
  references the sender may open (a 12,000-character budget), each of which
  the person can leave out with the context bar. Prompts and workflows are in
  `src/studio/workflows.py`.
- With web research on, the pages an answer cites are listed under it
  ("Sources"). The web search tool with dynamic filtering (the one used,
  `web_search_20260209`) gives no citations, so when an answer cites nothing
  the pages the search found are listed instead (at most 8), under "Web
  pages the search found".
- Model answers are Markdown, shown through Speakr's own safe renderer
  (`static/js/markdown-safe.js`), with images dropped and links opened in a
  new tab.

### The documents

- A document belongs to its project (`studio_document`): a title and Markdown
  text, typed in on the Documents tab or saved from a chat answer with "Save
  as document" (the answer's text without a "(stopped)" mark; the document
  takes the chat's kind, a plain chat or the workflow it came from).
  Everyone who sees the project reads its documents, makes new ones and
  changes any of them; the document's maker or the project's owner deletes
  it. Documents go with their project; a deleted account's documents in
  other people's projects stay, with no name on them.
- Two people can have a document open at once. A save names the version it
  was opened at (`updated_at`); when the document changed in between, the
  save is refused (409), the message names who changed it, and the editor
  keeps the person's text.
- Downloads (`src/studio/export.py`): Markdown is the text as saved; Word goes
  through upstream's own converter (`src/services/document.py`); PDF through
  WeasyPrint (the Markdown as HTML, cleaned with `bleach` to an allow-list,
  rendered with a URL fetcher that refuses every address, `file:` included;
  the fonts are the image's own DejaVu); slides through python-pptx, every
  `#` or `##` heading starting a slide. Images are taken out of the text
  before every conversion but Markdown, so no converter fetches an address
  written into a document. WeasyPrint's system libraries (pango, harfbuzz,
  fontconfig, a font) come from `Dockerfile.studio`.

### Generated images

- `POST /api/studio/projects/<id>/images` with a prompt, a shape
  (`1024x1536` poster, `1024x1024` square, `1536x1024` wide) and a quality
  (low, medium, high), for everyone who may add materials. The PNG is stored
  as a material through the same checks as an upload, named after the
  prompt.
- The key is `STUDIO_OPENAI_API_KEY`; image generation follows GPT's switch on
  the settings page. The model is the settings page's image model (picked
  from the key's live list of image models), else `STUDIO_OPENAI_IMAGE_MODEL`,
  else `gpt-image-2.6-flare`. The sizes and qualities are the ones every
  current GPT Image model accepts. Without a key the button says why and
  nothing is sent. The route answers with the request's token counts.

## Where it lives

| path | what |
|---|---|
| `src/studio/` | blueprint, access rule, sharing, the administrators' rule, materials, voice references, chats and their providers (`providers/`), workflows, documents and their exports, generated images, strings, database tables (`studio_*`), schema steps |
| `templates/studio/`, `static/js/studio/` | the add-on's pages |
| `static/locales-studio/` | the add-on's interface strings |
| `tests/studio/` | the add-on's tests (run with upstream's suite) |
| `whisper/` | the transcription service |
| `Dockerfile.studio` | the app image: upstream's lite image, built from a copy of this repository with the name written in (below), + the add-on's extras |
| `src/studio/brand.py`, `src/studio/rebrand.py`, `src/studio/icons/` | the name ScriptBot, the source link, and the rewrite of upstream's files for the image (see "The name") |
| `scripts/studio_icons.py` | draws `src/studio/icons/` |
| `requirements-studio.txt` | the add-on's own Python packages, pinned with hashes |
| `.github/workflows/studio-publish.yml` | builds, tests and publishes both images; on a pull request that touches the app's image, builds and tests that one only |

Upstream files the add-on touches, each in one marked block:

- `src/app.py`: registers the studio blueprint, and replaces upstream's
  `_app_version` with the asset version, also where upstream keeps a copy for
  its page scripts (see "The asset version" below);
- `src/models/__init__.py`: imports `src.studio.models`;
- `src/api/auth.py` (`sso_login`): what the request to the provider says
  (see "Signing in" below);
- `src/api/recordings.py` (`index`): the recordings page's address
  `/studio/recordings`, one line. `url_for` gives it in the image only, where
  the rewrite moves the line (see "One address" below);
- `templates/components/header-controls.html`: the Projects button;
- `src/api/groups.py` (`delete_team`): a project keeps its folder when its
  group is deleted;
- `src/tasks/processing.py` (`transcribe_with_connector`): a Teams transcript
  sent with the upload is used as it is, instead of a transcription service
  (`src/studio/teams_upload.py`);
- `templates/index.html` (Speakr's main page): one line at the end of the
  body that includes `templates/studio/main_page.html`, the studio's settings,
  texts and stylesheet on that page. Upstream offers no hook for a script
  there: its theme slots are inside the Vue app, where a script tag does not
  run;
- `static/js/app.modular.js`: one line that imports
  `static/js/studio/main-page.js`. Upstream's image bundles the page scripts
  (`scripts/build_js.sh`), and what the app's module imports is in that bundle.
- One marked line each, for "No placeholder speaker" (below), every one a call
  into `src/studio/speaker_view.py` or `static/js/studio/speaker-view.js`:
  `src/transcription_prompts.py` (`format_transcription_for_llm`),
  `src/utils/transcript_render.py` (`render_segments`),
  `src/services/recording_chat.py` (`_marked_transcript`: no "Unknown" when no
  segment has a speaker; the list of speakers; the segments of a chat's
  message), `src/api/shares.py` (`public_transcript`),
  `static/js/app.modular.js` (`displayTranscription`, and the import),
  `static/js/modules/composables/ui.js` (`getDisplayedTranscription`, and the
  import), and the Follow player button's `v-if` in
  `templates/components/detail/desktop-transcription-panel.html` and
  `mobile-transcript-panel.html` (every timed transcript, not only one with
  speakers).
- One marked line or two each, for "An administrator acts as the owner"
  (below), every one a call into `src/studio/admin_owner.py`:
  `src/services/recording_access.py`, upstream's one access rule (seeing a
  recording, every effect on it, and what may be granted when sharing it),
  `src/services/folder_assign.py` (an upload into a project's folder),
  `src/api/recordings.py` ("From others", the page flags of the list and the
  detail, the recording's own notes), `src/models/recording.py` and
  `src/services/recording_state.py` (the recording's own notes, and the site's
  account's marks and tags), `src/services/search_v1.py`, `src/api/api_v1.py`,
  `src/services/embeddings.py` and `src/services/inquire_agent.py` (search and
  questions over every recording),
  `src/services/reprocessing.py` (the owner's prompt),
  `templates/modals/unified-share-modal.html` (no public links), and
  `docs/admin-guide/audit-log.md` (the studio's events).
- One marked line or two each, for "What another site can do with a key"
  (below), calls into `src/studio/engine.py`: `src/services/folder_assign.py`
  (a project's folder is the project's to decide) and
  `src/services/recording_merge.py` (recordings of several people in one
  project).
- One marked line or two each, for the scope `manage` ("Running the site with a
  key", below): `src/models/api_token.py` (its name), `src/api/tokens.py` (who
  can make such a token) and `templates/account.html` (its box, for
  administrators).
- Upstream's tests that read the whole code, each with a marked line where the
  add-on is an exception they ask to be listed: `tests/test_route_rules.py`
  (the studio's routes have tests of their own), `tests/test_folder_assign_owner.py`
  (a project's folder is not a recording's), `tests/test_reused_handlers.py`
  (the upload route uses Speakr's own upload), and
  `tests/test_rendered_field_server_html.py` and
  `tests/test_innerhtml_template_sinks.py` (where a chat's answer is made
  safe). `tests/e2e/test_silence_warning_ui.py` has one marked line that skips
  the "What to share" dialog. `tests/conftest.py` switches "An administrator acts as the owner" off
  for upstream's tests; the add-on's own switch it on.

Rules:

- No column on an upstream table; studio tables point at upstream rows by id.
- No other upstream file is edited, upstream's locale files and workflows included.
  The copy that the image is built from is rewritten for the name and for the
  recordings page's address (see "The name" and "One address"); this
  repository's copy never is.
- Studio strings are looked up with `st()` / `studio_t()`, never `t()`:
  upstream's tests read every `t('...')` call as a key of upstream's locale files.
- `db.create_all()` creates the studio tables but never changes one that
  exists. A later change to a studio table (a column, an index) is a step in
  `src/studio/schema.py`: it runs once per database at start-up, right after
  upstream's own migrations, and is recorded in `studio_schema_step`.
- Upstream's image has no `apt`, `pip` or `bash`, and the studio's keeps none:
  `Dockerfile.studio` installs what the add-on needs in a stage of its own, on
  the same pinned base (`tests/studio/test_image_recipe.py` compares the two),
  and copies the installed files.
- The add-on's Python packages are in `requirements-studio.txt` (installed by
  `Dockerfile.studio`). Upstream's test run does not install them, so tests
  that need one skip there; `studio-publish.yml` runs `tests/studio` inside the
  built image, where they are installed.

## Branches, releases, upstream

- `master` is upstream's branch and is never committed to.
- `main` is the fork: an upstream release tag plus the add-on.
- Only upstream release tags are merged into `main`:

  ```bash
  git fetch upstream --tags
  git merge vX.Y.Z
  ```

- A fork release is tagged `v<upstream version>-studio.<n>`, for example
  `v0.12.17-studio.27`; `<n>` counts on over upstream's releases. The tag starts `studio-publish.yml`, which publishes
  `ghcr.io/<owner>/speakr-studio:<version>` and
  `ghcr.io/<owner>/speakr-whisper-arc:<version>` from GitHub-hosted runners.
- After each deploy, the pages are looked at in a browser that already
  holds the files of the release before (any browser that has used the
  site), because checks made from the server cannot see what a browser's
  stored files do to a new page. In that browser, at about 1280 px and at
  390 px wide: Projects, each tab of a project, one chat and one document
  opened (nothing sent or saved), Chat settings, `/` and `/account`. For
  each: no error from the site's own scripts in the console, no element
  marked hidden that shows, no string key in the text, no sideways scroll,
  the project's name on one line where it fits, and at 390 px no title of a
  list row narrower than about 120 px (measure the title element's width;
  a title squeezed beside its buttons reads a few letters to a line). Check
  the six UI themes at 390 px too (set `data-ui-theme` and the theme's
  stylesheet in the open page only; `speakrApplyUiTheme` saves the choice).
  The document editor at 390 px must show Close and Save without scrolling.
  On a project page, every
  `/static/` script and stylesheet should equal the server's copy: fetch it
  as the page has it, and once more with another `v` and
  `cache: 'no-store'` (the worker lets that through), and compare.
  With the chat's context bar open and one long-titled recording attached
  to an unsent message, at about 1700, 1270 and 390 px: no studio element
  whose text is wider than its box unless the box cuts it off on purpose
  (an ellipsis or an overflow of its own), and no two items of a list whose
  boxes overlap; the attached item is taken off again and nothing is sent
  (tests/e2e/test_studio_layout_ui.py does the same on made-up data).
  On every page of the pass, at both widths: the tab's title and the
  visible text hold no "Speakr" (About's licence line excepted) and the
  page holds no link to github.com (that line's and the share page's
  Source code link excepted).

## The asset version

Upstream's templates put `app_version` on every script and stylesheet
(`?v=`), on the service worker's address (`/sw.js?v=`) and on the locale
files. Upstream's service worker (`static/sw.js`) answers a static file whose
`v` is its own from the browser's Cache Storage and never asks the server
again until the version changes. Upstream changes VERSION with every
release; the fork does not (all studio releases of one upstream release
carry the same VERSION), so a browser would keep running the scripts of the
first studio release it saw against the pages of a later one.

So `src/app.py` (the studio block) sets `_app_version` to upstream's version
followed by 12 hex digits of a SHA-256 over every file under `static/` as it
is in the running image, the stylesheet and the script bundle made at build
time included, for example `v0.12.17-1a2b3c4d5e6f` (`src/studio/asset_version.py`). It is
computed once per process at start-up and logged ("Static asset version").
It changes with every image whose static files differ, and it is the same
in every worker and after every restart. Upstream's worker and its page
side are not changed. What's new and the API's version fields still use
upstream's version (`get_version()`); the About tab shows the studio release
(see "The name").

The bundle (`static/dist/`, `src/utils/js_bundle.py`) has names of its own, made
from each file's content, and no `v`; everything else keeps `?v=`, and upstream
lets a browser hold a file with the running `v` for 30 days without asking
(`src/utils/static_cache.py`), so the value must change with every image.

A page of the new release asks for its files with the new `v`. A worker of
an earlier release lets those requests through to the server and stores
nothing; the new worker is registered at the next visit to a page that
registers it (the recordings, account, admin, group admin and Inquire pages) and
deletes the caches of every other version.

## The name

The app is called ScriptBot where a person reads its name; Speakr is named
once, in the About tab's licence line, beside the one link to this fork's
source code (what the AGPL asks of a changed version that people use over a
network). Upstream's files in this repository keep upstream's text, so every
upstream release merges and upstream's tests read what they expect.
The "Studio images" workflow copies the repository, runs `src/studio/rebrand.py`
over the copy (`python3 -I src/studio/rebrand.py <copy>`) and builds upstream's
image from it. It is done before the build because upstream's Dockerfile bundles
the page scripts under names made from their content. `Dockerfile.studio` stops
when the rewrite has not run, or ran with another name:

- The edits: the About tab's "Project links" (GitHub, Docker Hub,
  documentation) give way to `templates/studio/about_licence.html`, which keeps
  the link to the third-party notices; three help links into Speakr's
  documentation site go (transcript templates, and voice fingerprints for
  administrators); the
  share page's foot becomes `templates/studio/share_foot.html` (one small
  Source code link: a public share link is opened by people who are not
  signed in and cannot reach About); the version line in page feet loses
  Speakr's version; the About tab shows the studio release; the export foot
  reads "Generated with ScriptBot", without a link; the manifest offers no
  screenshots of Speakr; and "/" becomes `/studio/recordings` where it means
  the recordings page (see "One address"). Each edit must match exactly as often
  as the script lists, or the build stops: an upstream release that moves one is
  noticed.
- The name: the word Speakr where a person reads it, in upstream's templates,
  locale files, manifest, service worker, scripts and stylesheets, and in the
  Python files that write text for people (mail, exports, the assistant's
  introduction, the system settings' descriptions, the API's documentation
  page). Never inside a longer name in
  code (`window.SpeakrOrganizer`), a header name (`Speakr-Signature`), an
  address or a storage key. Left as upstream wrote them, because nobody reads
  them in the app: the request headers to the model and speech providers
  (`User-Agent`, `X-Title`, `HTTP-Referer` in `src/services/llm.py`,
  `src/config/app_config.py` and the connectors; no setting changes them),
  webhook header names, the calendar file's `PRODID`, log lines, and the
  identifiers, image, stack, container and address names.
- The icons: `src/studio/icons/` replace Speakr's under `static/img/`. They
  are Noto Emoji's clapperboard (U+1F3AC) with a thin white outline, so the
  dark board shows on a dark tab or bar, drawn by `scripts/studio_icons.py`
  from `src/studio/icons/noto-emoji/` (the source image, its licence, the SIL
  Open Font License 1.1, and where it came from). One image for every device,
  whatever the system's emoji font.
- The studio's own pages take the name from `src/studio/brand.py`.

The script lists what it changed in `/app/studio-rebrand.json` and prints it
in the build log. `STUDIO_APP_NAME` (a build argument, default ScriptBot; the
image carries it in its environment for the studio's own pages) is the name;
a new name needs a new image. `STUDIO_RELEASE` is set by `studio-publish.yml`
to the release, for the About tab and the source link (the release's tag).
`tests/studio/test_rebrand.py` checks the rewrite on a copy in every test run;
`tests/studio/test_served_name.py` checks every page, locale file, script,
the manifest, the offline page, an export and a mail as the built image
serves them (a step of `studio-publish.yml`).

Speakr's "What's new" notes are switched off on the site (the system setting
`show_whats_new`, in the admin page).

## Signing in

With single sign-on on (`ENABLE_SSO`) and password sign-in off
(`SSO_DISABLE_PASSWORD_LOGIN=true`), `/login` goes on to the provider by
itself and keeps `next` (`src/studio/sign_in.py`). The page stays:

- when there is a message to read. A failed sign-in comes back with one, so it
  cannot go round in circles. "Log in to continue" does not count: Speakr
  flashes it on every way to the page;
- after a sign-out, until somebody has signed in again;
- at `/login?admin=1`, for "Administrator sign-in": an administrator's password
  works even with password sign-in off.

When the provider is Microsoft (`login.microsoftonline.com` in
`SSO_DISCOVERY_URL`), the request to it says which account to offer: after a
sign-out or a refused sign-in `prompt=select_account`, else `login_hint` with
the address in the header `Remote-Email`, which a reverse proxy with a sign-in
of its own may add. It is a hint and nothing else: who somebody is comes from
the provider's answer. Other providers are sent neither.

The cookie `studio_ask_account` (no data, HttpOnly, 90 days or until the next
sign-in) is what remembers a sign-out.

## One address

This app can share an address with another site that owns the rest of it, `/`
included. The reverse proxy sends the paths below here, unchanged, and
everything else to the other site:

```
^/(account|admin|api|ask|audio|auth/sso|calendar|change_password|chat|docs|forgot-password|group-management|inquire|label|login|logout|recording|recordings|register|resend-verification|reset-password|robots\.txt|save|share|share-target|speakers|static|status|studio|sw\.js|third-party-notices|upload|verify-email)(/|$)
```

- It is `ROOT_PATHS` in `src/studio/brand.py`.
  `tests/studio/test_one_address.py` fails when a route of the app is missing
  there, which an upstream merge can cause. Then add it there and here, and to
  the reverse proxy before the release, or the other site gets those requests.
- The recordings page is `/studio/recordings`. `/` still shows it where this
  app has the address to itself. The app uses the new address in the image
  only: `src/studio/rebrand.py` makes `url_for` give it and rewrites the places
  where upstream's pages and scripts name `/`; the installed app opens on
  `/studio`. In this repository `/` stays what upstream's tests expect.
- The service worker (`/sw.js`, scope `/`) controls the other site's pages
  too. The image's copy leaves every page outside `ROOT_PATHS` to the browser.
  The other site must not remove it: its address is `/sw.js?v=...`.
- Both sites share the browser's storage and cookies. This app's cookies are
  `session`, `remember_token`, `speakr_signed_out` and `studio_ask_account`.
  A script on one site can act as the person on the other: put only sites that
  trust each other on one address.
- Signing out of both: `STUDIO_SIGN_OUT_URL` is a path on this address where a
  sign-out here goes on to, for example `/auth/logout?then=/login`. It should
  end on `/login`, whose script clears what the account left in the browser.
  Empty (the default) or not a local path: `/login` at once. The other way
  round, the other site's sign-out expires `session` and `remember_token`
  (no Domain, `Path=/`) and sets `studio_ask_account=1`.
- Set `SESSION_COOKIE_SECURE=true` when every address is https.

## No placeholder speaker

This site's transcriber does not tell voices apart: it labels every segment
`SPEAKER_00`. Speakr keeps timed segments only when they carry a speaker, so
the label stays in the stored transcript, and is left out wherever a person
or a model reads it (`src/studio/speaker_view.py`, and the same rule in
`static/js/studio/speaker-view.js`):

- The rule: the segments have exactly one distinct speaker, and it is a
  generic diarization label (upstream's `src/utils/speaker_labels.py`). Two
  labels (a transcriber that tells voices apart) or any real name: the labels
  show. Naming a speaker writes the name into the segments, so a named
  speaker ends the rule. `STUDIO_HIDE_PLACEHOLDER_SPEAKERS=false` switches it
  all off (default on).
- Display and read time only: the stored JSON never changes. The main page
  shows a copy without the speaker, so upstream's own view for a transcript
  without speakers draws it (timed lines, a click seeks, the Follow player
  button stays); the segment editor reads and saves the stored JSON, and
  `static/css/studio/main-page.css` hides its speaker parts for such a
  transcript. The share page, the downloads and exports, the text the models
  read (summaries, titles, events, chats, the studio's attachments) and the
  chat's and search's segments go through the seams listed above.
- The sidebar's "Needs speakers" filter matches every transcript that carries
  a diarization label, which here is every recording. So while the setting is
  on and none of the recordings in the person's list (their own and those
  shared with them, as the filter itself searches) holds a second label
  (`SPEAKER_01`), the main page hides it (`hide_needs_speakers`, one `EXISTS`
  over the transcripts, `static/css/studio/main-page.css`). A transcriber that
  tells voices apart brings it back by itself. The known gap: a recording with
  one real name and one `SPEAKER_00`, and no `SPEAKER_01` anywhere, does not
  bring it back, though it would match.
- Not changed: summaries written before (they may mention `SPEAKER_00`;
  writing them again is a person's decision), the Inquire index (Inquire is
  off here), and upstream's prompts.

## An administrator acts as the owner

`STUDIO_ADMINS_AS_OWNERS` (default on; `false` gives back the behaviour
before it): a site administrator may do with every project and every
recording, in a project or in none, what its owner can.
`src/studio/admin_owner.py` (`acts_as_owner`) answers it; every seam calls
it.

- Projects (the studio's own code): an administrator gets every capability of
  the owner (`access.capabilities`, `may_delete_item`, `chats.may_manage`):
  rename, notes and hints, the People list, delete, materials, voice
  references, images, documents, chats, adding recordings. The project keeps
  its owner, the People list is not changed by it, and the role stays ADMIN.
- Recordings (marked seams in upstream's files, listed in "Where it lives"):
  open, play, download, edit (title, transcript, the recording's own notes,
  summary), regenerate (with the owner's prompt; the job and its tokens are
  the administrator's), reprocess, delete (the owner's path: the owner's
  quota is freed), and share with people inside the site. An administrator
  finds every recording that is not theirs under "From others"; the default
  list is unchanged.
- Stays the owner's alone, refused by the server and not offered by the page
  (`static/css/studio/main-page.css`): public share links (they put a
  recording in front of people outside the site), changing or ending a share
  somebody made, the owner's tags and folders (the owner's filing; so moving a recording between folders or
  projects too), merging (the routes under "What another site can do with a
  key" move, tag and merge for an administrator), speaker names and profiles (nothing is written into
  another person's speaker library; asking for suggestions, which changes
  nothing, is allowed), and the job list.
- Stays the viewer's: star, inbox, archive and an administrator's own marks
  (upstream keys them by viewer), except for the account of
  `STUDIO_SITE_ACCOUNT` (below). Account pages are not part of it.
- Search and questions: with scope "all", API v1 reads every recording for an
  administrator. A search that names recordings reads the ones named.
- The rule sits in upstream's one access table
  (`src/services/recording_access.py`), and every effect of that table is in one
  of two lists in `src/studio/admin_owner.py`: what an administrator may, and
  what stays the owner's alone. A test fails when an upstream release adds an
  effect that is in neither. API v1 asks the same table, so an administrator's
  API token reaches as far as the administrator does, within its scopes.
- Audit: upstream already writes the administrator as actor and the owner for
  changes to recordings; whatever an administrator changes in a project that
  is not theirs writes a `studio.project.*` or `studio.item.*` row
  (`src/studio/admin_audit.py`, documented in
  `docs/admin-guide/audit-log.md`).
- Said openly: the project page's notice for administrators, the People tab's
  line, and one sentence in About.
- `STUDIO_ADMINS_SEE_RECORDINGS` is separate: it makes every administrator a
  member of every project's Speakr group. With this setting on that is no
  longer needed for access.
- Known gap: in a project without a Speakr group (never shared), a recording
  an administrator adds is the administrator's own and its owner does not see
  it. "<owner>'s notes" is not shown over the notes of someone else's
  recording: that needs an upstream template edit.

## What another site can do with a key

Another site can show this app's projects and recordings as its own pages and
leave the recording, writing-out, summaries and chats here. It signs its requests
with an API token (`Authorization: Bearer ...`) of one account made for it, an
administrator, with the scopes `read`, `write`, `upload`, `process` and
`delete`. The code is `src/studio/engine_routes.py` (routes) and
`src/studio/engine.py`; everything goes through Speakr's own services, so its
queues, locks, limits and logs are the same. Speakr's API v1 (`/api/v1`,
[docs](docs/)) is there beside it.

Settings:

- `STUDIO_SITE_ACCOUNT`: the username of that account (unset: nothing changes).
  Star, inbox and archive then are the recording's own when this account sets
  or reads them, so its owner sees the same; the tags it gives are seen by
  everybody who can open the recording, and it may take off anybody's tag. The
  account has to be an administrator.
- `STUDIO_ADMINS_AS_OWNERS` has to be on (it is unless switched off).
  `STUDIO_ADMINS_SEE_RECORDINGS` should stay on, so that a project's owner sees
  what the account adds. Speakr's `ENABLE_INCOGNITO_MODE` is needed for uploads
  that keep nothing, and `ENABLE_INQUIRE_MODE` for questions over several
  recordings and for search by meaning.
- The rate limits count per token and per account (`API_TOKEN_RATE_LIMIT_READ`,
  `_WRITE`, `_PROCESS`, `API_USER_RATE_LIMIT_READ`, `_WRITE`, `_PROCESS`,
  `API_SEARCH_RATE_LIMIT`): everybody who uses the other site shares them.

`X-Studio-By`: the name of the person on whose behalf the site asks, at most 100
characters, as Latin-1 or percent-encoded UTF-8. It is kept beside what the
request writes (`by_name` in the studio's tables) and given back as
`created_by_name`, `updated_by_name`, `uploaded_by_name` and `sender_name`. It is
read from a token of an administrator only and ignored from everybody else. It
gives no access.

Routes, all under `/api/studio`. A project or recording the account may not see
is 404. Refusals are `{"error", "code"}`.

| Scope | Route | |
|---|---|---|
| read | `GET /projects`, `/projects/<id>`, `/projects/<id>/recordings` | the project with its hints and language; its recordings, each with its marks, status, tags and `duplicates` (ids with the same file) |
| read | `GET /recordings/loose` | the recordings in no project the account may see |
| read | `GET /recordings/<id>/progress` | status, error, and the waiting and running jobs |
| read | `GET /recordings/<id>/speaker-suggestions` | `{label: [{name, similarity}]}` from the owner's saved voices |
| read | `GET /usage?months=12` | per month, the whole site (administrators) |
| read | `GET /projects/<id>/materials`, `/voice`, `/documents`, `/chats?q=`, `/attachables`; `GET /materials/<id>`, `/materials/<id>/file`, `/voice/<id>`, `/documents/<id>`, `/documents/<id>/download?format=`, `/chats/<id>`, `/chat-config` | |
| write | `POST /projects`, `PUT /projects/<id>` | |
| write | `PUT /recordings/<id>/transcript` | `{segments: [{speaker, sentence, start_time, end_time}], summarize}`; a time may be null; `summarize: true` needs `process` too |
| write | `PUT /recordings/<id>/project` | `{project_id}`, null for none |
| write | `PUT /recordings/<id>/tags` | `{tags: [words]}`: exactly these afterwards |
| write | `PUT /recordings/<id>/keep` | `{keep}`; letting go needs `delete` when it brings deletion nearer |
| write | `POST /recordings/merge` | `{recording_ids, title, delete_originals}`; `delete_originals` needs `delete` too. Recordings of several people have to be in one project, and the result is the account's own, in that project |
| write | `POST /projects/<id>/voice`, `/documents` (typed text), `/chats`; `PUT /voice/<id>`, `/documents/<id>`, `/chats/<id>`, `/messages/<id>` | |
| upload | `POST /projects/<id>/recordings`, `POST /recordings/loose` | Speakr's own upload, with an optional `teams_transcript`, `participants` and `idempotency_key` (the same again answers 200 with the recording that is there) |
| upload | `POST /projects/<id>/materials` | |
| upload + process | `POST /recordings/unkept` | Speakr's incognito upload, or a `teams_transcript` alone; nothing is stored |
| process | `POST /recordings/<id>/translate` | `{target_language}` |
| process | `DELETE /jobs/<id>` | cancels a waiting or running job; an ended one is left alone |
| process | `POST /chats/<id>/stream`, `/regenerate`, `/stop`; `POST /projects/<id>/images`; `POST /projects/<id>/documents` with `message_id` | closing the stream stops the model too, and what it wrote is kept |
| delete | `DELETE /projects/<id>` | 409 while recordings are in it |
| delete | `DELETE /materials/<id>`, `/voice/<id>`, `/documents/<id>`, `/chats/<id>` | |

Closed to a token with scopes: the People list, `/settings` (which models there
are), the project switcher and the pages.

### Running the site with a key

The scope `manage` opens these routes and nothing else. It is explicit, like
Speakr's `voice`: a full-access token does not have it, an SSO token never has
it, and only an administrator signed in to the browser can make a token with it
(Account settings, API tokens, Custom). The token has to belong to an
administrator. It opens nothing about accounts, sign-in, tokens, webhooks or
sharing. The code is `src/studio/manage.py` and `src/studio/manage_routes.py`.

| Route, under `/api/studio/manage` | |
|---|---|
| `GET /models`, `PUT /models` | the models of the chats and of the images, on or off, and what each maker offers now; `fixed` names the models Speakr itself uses, which are set where the app runs or on the Admin page. Never a key or an address |
| `POST /models/test` | `{maker, model}`: one very small real question, which costs a little |
| `GET /usage?months=12` | per month and account: tokens, minutes and their cost by Speakr's own count (the studio's chats are counted in `/api/studio/usage`), and everybody's monthly limits |
| `PUT /limits/<account id>` | `{monthly_tokens, monthly_minutes}`, null for none |
| `GET /jobs`, `POST /jobs/<id>/retry`, `/jobs/<id>/cancel` | the queue of the whole site, at most 100 lines |
| `POST /jobs/clear` | `{which: "done" or "failed"}`: takes the lines off the list; no recording is deleted |
| `GET /deletion`, `PUT /deletion` | `{enabled, days, mode: "sound" or "all"}`; at least 14 days when on. `due` is how many recordings the rule would take now. The rule runs once a day; there is no way to run it with a key. A tag with fewer days of its own is followed once the rule is on |
| `GET /log?limit=100&before=<id>` | the audit log, newest first, without addresses. It names the token's account, not the person in `X-Studio-By` |

## Known upstream test flakes

Upstream tests that fail now and then on GitHub's runners for reasons of
their own (not the add-on's); re-run the failed job once before looking
further:

- `tests/test_waveform_peaks.py::test_a_long_computation_answers_202_and_runs_once`:
  the service writes the peaks file before its `finally` removes the
  `.lock`, and the test looks for the lock the moment the file is there.
  Failed on the Tests run of the `v0.11.0-studio.16` tag (1 failed, 6665
  passed; the same commit was green on `main`) and twice on `3acdb4af`.
- `tests/test_audit_log_coverage.py::test_no_marker_reaches_a_row_or_a_fallback_line`:
  failed once on `f4a632e7` (attempt 2), green before and after.
- `tests/test_admin_stats_overview.py::test_recordings_by_day_source_and_failure`:
  fails in runs after 12:00 UTC.
