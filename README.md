<p align="center">
  <img src="docs/images/tabbie.png" alt="Tabbie, a blue mascot with a pink-to-orange swoosh" width="160">
</p>

<h1 align="center">Tabbie</h1>

<p align="center">
  <b>Your coding agents, one inbox.</b> Type a request on your Mac or phone; Tabbie sends it to the
  right agent, in the right repos, and remembers what worked.
</p>

<p align="center">
  <img src="docs/images/home.png" alt="The new-chat home: the Tabbie mascot over a two-line greeting with the name in the brand gradient, the glass composer (+, Ask anything, the Opus model chip, mic), recent chats, and the sidebar with New chat, Projects and More" width="900">
</p>

> **Having an AI agent install this?** Tell it: *"Install Tabbie by following the
> [Installing with a coding agent](#installing-with-a-coding-agent-codex-claude-code-) section of
> the README exactly."*

---

A personal command centre for coding agents on your Mac. You type a request in a web app (desktop
or phone) and Tabbie routes it:

- **Small, clear jobs** go straight to a coding agent (Claude Code or Codex), running in the right project folder.
- **Big or ambiguous jobs** go to a **planner** first. It asks the questions that matter, you approve the
  plan, and a coding agent carries it out.
- **Chat** stays with the hub model.

No agent has a fixed role. For planning and for the work itself, Tabbie looks at the models you have signed
in to and picks the **best value**: the cheapest per token (API list price) among the top-tier ones, so the
work stays high level. With both subscriptions that is often GPT Sol (half Opus's price per token); with only
Claude it is Opus. Picking a model for a chat always wins (see [Routing rules](#routing-rules)).

Use **Claude Code only, Codex only, or both**. `bin/setup` asks which, and you can switch any time in
the WebUI (see [Choosing Claude Code, Codex or both](#choosing-claude-code-codex-or-both)).

On top of that:

- **Projects** group several repos (site + app + API), each with its own instructions, memory and sessions.
- **Memory** is versioned and scoped, and agents only ever *propose* changes to it.
- **The Dreamer** reads past sessions and suggests lessons, backed by evidence, for you to approve.
- **Live agent cards** show what every worker and subagent is doing.
- **Attachments** are passed byte-exact.
- **Usage limits** are shown for every subscription.
- **Takeover**: when Claude or Codex hits its limit mid-task, the other one carries on with the same task.
- **Hand-offs**: with both agents linked, Claude can pass a task to Codex (or Codex to Claude), or
  to its own subagents, when it judges that's better. On by default.
- **Small commits and tests**: in a git project a worker commits each working step on its own and
  writes and runs acceptance tests before it says it's done. On by default.
- **Fast and lean**: workers start with a slim profile and the reply is relayed verbatim, so a small
  job finishes in about 10–15 s.
- **Team** (optional): share chosen projects live with someone else. Their phone or laptop shows your
  chats as they happen, end-to-end encrypted through a team relay you connect in Settings → Accounts → Team.

Tabbie is built on two open-source projects and runs entirely on your machine:

- [Hermes Agent](https://github.com/NousResearch/hermes-agent): the hub agent, plugins and CLI.
- [Hermes WebUI](https://github.com/nesquena/hermes-webui): the web app. Tabbie adds an extension to it.

**Subscriptions first, API keys only if you add them.** Claude Code and Codex sign in with your Claude
and ChatGPT subscription logins (OAuth). Workers strip `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` from their
environment, so a stray key never switches you to pay-per-token billing. If you *want* other models
(DeepSeek, Kimi, GLM, OpenRouter, a local Ollama, or Claude / GPT on an API key), you link them yourself
in the model picker ([More models](#more-models-other-providers-and-api-keys)); each is labelled with how
it bills.

---

## How it works

<p align="center">
  <img src="docs/images/how-it-works.png" alt="You send a request to the Hermes hub. Chat is answered by the hub; a clear, scoped job goes to Claude Code; a big or ambiguous one goes to the Codex planner, which asks questions or proposes a plan for you to approve, then Claude Code runs it. Each run leaves a sanitised trace; the Dreamer turns traces into proposals with evidence; what you approve becomes versioned memory, fed back to Claude as short context." width="420">
</p>

1. Every message passes through the `command-centre` plugin. It scores the request
   (deterministic regex signals, no LLM call), creates a request record on disk, ingests
   attachments and tells the hub which worker to call.
2. Workers read your **verbatim** prompt and the original files from disk, never a paraphrase.
3. After each request a sanitised trace is saved (secrets scrubbed). The Dreamer learns from these
   traces and applies what it learns on its own (never skills or anything from untrusted content).

### Speed and tokens

Each request passes through the hub, a worker and back. To cut both time and tokens:

- **Lean workers** (`executor.worker_profile: lean`): Claude Code starts with project settings only and no
  stray MCP servers (only Tabbie's own Apps), but keeps your user skills and the plugins in
  `plugins_keep` (the design plugins by default). `worker_profile: full` loads everything, as before.
- **Early start**: a clear request starts its worker while the hub is still replying.
- **Per-chat sessions**: a follow-up in the same chat continues that chat's Claude session
  (`resume_max_age_minutes`); once it passes `resume_max_context` (120k tokens) the next one starts
  fresh with the last few turns instead of re-reading the whole history.
- **Verbatim relay** (`relay: verbatim`): the worker's answer is passed through as-is, instead of
  the hub model re-typing it. `relay: hub` lets the hub rewrite it, as before.
- **Planner finalize skip** (`planner.finalize: auto`): an approved plan goes straight to Claude
  when the brief is already complete.

Measured with `bin/bench-latency` (two passes of 3 runs each, Opus 5.5):

| Request | Time |
|---|---|
| Overhead around a job (R1: `sleep 45`, minus the 45 s) | 10–13 s (was 28–42 s) |
| Small real job (R2: count files) | 9–14 s |
| Long answer (R3: explain a file) | 11–17 s |
| Worker's first call | about 21k tokens, half cached (was 35–48k) |

`bin/bench-latency --label NAME [--runs 3] [--only R1,R2,R4] [--reasoning low]` runs it again (`--reasoning`
sets the hub's effort for those runs only, to compare); results go to `state/bench/`. The hub stays at
medium: low was faster on routed jobs but no better on plain answers in a small A/B.

**Insights** counts every model token on this Mac: Claude Code and Codex (Tabbie workers and your own
terminal sessions, from their transcripts) and the hub (from Hermes' state.db), for today, 7, 30 or 90
days. Cost is API-equivalent: tokens in, out, cache read and cache write × each model's published list
price (one table, `RATES` in `plugin/command-centre/usage_insights.py`), even though the work runs on
subscriptions. Tokens per day, weekday and hour, cost by token type, and the period by model, project and chat.

<p align="center">
  <img src="docs/images/insights.png" alt="Insights: API-equivalent cost for 7 days split across Claude Code, Codex and the hub, token totals, and tokens per day" width="900">
</p>

### Second opinion on sensitive changes

When a Claude job in a git project changes files about auth, sessions, secrets, payments, billing,
webhooks, migrations/SQL, permissions or legal/privacy text, Codex (the same-tier GPT model, read-only,
low effort) reviews just that diff and the reply gets a short **Review** line: "no problems found",
or up to six `path:line — problem — fix` findings. It's skipped when Codex is off or near its limit;
`executor.auto_review: false` turns it off.

Every job in a git project also gets a **files changed** line under its reply (`3 files changed +58 −12`);
tap it for the files and their line counts. Edits you had made before the job are left out.

### Small commits and test before done

Both are on by default, for Claude Code and Codex workers alike:

- **Small commits**: in a git project the worker commits each working step on its own (one logical
  change per commit), staging only the files it changed, so your own uncommitted edits stay out. It
  keeps to the files the task needs and says why if it needs many. It never pushes, amends, rebases
  or force-pushes unless you ask. Outside a git repo it doesn't commit.
- **Test before done**: any job that changes code writes acceptance tests for what changed (for UI,
  in a real browser), runs them with the project's existing tests, and fixes things until they pass.
  The reply's **Verified** line says what ran; a check that couldn't run is reported as not run.
- **Cheaper model for writing**: a request that's only writing (a document, email, README, proposal,
  release notes) runs on Sonnet 5.5 / GPT-6.1 Terra, and short notes and summaries on Haiku 5.5 / GPT-6 Luna,
  instead of the chat's top model. In bigger jobs the worker hands its writing parts to a subagent on those
  models, and the planner tags writing steps in its brief. A model you picked for the chat always wins, and
  it never moves to a bigger model. The reply's model label shows what ran.

<a id="routing-rules"></a>**Routing rules** (`routing:` in `config/router.yaml`, your own in `config/router.local.yaml`): each request gets a
task class (chat, note, doc, routine, frontend, coding, hard, long, ambiguous) and runs on, in this order, a
model named at the start of the message (`@sonnet …`, `@sol:high …`, `@gpt-astra …`, `@model=<id> …`, that
message only), the model you picked for the chat, your rule for that class (e.g. `frontend: {model:
claude-opus-5-5}`, `hard: {model: gpt-6-astra, effort: high}`), then the profile: `best-value` (default),
`balanced`, `claude-first`, `claude-only` or `openai-only`. `best-value` ranks every signed-in model by capability
(Fable / GPT Astra above Opus / Sol, above Sonnet / Terra, above Haiku / Luna) and price per token, and runs the
cheapest one that is top tier; only writing-only notes and documents may go lower, when Cheaper model for writing
is on (`plugin/command-centre/model_value.py`). Linked pay-per-use providers never take part. `balanced` runs
the chat's default model instead.

**Frontier guardrails** (`model_guard:` in `config/router.yaml`). Fable and GPT Astra use up a subscription
fastest, so Tabbie never picks them on its own: best value, the planner, limit switches, busy fallbacks,
takeovers and hand-offs all stay on Opus / Sol, even if a frontier model were cheaper. They run only when you ask:
`@fable` / `@gpt-astra` on a message, a chat pinned to one, or a rule. Workers can't start one from their own shell
either: `bin/frontier-gate` refuses `codex exec` on Astra (or with no model named, when Codex would default to Astra),
`claude --model fable` and Fable subagents, unless your message asks for that model by name. A Fable worker runs its own subagents on
Opus. A chat pinned to a frontier model gets at most 6 frontier runs in 5 hours (all chats together); after that
its work steps down to Opus / Sol and the route line says so, until the window frees up (`@fable` on a message
still runs Fable). `auto_frontier: true` lifts the automatic-pick rule; `frontier_max_runs: 0` lifts the cap. The single-provider profiles never hand work to the other
side (no takeover, busy fallback, hand-off or review): at a limit the run pauses. A rule for a login you don't
have is skipped. Effort is the lightest that fits (high only when you ask or a rule says so), and the route
line shows the model, effort and why: `Route: Claude Opus 5.5 (medium) — scoped implementation · front-end work`.

Say otherwise in a request ("don't commit", "one commit", "skip tests") and that request follows
you. To turn any of them off for good, use its switch under the model picker's **Agents & behaviour**
(`step_commits:` / `uat:` / `writing_model:` in `config/agents.yaml`).

### Hand-offs (dynamic agents)

With **both** Claude Code and Codex linked, each worker gets a `delegate` tool and uses its own
judgement: do the job alone, use its own subagents, or hand a self-contained piece to the other
agent with the context it needs (Claude → Codex for some tasks, Codex → Claude for others). A
hand-off shows as a nested row in the reply's Agents block (e.g. "hand-off from Claude Code").
Hand-offs go one level deep; the helper can't hand off again.

<p align="center">
  <img src="docs/images/handoff.png" alt="A reply's Agents block: Claude Code as the main worker, plus a hand-off to Codex GPT-6 Astra with tokens and time for each" width="440">
  <img src="docs/images/agents-detail.png" alt="The Agents sheet opened on one agent: role, model and tokens, its prompt, sub-agents and hand-offs, timed steps and final output" width="300">
</p>

<p align="center">
  <img src="docs/images/model-picker.png" alt="The model picker under the composer: Anthropic and OpenAI cards, the Effort slider (Auto, Low, Medium, High), More models and Agents &amp; behaviour" width="600">
</p>

On by default. Turn it off with the **Hand-offs** switch on the model picker's **Agents & behaviour** page, or
`dynamic: false` in `config/agents.yaml`. With one agent off, there is nothing to hand off to.

### Usage limits gate

Before any worker, planner or hand-off starts, Tabbie checks the subscription's usage (cached for
60 s). At 95% or more the request runs on the other agent's equivalent model instead, and the reply's
route line says so (Opus 5.5 ↔ GPT-6.1 Sol, Sonnet 5.5 ↔ GPT-6.1 Terra, Haiku 5.5 ↔ GPT-6 Luna; Fable and GPT
Astra step down to the other side's Sol / Opus rather than spending its frontier quota, unless `dynamic_agents.models`
pairs them; the same pairs are used for hand-offs and when an agent is switched off). If the
other agent is also at its limit or not signed in, nothing starts and Tabbie says when each limit resets.

Models are named by family, never pinned to a version: every family (Opus, Fable, Sonnet, Haiku, GPT Astra, Sol,
Terra, Luna) always runs and shows its newest release. Claude Code's family aliases and Codex's model list are
checked at most every 12 hours (`plugin/command-centre/model_latest.py`, cached in `state/model-latest.json`); a
chat or `router.yaml` entry naming an older version moves up automatically.

The same happens mid-task, with no question asked: if Claude hits its limit while working, Codex carries
on from where it stopped; if a Codex job hits its limit, its Claude equivalent picks up the same task (the
work already done stays in the folder). If both are out, the reply says so with both reset times.
Off by default, since it spends the other subscription's quota: the **Takeover** pill in the model picker's Agents row turns it on (`takeover:` in
`config/agents.yaml`). While it's off a limit just stops the job and says when it resets.
New chats run on the best-value model (above) until you pick a model for the chat; with the `balanced`
profile they start on the default from Settings › Preferences.
If Claude can't sign in (logged out, expired token), or every Claude slot is busy with other chats
(`busy_fallback`), the job also goes to its GPT equivalent instead of failing or queueing.
A planner at its limit falls back to the best-value model on the other agent. Hand-offs to Codex stop at 90%, so they
never use up the ChatGPT allowance the hub shares. If usage can't be read, it starts anyway (logged). `bin/limit-gate` runs the same check (it's also used as a hook).

---

## Requirements

- **macOS** on Apple silicon or Intel. No Homebrew needed.
- **Windows 10 / 11 (beta)** on x64 or Arm. Its own setup (`bin\setup.ps1`), background services
  and `hub` (see [Install on Windows](#install-on-windows)). The whole test suite runs on Windows in
  CI, but it hasn't had the long real-world use the Mac version has: report anything odd. Linux is
  untested.
- **git** and **Python 3** (Apple's free developer tools; setup offers to install them)
- **[Hermes Agent](https://github.com/NousResearch/hermes-agent)**: the hub (`hermes`)
- **At least one coding agent** (you pick at setup):
  - **[Claude Code](https://docs.anthropic.com/en/docs/claude-code)** with a Claude subscription: provides `claude`;
  - **[Codex CLI](https://github.com/openai/codex)** with a ChatGPT subscription: provides `codex`.
- **[Caddy](https://caddyserver.com)**: **required.** Tabbie is always opened through Caddy at
  `https://hermes.local`. Caddy serves Tabbie's icons, page addresses (`/projects`, `/settings` …),
  the Motion studio and phone access. Without it you get the plain Hermes WebUI on port 8787, with
  the wrong icons and missing pages. Setup installs it (`bin/install-tool caddy`); no Homebrew.
- **[uv](https://docs.astral.sh/uv/)**: **required.** Runs Tabbie's helper service (the agents panel, Stop,
  Hand-offs, Motion and updates) with the Python packages it needs, and the tests. Setup installs it
  (`bin/install-tool uv`).
- [Node.js](https://nodejs.org) only for the Motion studio (Remotion renders with it; `bin/install-tool node`)

Setup installs all of these for you.

### Installing with a coding agent (Codex, Claude Code …)

Asking Claude Code, Codex or another agent to install Tabbie? Point it at this section. It's a
runbook, written for the agent.

> **Agent: follow these steps in order. Don't skip, reorder or improvise.**
> The user has to be at the Mac for the steps marked 👤: the WebUI password and the account sign-ins
> must come from them. Never invent, type or store a password, API key or token for them.

#### Step 0: Ask the user these questions first, all in one message

1. "What's your first name?" (used only for the greeting on the chat home)
2. "Which coding agents do you pay for: **Claude** (Claude Code, Claude subscription), **OpenAI**
   (Codex, ChatGPT subscription), or **both**?" Gives `--agents claude`, `codex` or `claude,codex`.
3. Only if both: "Should the hub (the chat that routes your requests) use your **ChatGPT** login or
   your **Claude** login?" Gives `--hub openai-codex` or `--hub anthropic`. With one agent, use the
   matching hub (`claude` → `anthropic`, `codex` → `openai-codex`).
4. "Do you want to use Tabbie from your phone **away from home** (mobile data, work)? That needs
   **Tailscale**, a free private network between your own devices." (yes / no / later)
5. "Do you want the **Motion studio** (makes product films; installs Node.js, about 300 MB)?" (yes / no)
6. "Do you have **Higgsfield** (image/video generation) or **ElevenLabs** (voice/music) accounts to
   link? Both are optional." (Motion greys out their buttons when they aren't linked.)
7. "Do you want to keep **API keys in 1Password**, so Claude Code and Codex can use them without
   anyone seeing them? Needs a 1Password account." (yes / no / later)

#### Step 1: Clone and run the unattended parts (agent)

```bash
git clone https://github.com/aaronyaml/Tabbie.git ~/hermes   # must be exactly ~/hermes
cd ~/hermes
bin/setup --yes --name "<first name>" --agents <claude|codex|claude,codex> --hub <anthropic|openai-codex> \
  --only name,agents,tools,files,motion     # leave out ",motion" if they said no to Motion
```

This installs Hermes Agent, Claude Code and/or Codex, and Caddy (official builds, no Homebrew, no
Mac password). It also writes the local files and enables the plugins. Sign-ins, the password and
phone setup are left for the user. On a brand-new Mac, macOS first asks to install Apple's developer
tools (git, Python): tell the user to click **Install** and wait, then run the command again.
They can add Motion later with `bin/setup --yes --only motion`.

#### Step 2: 👤 The user finishes setup in the Terminal app

Agents can't type the password or do browser logins. Tell the user, word for word if it helps:

> Open the **Terminal** app on your Mac and paste:
> `cd ~/hermes && bin/setup`
> A setup page opens in your browser. Press each step's button. When it asks, sign in to your
> ChatGPT / Claude accounts and choose a WebUI password. Tell me when the last step shows ✓.

(No browser available, or the user prefers the Terminal: `cd ~/hermes && bin/setup --terminal`.)

This does, with the user present: the account sign-ins, the WebUI password, the background services,
the `https://hermes.local` certificate, and the phone step. Wait until they say it's done.

#### Step 3: 👤 Tailscale, only if they answered yes in Step 0

The phone step of `bin/setup` walks through it. If they skipped it, guide them step by step,
waiting for an answer after each:

1. "Install **Tailscale** from the Mac App Store, open it, and log in (Google, Apple or Microsoft
   account). Tell me when the menu-bar icon says Connected." Then check:
   `/Applications/Tailscale.app/Contents/MacOS/Tailscale status` (or `tailscale status`).
2. "Open <https://login.tailscale.com/admin/dns>, turn on **MagicDNS**, then under
   **HTTPS Certificates** click **Enable HTTPS**. Tell me when done."
3. Agent runs: `/Applications/Tailscale.app/Contents/MacOS/Tailscale serve --bg 8788`
   (`tailscale serve --bg 8788` for a Homebrew install). Port 8788 is Caddy, never 8787.
   Use `serve` only. **Never use `tailscale funnel`**: that would put Tabbie on the public internet.
4. Get the address: `… Tailscale status --json` → `Self.DNSName` (drop the trailing dot), giving
   `https://<mac-name>.<tailnet>.ts.net`.
5. "On your phone, install **Tailscale** (App Store / Google Play), log in with the **same
   account**, allow the VPN, turn it on, then open `<that address>` and log in with your WebUI
   password. Add it to your home screen from the Share menu."

#### Step 4: Optional accounts (only the ones they said yes to in Step 0)

- Higgsfield: the user runs `higgsfield auth login` in the Terminal (browser login).
- ElevenLabs: see [Sign in](#sign-in-once-per-provider). The user signs in themselves.
- 1Password: the user runs `cd ~/hermes && bin/setup` and follows its **Secrets (1Password)** step
  (Touch ID sign-in, a "Tabbie" vault, a service account they create at my.1password.com, then they
  paste its token). Never ask for the token in chat and never handle it yourself.

#### Step 5: Check (agent)

```bash
cd ~/hermes && bin/hub health
```

Every line must be ✓, except lines marked *optional*. Each ✗ line prints its fix command: run it
(or, if it needs the user, ask them), then run `bin/hub health` again. Done when it's all ✓.

Then tell the user:

> Open **https://hermes.local** (or run `bin/hub`) and log in with your WebUI password. When an
> **Allow Tabbie's helper** card appears bottom-right, press **Allow**. Updates show up as a card
> in the page, and in Settings → System.

#### Rules for agents (don't break these)

- **Path:** always `~/hermes`.
- **Caddy is required.** Tabbie is only ever opened through `https://hermes.local` (or the
  Tailscale address). "The WebUI loads on `http://127.0.0.1:8787`" is **not** a working install:
  that's the bare upstream WebUI, with the wrong icons and missing pages. If `command -v caddy`
  fails: `bin/install-tool caddy`, then `bin/setup --terminal --only services,cert --services`
  (the WebUI password must already be set).
- **The four plugins must be enabled**, not just linked: `command-centre`, `fragment-memory`,
  `limits`, `workboard` (`hermes plugins enable <name> --no-allow-tool-override`). Without them
  the hub answers everything itself and ignores the model picker, Claude Code and Codex.
- **Subscription logins only.** Never create, ask for or paste an API key. Users who want API-key
  providers add their own keys later in the model picker (**More models**). Never print or log
  passwords or tokens.
- **Don't hand-install pieces** or edit `~/.hermes/config.yaml` yourself. `bin/setup` backs up the
  config and is safe to re-run: done steps are skipped.
- **Never expose Tabbie publicly.** No port forwarding, no `tailscale funnel`, no binding 8787 or
  8788 to `0.0.0.0`. The WebUI password always stays on.
- **Don't restart services while a request is running** (`bin/hub health` / the WebUI shows it).
  If one is cut off anyway (crash, reboot), Tabbie sends it again once when you next open that chat
  (within 2 hours; one tab only).
- **Every background service must be running, including Tabbie's helper (`ai.hermes.cc-sidecar`).**
  `bin/hub health` has a line for it. If it's ✗: `bin/hub services` installs any service that's
  missing (safe any time; running ones are left alone), then `bin/hub health` again. Without the
  helper the WebUI says it can't reach Tabbie on the Mac: no agents panel, Stop, Hand-offs pill,
  Motion or updates.

---

## Install

Open the **Terminal** app and paste:

```bash
git clone https://github.com/aaronyaml/Tabbie.git ~/hermes   # the path ~/hermes is required for now
cd ~/hermes
bin/setup
```

`bin/setup` opens **Tabbie's setup page in your browser**. It's served only to this Mac, behind a
one-time link. Each step has a button, nothing is installed or changed until you press it, and
the first run takes about 10 minutes. On a brand-new Mac it first asks to install Apple's free
developer tools (git and Python). Leave the Terminal window open until the page says you're done.

| Step | What happens |
|---|---|
| 1. About you | Your first name, for the greeting on the chat home ("Morning, Sam", "Afternoon, Sam", "Evening, Sam") |
| 2. Coding agents | **Claude only**, **OpenAI only**, or **Claude and OpenAI** ([what each means](#choosing-claude-code-codex-or-both)) |
| 3. Tools | Installs Hermes Agent, Claude Code and/or Codex, and Caddy from their official sources, with the right build for Apple silicon or Intel. No Homebrew and no Mac password |
| 4. Sign in | Opens each provider's own login in your browser: the hub (ChatGPT or Claude login, your choice when you use both), Claude Code, Codex. No API keys. The WebUI's own first-run wizard, which asks for API keys, is switched off |
| 5. Local files | Folders, settings, the WebUI, the private memory store, plugins, and the hub's worker timeout (your Hermes config is backed up first) |
| 6. WebUI password | Asks for a password (hidden as you type) and saves it where only you can read it |
| 7. Background services | Installs and starts the services so Tabbie runs whenever your Mac is on |
| 8. Secure address | Sets up `https://hermes.local` and offers to trust its certificate on this Mac |
| 9. Motion studio | Optional. Installs Node.js (official build, Apple silicon or Intel) and creates the Motion studio from Tabbie's template, with its packages ([details](#motion-studio)) |
| 10. Secrets (1Password) | Optional. Walks you through all of it: a 1Password account and app, a "Tabbie" vault (made for you with Touch ID, or in the app), and a service account with Read + Write on that vault only (1Password.com → Developer → Directory → Other → Create a Service Account). Its token goes straight into your Mac's Keychain. Settings → Accounts → Secrets has the same walkthrough ([details](#attachments-agents-questions-takeover)) |
| 11. Your phone | Home Wi-Fi instructions, and optionally Tailscale for anywhere ([details](#use-tabbie-on-your-phone-anywhere-tailscale)) |
| 12. Check | Runs `bin/hub health` and shows the address to open |

It's safe to run again any time: finished steps are ticked and skipped, and anything marked `!`
tells you exactly what to do. When services are already running it asks before restarting them.

The first time you open Tabbie, an **Allow Tabbie's helper** card appears bottom-right. Press
**Allow**: Projects, the model picker, Motion, sign-in and update checks talk to a small helper on
your Mac, and the WebUI asks once before letting them (also in Settings → Extensions).

Skipped the hub sign-in, or it got signed out? Tabbie notices and shows a **Finish setting up
Tabbie** card in the WebUI (also from your phone): **Sign in with ChatGPT** gives you a link and a
code to enter on any device; **Use my Claude login** uses Claude Code's login on the Mac, and can
start that sign-in on the Mac for you. Your Hermes config is backed up before the hub is pointed
at the new login.

Prefer the Terminal? `bin/setup --terminal` runs the same steps there. For scripted installs,
`bin/setup --yes` uses defaults and leaves sign-ins, the password and phone setup for later. Answer
some ahead of time with `--agents claude|codex|claude,codex`, `--name Sam`, `--hub openai-codex|anthropic`
and `--services`. A single tool can be installed with `bin/install-tool hermes|claude|codex|caddy|uv|node`.

Everything it writes on your Mac is git-ignored: `config/agents.yaml`, `config/projects.yaml`,
`webui-extension/local.js`, `hermes-webui/` and its `.env`, `state/`, `general/`, `workspaces/`, `motion/`, and
`memory/` (its own private git repo). It also appends the hub rules to `~/.hermes/SOUL.md` and
symlinks the four plugins into `~/.hermes/plugins/`.

The sections below explain each part in more detail, if you'd rather do things by hand.

### Sign in (once per provider)

| Provider | Needed for | Command |
|---|---|---|
| Hermes hub model | chat + routing | Your **ChatGPT** login (`hermes auth add openai-codex --type oauth`) or your **Claude** login (`hermes auth add anthropic --type oauth`). `bin/setup` picks the one matching your agents and asks when you have both. Never an API key |
| Claude Code (if enabled) | planning and executing work | `claude auth login` (must show `claude.ai` in `claude auth status`) |
| Codex (if enabled) | planning and executing work | `codex login` |
| Higgsfield (optional) | image/video generation | `higgsfield auth login` |
| ElevenLabs (optional) | voice/audio | add the hosted MCP below, then `hermes mcp login elevenlabs`. Motion's music generation uses an API key instead ([Motion studio](#motion-studio)) |

### Hermes config (`~/.hermes/config.yaml`)

Workers can run for a long time, so raise the tool timeout:

```yaml
timeouts:
  tools:
    sequential_call: 3900   # executor.timeout_seconds in config/router.yaml + margin
```

Optional ElevenLabs tools:

```yaml
mcp_servers:
  elevenlabs:
    url: "https://api.us.elevenlabs.io/v1/mcp"
    auth: oauth
```

### WebUI password

Edit `hermes-webui/.env` and set `HERMES_WEBUI_PASSWORD=…`. The file is git-ignored and `chmod 600`.
Keep the WebUI behind this password: it can start agents on your Mac.

### Start the services

```bash
bin/setup --services      # installs + starts the LaunchAgents
bin/hub health            # one line per component, with the fix command
```

| LaunchAgent | What |
|---|---|
| `ai.hermes.gateway` | Hermes gateway (installed by `hermes gateway install`) |
| `ai.hermes.webui` | WebUI on `127.0.0.1:8787` |
| `ai.hermes.caddy` | HTTPS for `hermes.local`; LAN and Tailscale addresses only, everything else is dropped |
| `ai.hermes.mdns` | Bonjour name `hermes.local` → every Wi-Fi/Ethernet address this Mac has (rechecked every 10 s, so a VPN or a new network doesn't break it) |
| `ai.hermes.cc-sidecar` | Tabbie's helper for the WebUI extension on `127.0.0.1:8794` (token-protected): agents panel, Stop, Hand-offs, Projects, Motion, updates. Runs through `uv` with PyYAML |
| `ai.hermes.dreamer` | Nightly Dreamer run (03:30, low priority) |
| `ai.hermes.team` | Team mirror (`bin/tt daemon`): idles until a team relay is connected and a project is shared, then sends those chats to the relay, signed and encrypted |

The templates live in `services/*.plist.template`. **New services install themselves:** when an update
adds one, Tabbie installs it the next time it starts (and `bin/hub update`, `bin/hub restart` and
`bin/setup` do too), so nobody has to re-run setup for it. `bin/hub services` does it by hand. A
service that's already running is never touched, except when an update changes its own template;
then it's reinstalled with the other restarts, once Tabbie is idle. Nothing is exposed to the internet. Always open Tabbie through
Caddy (`https://hermes.local`, or `bin/hub`): the bare WebUI on `127.0.0.1:8787` lacks Tabbie's icons and page addresses.

**Ports.** If another app already uses one of Caddy's ports, Tabbie takes the next free one instead
of failing to start: HTTPS 443 → 8443 → 9443 (the address becomes `https://hermes.local:8443`),
HTTP 80 → 8080 → 8880, Tailscale's upstream 8788 → 8798 → 8808, admin 2019 → 2029 → …
(`hmem/ports.py`, checked by `bin/caddy-run` each time Caddy starts). The choice is kept in
`state/ports.json`, so bookmarks keep working, and `bin/hub`, `hermes.local`'s Bonjour entry and setup
all follow it. The WebUI (8787) and the helper (8794) can't move: if another app holds one, or every
candidate for a role is taken, `bin/hub health` and setup name the app, and the setup page offers a
**Quit** button for it (only for a port that's actually blocking Tabbie). Wherever this README says
`https://hermes.local`, `bin/tabbie-host` prints this Mac's actual address.

**Trust the local HTTPS certificate** (once per device). It enables passkeys and the installable app:

- Mac: open Keychain Access and trust Caddy's local CA.
- iPhone:
  1. Open `http://hermes.local/hermes-ca.crt` and install the profile.
  2. Go to Settings › General › About › Certificate Trust Settings and turn on full trust for it.

Open the app with `bin/hub` (or go to `https://hermes.local`).

### Use Tabbie on your phone, anywhere (Tailscale)

`https://hermes.local` only works when your phone is on the same Wi-Fi as your Mac. To reach
Tabbie from anywhere (mobile data, work, travelling) use **[Tailscale](https://tailscale.com)**.
It's a free, private network (a "VPN") between your own devices. Your Mac stays invisible to the
rest of the internet: only devices signed in to *your* Tailscale account can reach it.

You'll do this once. It takes about 10 minutes and needs no networking knowledge.

**What you need:** your Mac (with Tabbie running), your phone, and an email account to sign in
with (Google, Apple, Microsoft or GitHub).

#### Step 1: Create a Tailscale account

1. Go to [tailscale.com](https://tailscale.com) and click **Get started**.
2. Sign in with Google, Apple, Microsoft or GitHub. The personal plan is free.

Use this **same account** on every device below.

#### Step 2: Put Tailscale on your Mac

1. Install **Tailscale** from the [Mac App Store](https://apps.apple.com/app/tailscale/id1475387142)
   (or from [tailscale.com/download](https://tailscale.com/download)).
2. Open it. A small Tailscale icon appears in the menu bar at the top of the screen.
3. Click the icon and choose **Log in**. Sign in with the account from step 1.
4. If macOS asks to **allow a VPN configuration** or a **system extension**, click **Allow**.
   It may send you to System Settings › Privacy & Security to approve it.
5. The menu bar icon should now say **Connected**.

#### Step 3: Turn on secure links (once per account)

1. Open the [Tailscale admin console](https://login.tailscale.com/admin/dns) and go to the **DNS** tab.
2. Make sure **MagicDNS** is on.
3. Scroll to **HTTPS Certificates** and click **Enable HTTPS**.

This gives your Mac a private web address with a padlock, such as `https://my-mac.tail1234.ts.net`.

#### Step 4: Share Tabbie on your private network

Open the **Terminal** app on your Mac (press ⌘ Space, type *Terminal*, press Return). Paste this
line and press Return:

```bash
/Applications/Tailscale.app/Contents/MacOS/Tailscale serve --bg 8788
```

> Installed Tailscale with Homebrew instead of the app? The command is just `tailscale serve --bg 8788`.

It prints your Tabbie address, ending in `.ts.net`. **Write it down** (or copy it into a note on
your phone). You only do this once: it keeps working after restarts.

> ⚠️ Use `serve`, **never** `funnel`. *Funnel* puts your Mac on the public internet. *Serve* keeps it
> private to your own devices.

#### Step 5: Put Tailscale on your phone

**iPhone / iPad**

1. Install **Tailscale** from the [App Store](https://apps.apple.com/app/tailscale/id1470499037).
2. Open it and sign in with the **same account** as your Mac.
3. When iOS asks **"Tailscale would like to add VPN configurations"**, tap **Allow**, then enter
   your passcode or use Face ID.
4. Flip the switch at the top to **Connected**. A small **VPN** badge appears in the status bar.

**Android**

1. Install **Tailscale** from [Google Play](https://play.google.com/store/apps/details?id=com.tailscale.ipn).
2. Open it and sign in with the **same account** as your Mac.
3. When Android asks to set up a **VPN connection**, tap **OK**.
4. Make sure the switch shows **Connected**. A key icon appears in the status bar.

In the app's device list you should see your Mac.

#### Step 6: Open Tabbie and add it to your home screen

1. On your phone, open the `.ts.net` address from step 4 in **Safari** (iPhone) or **Chrome** (Android).
2. Log in with your WebUI password (the one in `hermes-webui/.env`).
3. Add it to your home screen so it opens like an app:
   - **iPhone:** tap the **Share** button (square with an arrow), then **Add to Home Screen**.
   - **Android:** tap the **⋮** menu, then **Add to Home screen** (or **Install app**).

Done. Tabbie now works from anywhere your phone has internet.

#### Day-to-day tips

- **The Tailscale switch must be on** on your phone. Turn it off to stop all access.
  On iPhone, Tailscale's settings can turn it on automatically when needed (*VPN On Demand*).
- **Your Mac must be on, awake and logged in.** In System Settings › Battery (or Energy Saver) ›
  Options, turn on **Prevent automatic sleeping on power adapter when the display is off**,
  and keep it plugged in. The screen can be off and locked.
- **One VPN at a time on phones.** If you use another VPN app, switch it off while you use Tabbie.
- **Add more devices** (an iPad, a laptop) the same way: install Tailscale, sign in with the same
  account, open the same address.
- **Lost a phone?** Remove it in the [Tailscale admin console](https://login.tailscale.com/admin/machines)
  (⋯ › Remove) and change your WebUI password.

#### If it doesn't load

1. Check that **both** the Mac and the phone show **Connected** in Tailscale.
2. Check that the Mac is awake and Tabbie is running: on the Mac, run `bin/hub health`.
3. On the Mac, run `/Applications/Tailscale.app/Contents/MacOS/Tailscale serve status`. It should
   show your `.ts.net` address, `(tailnet only)`, and `proxy http://127.0.0.1:8788` (or `8787`).
   If it's empty, repeat step 4.
4. A "certificate" error on the first visit usually clears after a minute. HTTPS links are created
   on first use.

To stop sharing Tabbie over Tailscale: `/Applications/Tailscale.app/Contents/MacOS/Tailscale serve reset`.

**Why this is safe:** Tailscale Serve only answers devices signed in to your Tailscale account.
Caddy also refuses anything that isn't a home-network or Tailscale address, and the WebUI still
asks for your password. Nothing is opened on your router, and port 8787 is never exposed to the internet.


### Install on Windows

Open **PowerShell** (not as administrator) and paste:

```powershell
git clone https://github.com/aaronyaml/Tabbie.git $HOME\hermes   # %USERPROFILE%\hermes is required for now
powershell -ExecutionPolicy Bypass -File $HOME\hermes\bin\setup.ps1
```

No Git yet? Setup can't clone itself: run `winget install Git.Git` first, then open a new PowerShell.
`setup.ps1` installs [uv](https://docs.astral.sh/uv/) (which brings Python), then walks through the same
steps as on a Mac, in the terminal, asking before each install or change. Tools come from their
official sources: Hermes Agent and Claude Code from their PowerShell installers, Codex, Caddy and
Node.js from their release downloads (Node checked against its published checksums), into your own
user folders. No administrator rights.

What's different from a Mac:

- **Background services**: one small supervisor (`bin\tabbie-svc.pyw`) starts when you sign in to
  Windows (your user's Run key) and keeps the WebUI, HTTPS proxy, helper and `hermes.local` running,
  restarting any that stop; it also runs the nightly Dreamer at 03:30. `bin\hub.cmd` replaces
  `bin/hub` (`hub health`, `hub restart`, `hub logs supervisor` …). Turn it all off with
  `uv run --no-project python bin\tabbie-svc.pyw uninstall`.
- **Hermes' own files** live in `%LOCALAPPDATA%\hermes` (Hermes Agent's Windows default), not `~/.hermes`.
- **API keys** you add for other providers go to **Windows Credential Manager** (generic credentials
  named `tabbie-provider/<provider>`).
- **Certificate**: setup adds Caddy's local certificate to your user's trusted roots (Windows asks
  you to confirm). The phone steps are the same as on a Mac.
- **Firewall**: the first start may ask to let Python and Caddy through; allow **private networks
  only**. Port 8787 stays on 127.0.0.1 as on a Mac.
- Plugin folders are linked with directory junctions (Windows only allows symlinks with Developer
  Mode).

---

## Using it

### Notifications on your phone

On your phone, tap **Turn on** in the card on the home screen (shown once), or in **Settings → Preferences**,
under Browser notifications, tap **Notify this device**. iOS asks for permission at that tap. Tabbie then
pings that phone or browser when a job finishes, asks you something or has a plan to approve, even with
Tabbie closed. On iPhone, open Tabbie from its home-screen icon first (iOS 16.4 or later) and use an
`https://` address (`https://hermes.local` or your Tailscale one). The push itself is empty: Apple's or
Google's push service only carries a ping, and the phone then asks Tabbie (behind its password) what
happened. Keys and subscriptions stay on the Mac in `state/push/`.

### Share to Tabbie from any iPhone app

iOS doesn't let web apps appear in the share sheet, so a one-time Shortcut does it:

1. Open **Shortcuts**, tap **+**, and name it **Share to Tabbie**.
2. Tap the **(i)** button and turn on **Show in Share Sheet** (accept Text, URLs and Safari web pages).
3. Add **URL Encode** (input: *Shortcut Input*).
4. Add **Open URLs** with `https://hermes.local/?share=` followed by the **URL Encoded Text** variable
   (use your Tailscale address instead if you set that up).

Share a link or some text, pick **Share to Tabbie**, and Tabbie opens a new chat with it in the box,
ready for you to add a line and send. Nothing is sent by itself. It opens in Safari, so sign in there once.

### Updates

Tabbie checks GitHub ([aaronyaml/Tabbie](https://github.com/aaronyaml/Tabbie)) for a newer version
when you open the WebUI, when you come back to its tab, and every 5 minutes while it's open, so a new
version shows within about 5 minutes without a reload.
Checking is read-only: nothing is downloaded until you say so. Installs from before the update
checker existed need one manual update first: `cd ~/hermes && git pull`, then `bin/setup`.

- **In the WebUI**, a card appears bottom-right: *Tabbie update available*, with the list of changes.
  It pops up by itself (no reload needed). **Update** downloads it. **Later** hides that version for a day;
  a newer one shows straight away. Settings → System → **Check for updates** works any time.
- **In the Terminal**, run `bin/hub update`. It shows the changes and asks before downloading.

Before switching to the new version, Tabbie unpacks it to one side and installs everything it needs
(packages as ready-made builds for your Mac's chip, a matching Python if needed) and checks its code
and HTTPS settings. If any of that fails, the update isn't installed and nothing changes; the card
says which step failed. That way new code never starts before what it needs is on your Mac.

After downloading:
- **Restart now**, or answer yes in the Terminal, restarts the services that changed. Updating never
  interrupts work: downloading leaves running jobs (and the Motion studio folder) alone, and if a
  request, worker, Motion render or chat reply is running, the restart is scheduled instead and happens
  by itself about a minute after everything finishes. Updates to the hub's plugins also restart the
  WebUI (chats run them there), and the page reloads itself once it's back.
- Interface-only updates just need a page reload.
- New background services an update brings are installed automatically (see
  [Start the services](#start-the-services)). If the update changed other setup steps, it tells you
  to run `bin/setup` again.

After a restart, Tabbie checks for up to two minutes that every restarted service is answering. If
one isn't, it goes back to the version you had before (your own edits stay), restarts again, and
tells you the update didn't finish. A separate updater (`bin/tabbie-update`, the `ai.hermes.updater`
service, standard Python only) does this, so it works even when the helper itself is what broke. If
the helper stops starting for 10 minutes, the updater installs a newer version if there is one, or
else goes back from an update made in the last day. Services that keep stopping straight after
starting wait longer before each retry (up to 10 minutes) instead of restarting every 10 seconds.
By hand: `bin/tabbie-update status`, `bin/tabbie-update rollback`.

**Package and tool versions.** Every Python package Tabbie's services install, including the ones
those pull in, is locked to an exact version with checksums in `requirements/*.txt`, chosen so each
installs as a ready-made build on Apple silicon and Intel Macs (Python 3.12 to 3.14). After changing a
`requirements/*.in` file, run `bin/lock-deps`: it re-locks and checks every package on both chips. The
Motion studio's npm packages are locked in its `package-lock.json` (installed with `npm ci`), and
`bin/install-tool` installs the tested versions of Caddy, Node, uv, Codex and Claude Code
(`TOOL_LATEST=1` for the newest).

**WebUI and Hermes Agent versions.** Tabbie is built on two other projects and reads some of their
internals, so `config/upstream.lock` records the versions it was tested with. Setup installs exactly
those, an update that moves the lock moves the WebUI forward to match (never back), and Tabbie's small
WebUI fixes (`webui-patches/`) are applied at setup and after every update. Settings → System says if
a fix no longer fits or if something Tabbie relies on has changed. `bin/upstream status` shows the
details; `bin/upstream sync` moves both forward to the tested versions.

If an update changes a file you've edited, your copy is saved to `backups/update-<time>/` and
then replaced, so the update always lands. Edits to files the update doesn't touch stay. To check another repo or
branch (e.g. your fork), or to turn checking off, edit `updates:` in `config/router.yaml`.

### Page addresses

Every page has its own address, so a refresh (or a bookmark) lands you back on it instead of the chat:

| Address | Page |
|---|---|
| `/` or `/session/<id>` | Chat |
| `/projects` | Projects |
| `/motion`, `/motion/<id>` | Motion studio |
| `/tasks`, `/todos`, `/skills`, `/memory`, `/workspaces`, `/profiles`, `/insights`, `/logs`, `/settings` | That page |
| `/settings#appearance`, `/settings#preferences`, `/settings#providers` … | That part of Settings |

Reloading a chat shows a skeleton of the chat (its title and message shapes) until the messages arrive,
never the empty New chat page.

These go through Caddy (`https://hermes.local` or your Tailscale address).

### Routing

| Route | When | Flow |
|---|---|---|
| **Hub** | General chat with no project selected | The hub answers directly |
| **Hub tools** | Your own todos and scheduled tasks: "add 'call the bank' to my todos", "remind me every Monday at 9 to send the report" | The hub does it with its own tools; it shows up in the Todos and Scheduled pages |
| **Worker** (default) | Clear, scoped work: "fix this error", "run the tests", "make the button black" | The best-value model (or the chat's pick) runs in the project, in Claude Code or Codex; follow-ups resume the same session (≤ 2 h) |
| **Planner → approval → worker** | Broad or ambiguous work: features, migrations, architecture, several deliverables | The planner (`planner.model: auto` = the best-value top-tier model you have signed in) asks material questions or proposes a plan. You approve, it writes a brief, and the worker executes with the brief, your original prompt and the original attachments |

- Message prefixes:
  - `@claude …` runs Claude now.
  - `@astra …` / `@plan …` goes through the planner.
  - `@project:<name> …` picks the project.
- Approval replies:
  - `yes` / `go` approves;
  - `yes but …` approves with changes;
  - anything else revises;
  - `cancel` drops the request.
- Execution of a planned request is refused in code unless it was approved.
- Every reply starts with `Route: …`. The full decision log is at `bin/hub logs decisions`.
- The model under each reply is the one that did the work (e.g. `Opus 5.5 (low)` from the composer's picker). Hover it to see the hub model that routed and relayed it.

### Projects

<p align="center">
  <img src="docs/images/project-home.png" alt="An Acme project's home: stats, New task and Run Dreamer, the tab bar, and its linked repos" width="900">
</p>

A **Project** groups the folders or repos that make up one product. Nothing becomes a project
automatically. In the WebUI, open the rail → **Projects** → **New project**:

1. Name it and add folders. Pick from suggested repos (git repos no project has claimed yet, ranked by how
   well they match the name you're typing), browse, or type a path, and select several at once.
2. Choose the primary folder; workers start there and get the others as extra directories.
3. **New task** opens a session that knows the project. Workers get a short context block, never memory dumps.

The project home has tabs for:

- folders, sessions and memory (search it, or delete entries);
- the Dreamer (findings with evidence; approve or reject proposals with a diff);
- skills, instructions, architecture and settings.

<p align="center">
  <img src="docs/images/phone.png" alt="On a phone: a project home, the multi-select folder picker, and a Dreamer proposal with its diff" width="900">
</p>

Folder access is limited to linked folders under your home folder. It never includes hidden folders
(`~/.ssh`…), personal folders (Documents, Desktop…) or Tabbie's own state.

For lighter routing, `config/projects.yaml` names folders the router can target, and
`/cc workspace create <name> <folders…>` makes a multi-folder workspace.

### Memory and the Dreamer

- `memory/` is a separate git repo:
  - Markdown memories with provenance, scoped `global/`, `projects/<id>/` or `agents/<a>/`;
  - every write is locked, hash-checked and committed.
- **Workers can't edit memory.**
  - They file proposals (`hmem propose …`); the Dreamer's auto-policy applies safe ones, the rest wait
    for you in the WebUI or `hmem approve <id>`.
  - Content from web pages or tools stays marked `external` and is never injected into a prompt as fact.
- **The Dreamer** (`hmem dream`, nightly, or after N sessions) looks for repeated failures, and
  for preferences and rules you state in chats ("I like…", "always use…", "never…"), from the WebUI
  as well as the CLI. A preference stated once is enough. It files a few proposals, each with the
  quote as evidence, and applies them itself (`memory.auto_approve`, on): your own verified words,
  and agent findings from sessions that read no external content. Never skills, never untrusted or
  scan-flagged text, never agent text over a memory you wrote; vague ones ("the idea of that") are
  dropped. Anything else waits for review. In a project it only reads that project's sessions; the
  Projects rail shows a "to review" badge when proposals are waiting. Every change is a git commit
  in `memory/` (`hmem history`, `hmem rollback`).
- CLI reference: `hmem search|read|proposals|show|approve|reject|history|rollback|stats|doctor`, and
  `hmem project …`.

<p align="center">
  <img src="docs/images/dreamer.png" alt="The Dreamer tab: last dream, sessions analysed, pending proposals and findings with evidence" width="900">
</p>

Design notes: `docs/memory/ARCHITECTURE.md`, `docs/projects/ARCHITECTURE.md`.

### Attachments, agents, questions, takeover

- **Attachments** (uploads, `@file:` refs, pasted paths):
  - stored byte-exact and read-only under `state/requests/<id>/attachments/` (these copies are
    dropped after `retention.attachments_days`, 30; replies and images in old chats stay);
  - a manifest records each file's name, type, size and sha256;
  - derived files (extracted ZIPs, PDF text, media info) sit beside the originals.
  - never picked up: keys and credential files (`.ssh/`, `*.pem`, `id_*`, `*.token`, cloud/CLI
    configs) and Tabbie's own `~/.hermes/` state except WebUI uploads; at most 40 files and
    `max_total_mb` (1000) per message.
- **Agents panel**: each reply shows a live block of the worker and its subagents (status, latest
  step, tokens, time). The Agents pill opens the whole session; tap a request or an agent there to drill
  into it: the prompt it was given, every step it took (paged, live while it runs) and its output, with
  long fields shown in full on **Show more**. **Stop** ends a running worker and keeps the work so far. Finished jobs list the files they
  changed and a command to resume the session in a terminal.
- **Live timeline**: while a worker runs, the short lines it writes between steps type into the reply,
  each followed by the step it led to (an icon per kind: command, file, image; green done, red failed),
  with "· N running tasks" beside the status. Once the reply finishes it folds into "N updates · N steps".
- **Images in the chat**: when a worker takes a screenshot or makes an image you should see, it writes
  `ATTACH: <path>` and the image shows in the reply straight away, mid-run. Tap one to open it: swipe
  between the chat's images, pinch or double-tap to zoom, swipe up or down to close. Only images inside
  the project or the request's own folder are shown; anything else says why it couldn't be.
  `bin/attach-images <request-id> --allow <dir>` adds images to a finished reply by hand.
- **PDFs in the chat**: a worker can attach a PDF (a report, an export) the same way, with an
  `ATTACH: <path>.pdf` line in its final message. The reply shows it as a file card you can open and download.
- **Pictures, colours and charts inside the answer**: an image the worker attaches in its final message
  renders right where it wrote it, mid-answer, at reading size (e.g. the app icon a colour was sampled from).
  Every hex colour in a reply (`#FDBB1B`) gets a colour chip; tap it to see the colour big, with its RGB, and
  copy either. A fenced ` ```chart ` block of JSON draws a chart in place (bar, line, area, pie, donut) that
  follows the theme, shows values on hover and flips to a table.
- **Answers read like a chat app**: a finished reply opens with one quiet line ("Worked for 56s ›"); agents,
  tokens, steps and changed files open from it. While it works, the status line under the reply is the only
  indicator; tap it for the same details.
- **Replies type out live**: while Claude Code writes its answer, the words appear in the chat as they come
  (like ChatGPT), above the live status line; the finished reply then takes their place.
- **Team** (optional, Settings → Accounts → Team): share projects live with your team. Tabbie knows no team
  by name: you type your team relay's address and Tabbie checks it is one (`/.well-known/tabbie-team` must
  answer protocol `tt1`; the name shown comes from the relay). Then **Get a code**, sign in on the relay's
  site with your passkey and enter it there, comparing this Mac's fingerprint. Switch on the projects to share:
  every chat in them streams to your team's devices (prompts, replies as they're written, progress), signed by
  this Mac and encrypted with a team key the relay never sees; other projects never leave the Mac. Joining a
  team that already exists takes an invite code (`TT1-…`, **Invite** on a teammate's Mac): the team key comes
  from their Mac, so signing in with **Get a code** alone shows **One more step** and asks for that code. When a new
  phone or laptop asks to see your sessions, Tabbie asks **A new device wants in**: type the code that device
  shows to approve it (Tabbie never shows the code itself). A shared project you made is also set up on each
  teammate's Mac by itself: their Tabbie clones its GitHub repos (into `~/Tabbie Team/<project>`, or uses a clone
  they already have), makes the project with your instructions and memories, keeps the clones fast-forwarded,
  and tells their agent to work on its own branch and open pull requests. Your copy stays the main one; folders
  not on GitHub stay on your Mac, and if their GitHub sign-in can't open a repo, Settings → Team says so.
  After an update Tabbie offers this once. Under the
  hood it's `bin/tt` (`team/`), also usable by hand: `tt connect URL`, `tt pair`, `tt approve CODE`,
  `tt share PROJECT`, `tt status`. Protocol and relay API: [docs/team/PROTOCOL.md](docs/team/PROTOCOL.md).
- **Connections** (sidebar, under Scheduled; `/connections`): MCP servers connected to Tabbie itself, so
  every chat can use them whichever model runs it (Claude Code, Codex/GPT, hand-offs), the moment they're
  added, no restart. Each app is a tile with its own icon: **Connect** (blue) or **Connected** (grey: a menu
  to switch it off for chats, check the connection and list its tools, reconnect or disconnect). Ready now:
  Notion, Linear, Higgsfield, Vercel, Meta Ads (sign in), GitHub (a token). "Not yet", at the back: Gmail,
  Google Calendar, Drive, Docs and Slack (they need your own OAuth client first), ElevenLabs (only lets
  apps it knows sign in). **Add custom** takes any MCP server link and works out how it signs in (its own
  sign-in page, a token, your client ID, or nothing). Sign-in opens in a small window and comes
  back by itself (on the iPhone home-screen app it takes over the view instead). Tokens stay in the
  Keychain (`tabbie-mcp`) and never reach a worker: Claude and GPT runs talk to the apps through
  Tabbie's local proxy (`127.0.0.1:8795`, run by the helper), which adds the current token to every
  request and refreshes it when it expires or is refused, so one run refreshing a sign-in can't cut off
  another run's session. A run only holds a signed key for the proxy (`TABBIE_APP_<NAME>`, an environment
  variable, never a file or command line). Settings → System's read-only MCP list (the
  hub's own config.yaml servers) points here. Workers are told which apps are connected and use them
  whenever they help, unasked. Typing **@** in the message box lists the connected apps (filtered by the
  letters typed; arrows, Enter or Tab to pick); `@Notion …` or "use Notion" makes the worker use that app,
  and tagging one that isn't connected gets a pointer to Connections. The note rides at the end of the
  task, so the cached system rules don't change. Each app can be switched off without
  disconnecting. Code: `plugin/command-centre/mcp_apps.py`.
- **Secrets in 1Password** (optional): API keys live in a 1Password vault ("Tabbie") that a 1Password service
  account can use; its token sits in the macOS Keychain. **Settings → Accounts → Secrets** lists each key by
  name and variable (`RESEND_API_KEY`), never its value; add, replace or delete keys there. **Rotate**
  (Resend, Cloudflare API tokens) makes a new key with the provider, saves it to 1Password and shows it once
  to copy. Workers run commands as `bin/with-secrets -- <command>`, which puts the keys into that one process
  (masked in its output) and never hands over the vault token; ask for a task that needs a key ("check my
  Resend key works") and the worker uses it without you pasting anything. Workers always check the store
  first and only ask you when there's no store or the key isn't in it. Tabbie talks to 1Password through its
  Python SDK, not the `op` command-line tool, so there are no macOS "would like to access data from other
  apps" prompts and it works with nobody at the Mac. Keys you add straight in the
  1Password app (Tabbie vault) are picked up too: the variable comes from the title ("OpenAI API key" →
  `OPENAI_API_KEY`). Set up in `bin/setup` (step 10), `bin/setup --only secrets`, or Settings → Accounts → Secrets.
- **New setup steps after an update**: when an update adds a setup step this Mac hasn't been through (like
  Secrets), a small **New in Tabbie setup** card offers it once. **Set up** opens the place to do it; **Not now**
  hides it for good and says where to find it later (Secrets: Settings → Accounts → Secrets, which always has
  the full 1Password walkthrough until it's connected, or `bin/setup --only secrets`). Optional steps say so, and a step that's already set up is never offered.
- **Sources, galleries, videos, follow-ups**: web facts the worker cites show as small source chips (site icon
  and name) right where they're stated, gathered into a **Sources** panel under the answer. Several pictures in
  a row become one gallery. A YouTube link on its own line becomes a video card that plays in place. Replies can
  always end with 2-3 suggested follow-up questions; tap one to send it. Workers cite their sources, attach
  relevant pictures and draw charts (3+ comparable numbers) without being asked. Site icons and video thumbnails are fetched by
  the sidecar (one fixed icon service, bare domain only), never by the page, so replies still can't load remote
  images.
- **Memory proposals from chat**: type "approve p-20261117-6fef86" (or "reject p-…", or "approve the memory
  proposal" when only one is waiting) and Tabbie decides it straight from your message. Workers still can't
  approve memories themselves: only your own typed message counts, so a web page or file can't. Flagged proposals
  ask for "approve p-… anyway".
- **Plans**: a plan card has **Approve**, **Change** and **Cancel** buttons (typing `yes` still works).
- **Questions**: when a worker needs a decision it asks a structured question card (number keys pick
  an option; a half-typed answer is kept), and your reply resumes the same session.
- **Takeover**: if Claude hits its usage limit mid-task, Codex continues from where it stopped (and a
  Codex job at its limit moves to Claude). `/takeover` keeps a chat on Codex until you toggle it off.
- **Limits**: `/limit` or `bin/hub limits` shows % used and reset times for each signed-in subscription (in the chat: the last known numbers at once, then fresh ones in place).
- **Messages while it works**: anything you send while Claude Code is working is queued and handed
  straight to Claude, which reads it at its next step (like typing ahead in Claude Code). A queued
  message's **Send now** (or ⌘/Ctrl+Enter) stops Claude's current step so it reads your message right away. Codex runs can't
  take messages mid-run, so for those the queue sends after the reply. Queued messages survive a reload, and
  each one can be edited or cancelled before it goes. On its way it's a small "Sending to
  Tabbie" chip. Once read, the reply so far folds into a short "So far" summary (tap to open), your message follows as a
  normal bubble with its attachments, and the reply carries on under it. Tabbie keeps the record, so a reload, a restart
  and your other devices show the same. If the run ends before reading it, it goes back in the queue.
- **Ask, steer, pause or cancel while it works**: a status question ("how's it going?", "what's left?") is
  answered by Tabbie from the run's own records (steps done, what it's on now, next steps, files changed,
  pictures) and never reaches the worker, so nothing pauses, restarts or spends extra context. "pause" freezes
  the worker at a safe point (a tool running, never mid model call) and "continue" carries on; "cancel" stops
  it. Anything else is a steer for the running job, as above. Start with `ask:` or `steer:` to force either.
  The composer's stop button also stops it, and a paused run shows **Resume** on its Agents line. Works for Codex runs too (ask, pause, cancel).
- **While you were away**: workers run on your Mac, so closing the app or losing signal never stops them.
  When a phone or another browser comes back, a small centred pill above the composer (dot, count) expands
  into the updates it missed, in order with their times, plus pictures and any question waiting for you.
- **Hooked back up by itself**: if a chat loses its turn while the worker is still going (a limit or a
  dropped connection on the hub's side), Tabbie reconnects the chat to that same run after about 30 seconds, no
  message needed. Anything you type meanwhile goes to that run, and its reply is shown even if it finished unseen.
- **Recovery after a restart**: each Claude run keeps a checkpoint (its session, every step and whether it
  finished). If Tabbie restarts mid-run, the chat resumes that same session, once, and the worker is told
  which actions started but never reported back so it checks them before redoing anything. A run that
  can't resume exactly (Codex) isn't resent blindly: the card shows what finished, what is uncertain and
  what is safe to retry, with **Send again**.
- **Little things**: a "New" dot when a reply arrives while you're scrolled up; a notification
  named after the chat when a reply lands in a background tab; swipe to dismiss sheets and cards on
  a phone; **?** opens the keyboard shortcuts; the update banner watches a restart through and can
  be snoozed. Settings › **Having an issue?** opens [Tabbie's issues](https://github.com/aaronyaml/Tabbie/issues).

### Look and settings

- **Clean app layout, Tabbie's identity** (`gpt-look.*`): calm neutral surfaces, white in light mode and
  Tabbie's blue-black ink in dark, with the brand's wing gradient (blue, violet, peach) where it counts: the
  mascot over the "Afternoon, Alex" greeting with the name in the gradient, a soft brand glow behind the
  chat, the gradient ring on the focused composer, and the mascot beside Tabbie at the top of the drawer.
  The empty composer is one slim pill (**+** · Ask anything · mic). On a phone, tapping it morphs it into a
  wider squircle card: Ask anything rises above the **+** and the model and its effort come in, in plain text
  ("Opus Latest Medium"); a round gradient send slides in once you type. Leave it empty and it goes back to the
  pill. The **+** menu holds Take photo, Choose files and **Workspace** (the workspace chip left the bar). On a
  phone: a round two-line menu button and one **⋯** button instead of a title bar (⋯ holds New chat, Files,
  Pin, Rename, Add to project, Duplicate and Delete; swipe a chat left to delete it), a drawer with big rows and floating
  gradient **New**, search and settings buttons (settings opens Settings), a full-screen chat search (titles and
  message text), and Settings opens on an index of grouped rows (with a Tools group: Skills, Memory, Spaces,
  Agent profiles, Insights, Logs).

<p align="center">
  <img src="docs/images/phone-chat.png" alt="On an iPhone: the new-chat home with the mascot and the slim composer pill, the drawer with Home, Projects, More, chats and the floating gradient New, search and settings buttons, and an open chat" width="900">
</p>

- **Swipe to reply**: swipe a message left on a phone (or use its **Reply** button on desktop) to pin it above the
  composer. The sent message carries a quote of it that jumps back to the original when tapped; the whole chat
  still goes to the model.
- **Pictures and files** open in a viewer you swipe off in any direction (the backdrop fades as it goes); sideways
  pages through the chat's pictures. The **Files** button shows only while a chat is on screen.
- **Dialogs and pickers** share the glass look: confirm dialogs put the question as the title with a pill
  Cancel and a gradient action button; **Add to project** (a chat's menu on desktop) lists projects with
  colour dots and a tick on the current one.
- **Sidebar** (desktop and phone alike): New chat (Home on a phone), **Projects**, **More**, then your chats. On
  desktop Projects is a dropdown: pick a project and your next chat starts in it (for this visit only; a reload
  starts on All), or open the Projects page. **More** is a page of tiles (Motion, Scheduled, Connections, Skills,
  Memory, Spaces, Agent profiles, Todos, Insights). List pages (Scheduled, Skills, Memory, Spaces, Profiles, Logs)
  show their list in the page itself: beside the item on desktop, and on a phone the list first, then the item.
- **Chat menus** are short: no copy link, share, export or regenerate title. The agents of a reply open from
  its Agents line ("Every step, sub-agent and hand-off"); there is no Agents button in the top bar.
- **Composer**: hover animations on **+**, the model chip, mic and send; while a reply is still coming and
  nothing is typed, send turns into a stop button (a rounded square). The model picker opens as grouped cards
  with an **Effort** slider (Auto, Low, Medium, High) and, on a phone, a floating sheet with **Done**.
- **Liquid glass**: menus, sheets, file cards, the file viewer and the cards on every page
  and sub-page (Insights, Settings, Projects and their detail sheets, Motion, Spaces, Profiles …) are
  frosted glass over a slow-drifting colour glow (Projects, Motion and the chat). The backdrop bends through the edges of a few floating
  controls in Chrome and Edge; elsewhere it's plain frost. Documents, logs, editors and inputs stay
  solid. Always on (it's the standard look; there is no setting for it).
- **Font size** (Settings › Appearance) scales the whole sidebar and chat.
- **Dropdowns** across the app (workspace, project, Settings) share the model picker's look. The
  workspace menu (composer **+** › Workspace) lists **General** and your projects by name.
- **Settings › Accounts** shows what's actually connected: Claude Code and Codex (plan, signed in or
  not), the hub's login, Tabbie's Apps, services set up elsewhere on this Mac (from MCP configs and
  CLIs; only the tool they're set up in can use those) and providers linked in the model picker. Names
  and plan labels only, never a key.
- **Live replies**: the worker's words type into the chat as it writes them, from its first sentence
  (Codex: message by message). When it finishes, its reply stays on screen until the finished message
  replaces it, so nothing disappears and nothing is typed twice.
- **Settings › Preferences › Model** is the model new chats start on, kept in sync with the composer's
  picker both ways. **Hub model** picks the hub's own model (newest Claude or ChatGPT; Claude uses
  Claude Code's login, no API key).
- **Faster loads**: identical requests made at the same time during start-up share one network call,
  and Settings' version badges are cached instead of running git on every call (patch `0003`).

<p align="center">
  <img src="docs/images/settings.png" alt="Settings: the grouped sidebar (Appearance, Preferences, Accounts, Extensions, then a Tools group) and the Appearance page in glass cards" width="900">
</p>

### Choosing Claude Code, Codex or both

| Setup | Who executes | Who plans big jobs | Usage limit hit |
|---|---|---|---|
| **Both** (default) | Claude Code, or Codex if you pick an OpenAI model for the chat | Codex ("Astra") | the other one carries on automatically; both out: reset times |
| **Claude Code only** | Claude Code | Claude Code (`claude-cli` planner) | Tabbie tells you; no takeover |
| **Codex only** | Codex | Codex | no fallback agent |

Change it any time from the composer's **model picker → Agents & behaviour** (Claude Code / Codex
switches; at least one stays on; **Hand-offs**, **Takeover**, **Small commits**, **Test before done** and **Cheaper model for writing** sit below them). It applies on the next request with no restart. It's stored in
`config/agents.yaml`:

```yaml
enabled: [claude, codex]   # or [claude], or [codex]
dynamic: true              # hand-offs between them (needs both)
```

With one agent off, its models disappear from the picker, the planner switches to the agent you
have, `/limit` and `bin/hub health` skip it, and chat titles and Dreamer phrasing (which use Claude
Haiku) fall back to plain text when Claude Code is off. No file means both (older installs).

### Motion studio

**Motion** (in the rail, under Chat) makes product films cut to music: pick or generate a track, mark
the moments, approve a storyboard, and Claude Code builds and renders the film with
[Remotion](https://www.remotion.dev). `/motion <brief>` in any chat does the same from a prompt.

- **Claude Code only**: Motion runs on Claude Code and nothing else. Codex and the other providers
  aren't offered: Remotion renders in a headless Chrome, which Codex's macOS sandbox won't start, and the
  studio's skill and rules are written for Claude Code. Until Claude Code is signed in and turned on (model
  picker → Agents), Motion is hidden from the sidebar and the project pages, and `/motion` says what to do.
  The Storyboard step has a model picker with Claude models only (e.g. Opus 5.5, Sonnet 5.5, plus effort);
  that model draws the storyboard, writes the film and renders it. A film still set to a GPT model moves to
  the default Claude model.

- **Pauses at usage limits**: when Claude reaches its usage limit before or during a step, the step pauses
  instead of failing or handing over to another agent. What it already made is kept, and the step shows
  **Paused** with the reset time and a **Continue** button. Continue picks up the same Claude session where
  it stopped; **Stop** ends the step.

- **Styles**: every film is made in one style from the studio's library (`styles/`): Premium Minimal,
  Digital Brutalism, Retro Editorial, Nature Organic, Industrial Brand, Kinetic Type, Digital Scrapbook,
  Swiss International, Glyph Mosaic, Gradient Launch, Sky Meadow and Blueprint Shapes. Each one is a full motion language (look, type, colour, timing,
  transitions, camera, texture, sound). Pick one in the **Style** gallery on the new-film form or the
  Storyboard step: hover a card to play its preview, open it for the details, optionally blend in a
  second style's palette, type or texture. **Let Zoetie recommend** (the default) weighs several styles
  against your brief and says why it picked one, with one-tap alternatives. **Custom style** takes a
  description and reference videos or images, which are studied frame by frame. The choice is saved in
  the film's `project.json`; changing it keeps everything else and offers to redraw the storyboard.
  Studios made from an older template get the library added once.

- **Scenes**: a film is a sequence of scenes, and each style brings its own 3–5 scene types plus the order
  they play in (opening → development → escalation → reveal → resolution, or the style's own beats). The
  storyboard names each card's scene type and the transition into the next. For example:

  | Style | Scene types |
  |---|---|
  | Premium Minimal | Kinetic caption, Floating hero UI, Depth stack, Interaction beat, End lockup |
  | Digital Brutalism | Typed line, Counter slam, Curved image plane, Glyph word, Terminal sign-off |
  | Retro Editorial | Hero on the wall, Colour-block field, Stamp deck, Wordmark on the wall, Flat lay |
  | Nature Organic | Moodboard cluster, Full-bleed photograph, Radiance poster, Collateral still, Radiant lockup |
  | Industrial Brand | Application still, Colour-block field, Cropped letterform, Construction hold, System lockup |
  | Kinetic Type | Hyperspace arrival, Debris assembly, Living hold, Word swap on the beat, Lightning sign-off |
  | Digital Scrapbook | Cropped manifesto word, Typed thought, Keepsake ring, Heat portrait, Doodled end card |
  | Swiss International | Poster, Number plate, Module layout, Data grid, Colophon |
  | Glyph Mosaic | Glyph mark, Glyph portrait, Vortex field, Glyph hero, Glyph caption |
  | Gradient Launch | Hop word, Light tile, Product UI, Feature icons, Hero ignition |
  | Sky Meadow | Letter line, Card burst, Live card, Sky line, Lift title |
  | Blueprint Shapes | Shape slam, Frame and sparkles, Primitive play, Star bloom, Texture field |

  Open a style card in the gallery to see its scenes, sequence and an example edit.

- **Colours**: every colour in a style can be changed, and the live previews repaint as you go. Save a
  set of colours (in the gallery, or **Keep these colours** when a film is finished) for one Project or
  for all films, and apply it to the next film in one tap. Project colours are stored on the Project;
  colours for all films in the studio's `studio/colours.json`.

- **Format**: 16:9, 9:16, 1:1, 4:5, 4:3, 21:9 or a custom size, on the new-film form or the Storyboard
  step. Films are composed natively for that frame and fill it edge to edge (no bars, no 16:9 layout
  scaled down); the player takes the film's shape.

- **Films for a Project**: pick a Project in **For** on the new-film form, or press **New film** in a
  Project's **Motion** tab. Zoetie then reads that Project's folders (read only) for the product, its
  copy and its brand before it plans anything, and the tab lists the Project's films and saved colours.

- **One continuous film**: transitions are planned before the shots, and each storyboard card ends with
  how that shot flows into the next (a camera push, a matte reveal, a match cut, a zoom into a detail…).
  Hard cuts only where the rhythm or story calls for one. The studio's `MOTION_RULES.md` has the rules;
  studios made from an older template get that section added once.

- **Not installed yet?** Opening Motion shows a **Download Motion studio** button instead of the new-film
  form. It installs whatever's missing in the background (Node.js, the studio folder, its packages; about
  300 MB) and shows each step as it goes. Typing `/motion …` in a chat before then starts the same install
  and tells you to send it again when it's done. Setup step 9 does the same.
- **The studio folder** is `motion/` inside Tabbie (git-ignored), created from `templates/motion-studio/`
  by that install, so nothing has to exist beforehand. To use a studio of your own instead, copy `config/motion.example.yaml` to
  `config/motion.yaml` and set `studio:`; a folder that already has files in it is used as it is, never changed.
- **Node.js** renders the films: setup installs it (`bin/install-tool node`, nodejs.org's official build).
- **Sound effects come with it.** The studio ships a library of about 110 ready-made sound effects
  (whooshes, clicks, pops, risers, impacts, ambient beds, foley) in `public/audio/sfx/`, listed in
  `manifest.json`, with `src/audio/Sfx.tsx` to drop them into a film. Agents reuse these first, so films
  get sound without ElevenLabs. Studios made from an older template get the library added the next time
  Motion opens (only missing files; your own sounds and edits are kept). A custom studio is never changed.
- **Generate audio** uses ElevenLabs Music, which needs your ElevenLabs API key (it uses your ElevenLabs
  credits). Only that option needs it: uploading your own track works without it. Until it's linked, the
  Generate audio card is greyed out with a **Connect ElevenLabs** button inside it:
  paste your key (elevenlabs.io → Developers → API keys), Tabbie checks it with ElevenLabs and saves it
  in the studio's `.env` (`ELEVENLABS_API_KEY=…`, readable only by you, never shown again or kept in
  the browser). You can also add that line yourself. The hosted ElevenLabs MCP has no music tool.
  **Asset generation** needs Higgsfield (`higgsfield auth login` in the Terminal); until then those
  buttons are greyed out and the tooltip says how. `bin/hub health` lists both.
- Remotion is free for individuals and companies of up to three people; larger companies need a
  [Remotion company licence](https://www.remotion.dev/license). npm installs it; Tabbie doesn't ship it.

---

## Configuration

| File | What | Tracked? |
|---|---|---|
| `config/router.yaml` | Router, planner and executor settings, memory and Dreamer options. Re-read on every request | yes (defaults) |
| `config/router.local.yaml` | Optional: this Mac's own overrides of `router.yaml` (same keys, merged on top), so an update never conflicts with them | no |
| `config/agents.yaml` | Which coding agents to use: Claude Code, Codex or both | no (written by `bin/setup` / the WebUI) |
| `config/projects.yaml` | Named folders and workspaces for routing | no (from `.example`) |
| `hermes-webui/.env` | WebUI host, port and password | no (from `config/webui.env.example`) |
| `webui-extension/local.js` | Your home path and name for the extension | no (from `local.example.js`) |
| `config/motion.yaml` | Optional: a Motion studio folder of your own (default `motion/` in Tabbie) | no (from `.example`) |
| `~/.hermes/config.yaml`, `~/.hermes/SOUL.md` | Hermes Agent's own config and hub rules | outside the repo |
| `~/.hermes/team/` | Team: relay address, shared projects, this Mac's keys and trusted devices (0600 files) | outside the repo, never in git |

To change the planner, edit `config/router.yaml`; it applies on the next request.

`executor.max_parallel` (how many Claude Code jobs run at once) is fitted to the Mac: about one per 2 GB of
memory, never more than its cores, at least 2. So an 8 GB Mac runs 4. Set it in `config/router.local.yaml`
to choose the number yourself.

```yaml
planner:
  provider: codex-cli      # or claude-cli (used automatically when Codex is off)
  model: <a model your login exposes>   # list them with: /cc planner
```

If the model isn't available to your login, planning fails with a clear error and never swaps in
another model (except the limits gate's fallback, which tells you).

Speed and limits settings, also in `config/router.yaml`:

```yaml
planner:
  finalize: auto             # or always (a separate finalize call after every approval)
executor:
  worker_profile: lean       # or full
  plugins_keep: [frontend-design, impeccable, ui-ux-pro-max, taste-skill, stop-slop]
  early_start: true
  relay: verbatim            # or hub (the hub model rewrites the answer)
limits:
  block_at_pct: 95
  reserve_for_hub_pct: 90
dynamic_agents:
  models: {}                 # override the equivalent model, e.g. {claude-opus-5-5: gpt-6-astra}
  hints: []                  # optional strength hints; none = pure judgement
``` Dreamer auto-approval (`memory.auto_approve`, on) never covers skills, untrusted content or
scan-flagged proposals; set it to `false` to review everything yourself.

---

### More models: other providers and API keys

Beyond your Claude and ChatGPT subscriptions, Tabbie can run any model whose API speaks the
**Anthropic Messages API** (run inside Claude Code, pointed at that provider) or the **OpenAI Responses
API** (run inside Codex). Every Tabbie feature keeps working: narration, Stop, questions, files changed,
reviews and hand-offs.

Open the composer's **model picker → More models**, pick a provider, paste a key and **Save**. Tabbie
checks the key with the provider straight away (a rejected key isn't kept) and the provider's models
appear in the picker. Only providers you've linked are listed; long lists (OpenRouter) get a search box.

| Provider | Runs in | Billing badge |
|---|---|---|
| Anthropic API key (Claude models) | Claude Code | Pay per use |
| OpenAI API key (GPT models) | Codex | Pay per use |
| DeepSeek | Claude Code | Pay per use (very cheap) |
| Kimi Code plan · Kimi (Moonshot API) | Claude Code | Plan · Pay per use |
| GLM (Z.ai coding plan) | Claude Code | Plan |
| MiniMax · Qwen (Alibaba) · OpenRouter | Claude Code | Pay per use |
| Ollama (this computer) | Claude Code | On this computer (free) |
| Custom endpoint | Claude Code (Anthropic API) or Codex (Responses API) | you choose |

- **Billing is always visible.** *Plan* uses that provider's flat subscription, *Pay per use* bills your
  key per token (separately from any Claude or ChatGPT plan), *On this computer* is free. Nothing pay-per-use
  is ever turned on for you.
- **Keys are stored in the OS credential store**: the macOS Keychain (service `tabbie-provider`) or,
  elsewhere, the system keyring. Never in git, config, logs or a command line; the page never shows a
  key again. `config/providers.yaml` (git-ignored) only lists which providers are on.
- **Takeover and hand-offs reach further.** When a subscription is at its limit and the other one is
  out too (or not linked), the same task carries on with a linked provider's same-tier model
  (top / mid / fast), when **Takeover** is on. Anything a provider-run worker hands back to Claude Code
  or Codex runs on your subscriptions as usual.
- With no Claude or ChatGPT plan at all, a linked provider becomes the default.
- Effort (Low / Medium / High) is only offered for Claude and GPT models; other providers use their
  own defaults. Codex only speaks the Responses API, so OpenAI-compatible endpoints that only have
  Chat Completions can't be used through Codex; use their Anthropic-compatible endpoint if they have one.

## Security model

- **No secrets in the repo.** `.gitignore` excludes `.env*`, token, credential and key files,
  `memory/`, `state/` and all per-machine config. Provider logins live in each tool's own store
  (Keychain, `~/.claude`, `~/.codex`, `~/.hermes`); API keys you add for other providers live in the
  Keychain and reach a worker only through its environment.
- **Traces are scrubbed.** Keys, tokens, passwords and URL credentials are removed before anything
  is written to disk.
- **The WebUI is the only door.** It is password-protected and listens on localhost; Caddy exposes
  it to your LAN and Tailscale only. The extension's sidecar needs a token minted by the WebUI
  after a one-time consent, and it only accepts changes sent by the WebUI server process itself
  (checked per connection), so a worker that reads the token still can't use it.
  Failed logins are rate-limited per client address (Caddy's `X-Forwarded-For`, trusted from
  localhost only), so one device guessing passwords can't lock everyone else out.
- **Workers can't rewrite memory or approve anything.** Their file tools are denied on `memory/`
  and the sidecar token. User-only `hmem` commands refuse to run inside a worker, and approving,
  rejecting or deprecating needs a real terminal (a worker's shell has none). Memory files
  edited outside the store are ignored until you review them (`hmem doctor`).
- **Untrusted text stays data.** Repo files, web pages and tool output can't become standing
  instructions: they are scanned for injection, kept `external`, and never auto-approved.

Defence in depth, not a sandbox: a worker runs as your user with Claude Code's permission mode.
Use Claude Code's own permission settings for hard limits.

---

## Repo layout

| Path | What |
|---|---|
| `plugin/command-centre/` | Router plugin: `router.py` scoring, `attachments.py`, `state.py` request lifecycle, `providers.py` Claude/planner runners and auth checks, `executor_choice.py` the model picker's catalog, `model_providers.py` other providers and API keys, `projects.py`, `agents.py`, `questions.py`, `sidecar.py` |
| `plugin/fragment-memory/` | Hub memory tools (`mem_save/search/read/forget`) |
| `plugin/limits/` | `/limit` usage view |
| `plugin/workboard/` | Kanban cards and todos shared with the WebUI |
| `hmem/`, `bin/hmem` | Memory store, tracer, Dreamer, Projects registry, CLI, HTTP API |
| `webui-extension/` | WebUI extension: Apple-style skin, Projects, agents, questions, limits, workboard, motion studio |
| `webui-patches/`, `bin/webui-patches` | Small patches Tabbie carries on the upstream WebUI (e.g. lighter chat loads: screenshots left out of the transcript JSON, first page capped at 96 KB; Settings' version badges cached; fast app start: Tabbie's extension files reach the page as one cached bundle and the service worker keeps versioned scripts instead of re-downloading them on every load; big chats open without parsing their hidden model context, which stays on disk until a turn needs it; the git badge reads only chat metadata and runs its git calls in parallel). `bin/webui-patches` applies any that are missing (safe to re-run; run it after a fresh install or if `status` shows one missing); upstream's updater keeps them across updates |
| `brand/` | Icons, mascot animation frames, login skin |
| `services/` | LaunchAgent templates and the Caddyfile |
| `templates/motion-studio/` | The Motion studio's starting point (Remotion project, audio analysis, music and edit-map scripts) |
| `bin/` | `setup`, `hub` (open, cli, health, restart, logs, import, limits), `limit-gate`, `bench-latency`, service entrypoints |
| `config/` | Router defaults and the `*.example` files |
| `docs/` | Architecture notes; `docs/testing/UI_TESTING.md` is the end-to-end UI test process |
| `tests/` | Test suite |

## Tests

```bash
uv run -q --no-project --with pytest --with ruamel.yaml --python ">=3.12,<3.15" --with-requirements requirements/team.txt python -m pytest tests -q
```

The tests use temporary folders only and never touch your memory or state.

## Troubleshooting

- `bin/hub health` checks every component and prints the fix command.
- `bin/hub logs webui|gateway|caddy|mdns|sidecar|decisions` shows logs.
- **Helping someone else's Tabbie**: they press **Settings → System → Save support logs** (or run `bin/tabbie-support`).
  It saves one zip on their Desktop: a header saying what the Mac is (Tabbie version, macOS, chip, memory, tool
  versions, services, last update, anything `bin/hub health`, `bin/hub doctor` and `bin/upstream status` found) and
  the end of each log, with passwords, keys, tokens and email addresses blanked. Service logs carry the time on every
  line and are rotated at 5 MB (one old copy kept).
- `bin/hub doctor` checks Claude Code and Codex still have every option Tabbie uses.
- **Page hangs in a Mac browser**: System Settings › Privacy & Security › Local Network → allow the browser.
- **Wrong route**: `/cc route <text>` shows the score. Tune the signals in `router.py` or `router.plan_threshold`.
- **Claude refuses to run**: `claude auth status` must show a `claude.ai` login. A stray `ANTHROPIC_API_KEY` is ignored on purpose; to use an API key, add it in **model picker → More models**.
- **A linked provider fails**: **More models → the provider → Check** tests the key. Third-party models vary in how well they handle Claude Code's tools; switch back to a Claude or GPT model for heavy agentic work.
- **Planner errors**: `/cc planner` lists the models your login exposes.
- **"Can't reach Tabbie on your Mac" / "couldn't connect to the sidecar"** (agents panel, Stop, Hand-offs,
  Motion or updates don't work): Tabbie's helper isn't running. `bin/hub services` installs it if it's
  missing (common on installs older than the helper), then check `bin/hub health` and `bin/hub logs sidecar`.
  If `uv` is missing: `bin/install-tool uv`, then `launchctl kickstart -k gui/$(id -u)/ai.hermes.cc-sidecar`.
- **Restart everything**: `bin/hub restart` (installs missing services first). Don't restart while a request is running.

## License

MIT. See `LICENSE`.
