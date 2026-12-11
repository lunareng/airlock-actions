# airlock-actions

The public half of [Airlock](https://airlock.lunareng.com/docs): the action your role workflows call to get each agent run its own key. The key is a GitHub token and MCP sessions, good for one hour and no wider than the role's file in your policy repo, and it is handed back when the job ends.

The full guide is at https://airlock.lunareng.com/docs/role-workflow, and every input and output is at https://airlock.lunareng.com/docs/actions.

## Use it

In your policy repo, in `.github/workflows/role-<role>.yml`:

```yaml
permissions:
  contents: read
  id-token: write # the run's proof of who it is, for Airlock
jobs:
  run:
    runs-on: ubuntu-latest
    timeout-minutes: 50
    steps:
      - uses: actions/checkout@v4
      - uses: lunareng/airlock-actions@v1
        id: airlock
        with:
          role: triage
          signal: ${{ inputs.signal }} # the issue or pull request the run was dispatched for, for its report
      - name: run the agent
        if: steps.airlock.outputs.token != '' # empty while the role is in shadow
        env:
          GH_TOKEN: ${{ steps.airlock.outputs.token }}
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
        run: claude -p "$(cat roles/triage/BRIEF.md)" --max-turns 60
```

- **The main step** proves the run with the job's GitHub OIDC token and asks Airlock for the role's token. It masks the token, the sessions and any read-only token before anything else, and hands them to later steps only as outputs.
- **Telemetry, by default:** when your tenant sends role runs' telemetry to Airlock (one switch in Airlock's Telemetry settings, with a per-role opt-out), Airlock's answer carries Claude Code's telemetry env with a session for this run alone. The step masks the session and exports the env to every later step, live or shadow, so Claude Code sends the run's cost, tokens and tool use to Airlock with nothing to configure. It exports only `CLAUDE_CODE_ENABLE_TELEMETRY` and `OTEL_*` variables, and only to Airlock's own `/v1/otlp`; anything else, and the run goes on without telemetry.
- **The post step** runs on success, failure and cancel. It hands the token back to Airlock and ends the read-only token at GitHub. It never fails the job: if it can't reach Airlock, it says so, and the token ends with its hour.
- **In shadow** (any role whose file doesn't say `identity.key_store: airlock`), the step passes, prints what Airlock would have handed out, and leaves `token` empty. Turning the role live changes nothing in this file.
- **A refusal** fails the step with Airlock's reason and message. Each reason is listed at https://airlock.lunareng.com/docs/refusals.
- **Retries:** both steps try again only when the answer can't have come from Airlock: no answer at all, or a 500, 502, 503 or 504 without Airlock's `decision` or `error` (API Gateway answering for a task being replaced). That is up to 6 attempts, 2, 5, 10, 20 and 40 s apart plus jitter, each with a fresh OIDC token. The whole loop stays inside 110 s, so it fits a `timeout-minutes: 2` step. Each retry is one warning line. Anything Airlock said, including a refusal or its own timeout, is final.

## Inputs and outputs

| Input | Required | Default | What it is |
| --- | --- | --- | --- |
| `role` | Yes | | The role this run is: the `{role}` in `roles/{role}/role.yaml` and `.github/workflows/role-{role}.yml`. |
| `signal` | No | | What the run was dispatched for: an issue or pull request URL in your organization. Recorded for the run's report. |
| `reason` | No | | Why the run was started, as its dispatcher says: `schedule <cron>`, `routine:<name>`, or the router's rule and target (`review on acme/api#12`). Airlock records it as the run's own account, never as proof. One over 120 characters isn't sent. |
| `clock` | No | `false` | `true` when the clock started the run. Recorded the same way. |
| `airlock-url` | No | `https://airlock.lunareng.com` | Airlock's origin, and the audience of the OIDC token the action requests. |

| Output | What it is |
| --- | --- |
| `token` | The run's GitHub installation token, masked. Empty in shadow. |
| `expires-at` | When the token expires (ISO 8601). |
| `sessions` | The run's MCP sessions as JSON, keyed by connector: `fromJSON(steps.airlock.outputs.sessions).<connector>.token`. |
| `read-token` | A token that can only read the repositories the file's `run.clone` names and its writes don't. Empty when there are none. |
| `telemetry` | `true` when Claude Code's telemetry env was exported to the later steps; `false` when the tenant's telemetry is off. |
| `warnings` | What a live run of this role would meet, as Airlock says in a shadow run (a server no owner has connected, for example), as a JSON list of strings; `[]` when there's nothing. Each also shows as a warning annotation titled `Airlock`; none fails the step. |

## The gate

`lunareng/airlock-actions/gate` is the autonomy gate every repository runs on its pull requests. It scores the PR's level from the paths it touches, its `AUTONOMY.yaml` and its file in your policy repo (the stricter of the two), and labels it `level:Lx`. It fails an agent's L1 or L2 PR until your human owner approves its current commit, and says why on the Checks tab.

In your policy repo itself, a PR that changes its `config.yaml` (and the file your tenant's `policyConfigFile` names, when Airlock's answer names another) scores L2 or stricter, whatever that repo's default or carve-outs: its floors and its MCP connectors' `mode` and `deny` take effect when it merges, with no person in between. Your floors can tighten it, never loosen it. A `config.yaml` in any other repository scores as that repository's policy says.

It reads your policy repo through Airlock, so the workflow must be `.github/workflows/autonomy-gate.yml` and its job must be named `autonomy-gate`:

```yaml
name: autonomy gate
on:
  pull_request:
    types: [opened, synchronize, reopened, edited, auto_merge_enabled, auto_merge_disabled]
  pull_request_review:
    types: [submitted, dismissed]
permissions:
  contents: read
  pull-requests: write
  id-token: write   # the OIDC token Airlock reads the policy for
  actions: write    # a review re-runs the push-time job, so the PR keeps one autonomy-gate row
jobs:
  gate:
    name: autonomy-gate
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: lunareng/airlock-actions/gate@v1
```

| Input | Default | |
| --- | --- | --- |
| `airlock-url` | `https://airlock.lunareng.com` | Airlock's origin. The policy read and the head commit's stamp both come from it. |
| `rerun-wait-seconds` | `300` | On a review, how long to wait for a push-time run still going. |

| Output | |
| --- | --- |
| `level` | The PR's level, `L1` to `L4`. |
| `passed` | `true` or `false` once the level is computed; empty if the gate stopped before. |

### Airlock's App

Every role on Airlock opens its PRs as one App. A PR that App opened is an agent's, in every repository of every tenant: it needs Airlock's stamp crediting a role with its head commit, and at L1 or L2 your owner's approval. Your `config.yaml` needs nothing for this. Airlock names its own App in the policy read (`appLogin` in `POST /v1/read`), and the gate takes the login from there and the stamp from the same Airlock (lunareng/airlock#251).

- An Airlock that answers no `appLogin` fails the gate for every PR, with a message naming lunareng/airlock#251. The gate never falls back to scoring the App's PR as a person's.
- `config.yaml` may still have an `airlock:` block, which other actions read. An `airlock.app_login` there must be Airlock's own App login; any other fails the gate. An `airlock.url` that isn't the `airlock-url` input is not used, and the log says so. `airlock.stamp_wait_seconds` (default 120, at most 600) is how long the gate waits for a stamp.

### Separation of duties

When your owner's approval is what passes an agent's PR, the gate checks it against who started the run that pushed the head commit (the `startedBy` in Airlock's stamp) and who authored that commit. Set it in your policy repo's `config.yaml`:

```yaml
separation_of_duties: required   # or recorded, the default
```

- **`required`:** the approval doesn't count when your owner started that run, authored the commit, or the gate can't tell. It can't tell when the stamp has no `startedBy` (a PR not opened by Airlock's App, a re-run, a run Airlock no longer has), when GitHub links the commit's author to no account, or when `human_owner` isn't one person's login (a team). A commit pushed by a run your owner didn't start (a scheduled run, or one someone else dispatched), then their approval of it, passes.
- **`recorded`:** the approval counts, and the job summary says when the approver also started the run or authored the commit, or when the gate couldn't tell.
- Any other value fails the gate, with no level, so a typo can't turn `required` into `recorded`.

## Floors

A floor is the loosest level something may ever be, whatever a repository's policy says. The gate and validate both read yours from `floors:` in your policy repo's `config.yaml`:

```yaml
floors:
  actions:            # an action's level in repos/*.yaml (validate)
    delete_data: L1
    change_policy: L2
    send: L2
  paths:              # a path containing the word, in any case, anywhere in it (the gate and validate)
    secrets: L1
    payments: L2
```

- **A path floor is a word, matched as a substring of the whole path, lowercased.** `payments: L2` holds `src/Payments/charge.ts` and `docs/prepayments.md` at L2 or stricter. A word catches more than you might mean, so choose words that only name what you mean to hold.
- **The gate holds paths;** validate holds both kinds: no `actions.<name>` and no carve-out whose glob contains a word may be looser than its floor.
- **Without `floors`, every tenant has the same small default:**

  | Floor | Level | Why it holds for everyone |
  | --- | --- | --- |
  | a path containing `secrets` | L1 | A secret that leaks can't be taken back, in any organization. The word means one thing, so it holds almost nothing you didn't mean. |
  | `actions.delete_data` | L1 | Deleting data can't be undone. |
  | `actions.change_policy` | L2 | An agent loosening its own policy is the one change the policy can't judge, so a person approves it. |

  It is small on purpose: a longer list of words floors paths nobody meant (`ehi` is in `src/vehicle.ts`, `sms` in `src/prisms.ts`), and what is sensitive is each organization's to say. Add your own words and actions for what you hold close: payments, customer records, sending, infrastructure.
- **Yours only add to the default or tighten it.** For every key the gate and validate take the stricter of yours and the default's, so `secrets` stays L1 whatever you write. Validate fails a floor written looser than the default (`secrets: L2`, `delete_data: L3`, or `k8s-secrets: L3`, which names `secrets`), a level that isn't `L1` to `L4`, and any key under `floors` other than `actions` and `paths`.
- **The gate fails closed** on floors it can't read: the PR gets no level, and the error says which key.

## The role workflow

`lunareng/airlock-actions/.github/workflows/role.yml` is one whole role run, so a role's workflow in your policy repo is only its triggers and this call. It reads `roles/<role>/role.yaml` at the run's commit:
- the run's token, MCP sessions and telemetry from Airlock;
- the repositories it clones (on its token for those it writes to, on a read-only token for the rest);
- `gh-read`, gh on that read-only token, only for a role whose file declares `run.clone_reads: [pull_requests]`, so its agent can read the pull requests of the repositories it only clones (allow it in `run.bash` like any command; validate flags the declaration as a widening);
- its model, turns, allowed tools and minutes.

```yaml
name: role triage
on:
  workflow_dispatch:
    inputs:
      signal:
        type: string
        default: ""
      reason:
        type: string
        default: ""
      clock:
        type: boolean
        default: false
permissions:
  contents: read
  id-token: write
concurrency:
  group: role-triage
jobs:
  run:
    uses: lunareng/airlock-actions/.github/workflows/role.yml@v1
    with:
      role: triage
      signal: ${{ inputs.signal }}
      reason: ${{ inputs.reason }}
      clock: ${{ inputs.clock }}
    secrets:
      CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

The file must be `.github/workflows/role-<role>.yml` on your policy repo's default branch. Airlock accepts this workflow only at a release tag or a release's commit, never a branch (`workflow_unreleased`).

| Input | Default | |
| --- | --- | --- |
| `role` | | The role's name. |
| `signal` | `""` | A signal URL for the run to lead with. |
| `reason` | `""` | Why the run was started (the clock and the router set it), for the run's record at Airlock. |
| `clock` | `false` | `true` when the clock started the run. |
| `runner` | `ubuntu-latest` | The runner label for the run's jobs. |
| `airlock-url` | `https://airlock.lunareng.com` | Airlock's origin. |
| `git-email-domain` | `users.noreply.github.com` | Commits are by `<role>@<domain>`. |
| `claude-code-version` | `2.1.304` | The Claude Code release the run installs. |

## Validate

`lunareng/airlock-actions/validate` checks your policy repo on its pull requests. It covers every `repos/*.yaml`, `AUTONOMY.yaml` and `roles/*/role.yaml`, against two things:
- **the schemas Airlock publishes,** fetched at run time, so your repo keeps no copy;
- **the rules every tenant shares:**
  - your `config.yaml` floors read cleanly, and none is looser than the default ([Floors](#floors));
  - no action or path above its floor;
  - carve-outs only tighten;
  - each repository file names its own repository;
  - a role's repositories are your organization's, and the ones it writes to have a policy file;
  - a role's brief and goals exist;
  - an L4 judge runs in CI, with a check.

Each problem is an error annotation on its file and line. With `base`, a level loosened since that commit, or a removed carve-out, is a problem too: a loosening waits for your human owner.

```yaml
on: pull_request
permissions:
  contents: read
jobs:
  validate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: lunareng/airlock-actions/validate@v1
        with:
          base: ${{ github.event.pull_request.base.sha }}
```

| Input | Default | |
| --- | --- | --- |
| `airlock-url` | `https://airlock.lunareng.com` | Where the schemas are published. |
| `base` | `""` | A commit to compare levels with; any loosening since it is a problem. |

Output `problems`: how many it found.

## The review

Reviews can also use the connected Codex GitHub app with `provider: codex`, without a Claude CLI credential. The default remains Claude. Both paths preserve the existing check names and current-head human approval rules. See [review providers](review/README.md) for trust, charter checks, security, setup and failure behavior.

`lunareng/airlock-actions/review` has Claude review each pull request against the autonomy charter: signal, intent, floors, proof, secrets and goals. The review's last line is its verdict on the PR's head commit, and the action turns that verdict into the job's result, so the `claude-review` check is one your branch protection can require. `lunareng/airlock-actions/review/security` runs an advisory `/security-review`. Both are composite actions, so the checks keep your jobs' names.

The verdict binds only agents' PRs. An agent's PR passes on a PASS for its current commit, or on a person's approving review of that commit. Anyone else's PR gets the verdict as a warning, because the person who merges it is its reviewer.

```yaml
on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]
  pull_request_review:
    types: [submitted, dismissed]
permissions:
  contents: read
  pull-requests: write
  issues: write
  id-token: write
jobs:
  review:
    name: claude-review
    if: ${{ !github.event.pull_request.draft }}
    runs-on: ubuntu-latest
    steps:
      - uses: lunareng/airlock-actions/review@<release commit>
        with:
          claude-code-oauth-token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
  security:
    name: claude-security-review
    if: ${{ github.event_name == 'pull_request' && !github.event.pull_request.draft }}
    runs-on: ubuntu-latest
    steps:
      - uses: lunareng/airlock-actions/review/security@<release commit>
        with:
          claude-code-oauth-token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

| Input | Default | |
| --- | --- | --- |
| `claude-code-oauth-token` | | Required: the token Claude Code runs on. |
| `agent-logins` | `*[bot]` | The logins whose PRs the verdict binds. `*` is the only wildcard. (review only) |
| `human-owner` | `the human owner` | How the reviewer names who merges L1/L2 PRs. (review only) |
| `provider` | `claude` | `claude` or `codex` (the connected GitHub app). |
| `codex-wait-seconds` | `900` | Maximum wait for a current-head app receipt. |
| `model` | `claude-opus-5-5` | The Claude model; the Codex app chooses its own model. |

## Validate

`lunareng/airlock-actions/validate` checks your policy repo on its pull requests. It covers every `repos/*.yaml`, `AUTONOMY.yaml` and `roles/*/role.yaml`, against two things:
- **the schemas Airlock publishes,** fetched at run time, so your repo keeps no copy;
- **the rules every tenant shares:**
  - your `config.yaml` floors read cleanly, and none is looser than the default ([Floors](#floors));
  - no action or path above its floor;
  - carve-outs only tighten;
  - each repository file names its own repository;
  - a role's repositories are your organization's, and the ones it writes to have a policy file;
  - a role's brief and goals exist;
  - an L4 judge runs in CI, with a check.

Each problem is an error annotation on its file and line. With `base`, a level loosened since that commit, or a removed carve-out, is a problem too: a loosening waits for your human owner.

```yaml
on: pull_request
permissions:
  contents: read
jobs:
  validate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: lunareng/airlock-actions/validate@v1
        with:
          base: ${{ github.event.pull_request.base.sha }}
```

| Input | Default | |
| --- | --- | --- |
| `airlock-url` | `https://airlock.lunareng.com` | Where the schemas are published. |
| `base` | `""` | A commit to compare levels with; any loosening since it is a problem. |

Output `problems`: how many it found.

## Stack maintenance (engine; rollout pending)

[`restack/`](restack/README.md) prepares and verifies dependent PR branches after their bottom PR merges,
then publishes the stack with one atomic push and explicit leases. It defaults to a read-only dry run and
requires an existing scoped App token. No merge-event hook or production activation is installed here;
[autonomy#79](https://github.com/lunareng/autonomy/issues/79) tracks the remaining integration and rollout.

## The review workflow

`lunareng/airlock-actions/.github/workflows/review.yml` has Claude review each pull request against the autonomy charter: signal, intent, floors, proof, secrets and goals. The review's last line is its verdict on the PR's head commit, and its `claude-review` job turns that verdict into a check your branch protection can require. It also runs an advisory `/security-review`.

The verdict binds only agents' PRs. An agent's PR passes on a PASS for its current commit, or on a person's approving review of that commit. Anyone else's PR gets the verdict as a warning, because the person who merges it is its reviewer.

```yaml
on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]
  pull_request_review:
    types: [submitted, dismissed]
permissions:
  contents: read
  pull-requests: write
  issues: write
  id-token: write
jobs:
  review:
    uses: lunareng/airlock-actions/.github/workflows/review.yml@<release commit>
    secrets:
      CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

| Input | Default | |
| --- | --- | --- |
| `runner` | `ubuntu-latest` | The runner label for both jobs. |
| `agent-logins` | `*[bot]` | The logins whose PRs the verdict binds. `*` is the only wildcard. |
| `human-owner` | `the human owner` | How the reviewer names who merges L1/L2 PRs. |
| `model` | `claude-opus-5-5` | The model both reviews run on. |

## Versions

Every release has an exact tag (`v1.0.0`) and a major tag (`v1`) that moves to the newest release of that major. Pin `@v1` to follow releases, or a release's full commit SHA to stay put; Dependabot's `github-actions` ecosystem keeps either current. Breaking changes come only in a new major. The action sends its version to Airlock as the `Airlock-Action` header.

## Develop

No dependencies: `src/` is what runs, on the runner's own Node.

```bash
npm test                          # both steps against stand-ins for GitHub and Airlock, no network
python3 test/gate/test_gate.py    # the gate's scoring, verdicts and re-run plan (needs pyyaml)
python3 test/gate/test_policy.py  # its policy read, against a stand-in Airlock and GitHub on 127.0.0.1
```

CI also runs the action on a real runner against a stand-in Airlock (`.github/workflows/test.yml`). In that run, a job whose agent step fails still hands its token back, and the job's log shows the token only as `***`.
