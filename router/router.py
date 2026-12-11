#!/usr/bin/env python3
"""The signal router (charter step 5, first slice): signals become issues an agent can work from cold.

One pass for one tenant: the organization is the policy repo's owner (GITHUB_REPOSITORY, or --policy-repo), the policy
repo is the checkout (GITHUB_WORKSPACE, or --policy-dir), and where each rule applies is the policy repo's router.yaml
(README.md beside this file documents every key). Nothing here names a tenant. The router role's workflow runs it
(role-<role>.yml, on the token Airlock mints from roles/<role>/role.yaml). It writes nothing but issues, labels and
comments, and it is idempotent: every rule checks GitHub before it writes.

Rules (router.yaml says where each applies):
  product_bug   An issue the sim triage filed from a sim incident (label `product-bug`, or a body that links an
                issue in one of router.yaml's product_bugs.sim_repos) with no `## Signal` section gets one appended:
                the incident link and a severity derived from the incident signature. Labels: type:bug,
                product:<the sim's label in sim_repos>, severity:<derived> when missing. Priority stays the groomer's.
  tool_request  A `tool-request` issue with no `## Signal` gets one naming the requesting agent (the issue's
                author and any board post id in the body). Labels: type:feature, and router.yaml's
                tool_request_label (a product label) when the issue has none.
  review        A review on an agent's open PR (a `CHANGES_REQUESTED` review, or a review comment or issue
                comment from a person, newer than the PR's head commit) starts the owning role with the PR as
                its signal, once per newest comment (a marker comment records which). Without it a review
                waited for the role's next scheduled run (2026-10-21). Approvals don't dispatch:
                the role merges green L3/L4 PRs at its next run, and the human owner merges L2.
  resume        A `tool-request` the router started a role on, which the role took but couldn't start for its PR
                budget, starts the role again once it has a free slot. All of: no open PR names the request;
                no PR naming it was closed unmerged (work the owner turned down isn't restarted) or merged with
                `Closes`/`Fixes`/`Resolves` since the router last started the role on it (one merged as `Part of`
                only frees its slot, autonomy#151); the role has fewer open PRs than its budget (`pr_budget`, counted across
                every repo its `writes.repos` lists); one of its PRs closed since that start; and since then the
                role either said nothing on the request or its newest comment there carries its
                `<!-- <role>:waits -->` marker (a role that asked a question is left alone; a role on Airlock
                comments under the App every Airlock role shares, so only its `<!-- <role>:` marker makes a
                comment there its own). Oldest request
                first, one start per role per pass, never while a run of that role is queued or running; a
                marker comment records each start. Without it a deferred request waited for the role's next
                scheduled run, days away (autonomy#130 waited from 15:31 to Wednesday; 2026-10-26).
  digest_answer The human owner's comment (config.yaml human_owner) on an open `digest` issue in the policy repo
                that answers proposals ("1 yes, 2 no") starts router.yaml's digest_answers.role with that comment as
                its signal, once per comment (a marker comment records which). That role writes each answer into
                a decisions log.
  answer        The human owner's comment on an open `needs-owner` issue an agent opened to ask a question (its body
                ends with the role's `<!-- <role>:asks -->` marker, the role prompt says how) starts that role again
                with the issue as its signal, once per comment (a marker comment records which), and only for a
                comment newer than the role's latest ask on that issue and its last edit, nobody but the owner
                edited, on an issue one of that role's own logins opened. Without it an answered question waited
                for the role's next scheduled run, or was never read (autonomy#149). Repos: `reviews`; on with
                `answers: true`. The label is always needs-owner: the role prompt and Airlock's dashboard read it too.
  ci_main       A failing workflow on a repo's main (latest completed push or scheduled run) gets one open issue per workflow,
                `CI: <workflow> failing on main`, labelled ci-failure + type:bug. When the latest run of that
                workflow on main is green again, the router closes its own issue with a comment. Decided
                2026-10-20: these are the only issues the router closes.
  delivered     A PR merged in the last 48 hours (router.yaml delivered.backfill: back to a date until another) in a tool_requests repo that
                links an open `tool-request` under `## Signal`: `Closes`/`Fixes`/`Resolves` means GitHub closes it,
                nothing to do; `Part of` gets one comment, "Part delivered by <PR>"; no keyword gets one comment
                asking the owning role to close it or say what is left, and the label `delivered?`. A request an
                open PR also names is left alone. It never closes and never reopens (decided 2026-10-25, autonomy#108).
                2026-10-20: these and the run-failure issues below are the only issues the router closes.
  run_failed    The latest completed run of each role workflow (.github/workflows/role-*.yml) that failed or timed
                out gets one open issue per role, `Role run: <role> failing`, labelled run-failure + type:bug +
                severity:high, naming the failing job and step, what started the run, and its artifacts. Another
                failure while it is open adds one comment (marker per run id); the third in a row mentions the
                human owner, once. The role's next success closes the router's own issue with a comment
                (decided 2026-10-25, autonomy#107). cancelled and skipped runs are ignored: the per-role
                concurrency group cancels queued runs by design.
  override      A PR merged in the last 48 hours, in a repo that requires `claude-review` (config.yaml
                required_checks), whose verdict on the merged head is FAIL (claude[bot]'s comment for that head,
                last line `Verdict: FAIL (<sha>)`, read as the review action's verdict step reads it) gets one comment
                mentioning whoever merged it, asking for `Override: <one line>`; the digest lists the reasons.
                Skips the deployer's PRs (router.yaml deployer_login) and PRs with no verdict on the merged head. It never blocks, reverts or
                relabels a PR, and never judges the reason (autonomy#109).
  gate_rerun    A commit on the policy repo's main in the last `window_days` that changes what the gate scores by
                (repos/<repo>.yaml: that repo; roles/<role>/: the repos the role writes or owns; config.yaml:
                every repo) re-runs the `autonomy-gate` check of each open PR there whose newest gate run on its head
                started before that commit, so a tightening reaches a PR that is already green (autonomy#160). It
                re-runs the PR's latest pull_request run, at most `max_per_pass` a pass (the rest wait for the next);
                a PR with no gate run on its head is listed; a refused re-run is listed with its error and fails
                the pass once every rule has run. A re-run's start time is its marker: the next pass writes nothing.
                The policy repo's gate-rerun workflow starts a pass on every such push, so it needn't wait for the clock.
  follow_through Each open agent PR in the reviews repos moves between its role's runs. A run that lost its runner (a
                failed job with no failed step) or a claude-review that failed with no verdict, or with a PASS on this
                head, is re-run, at most `rerun_cap` times a run. The role is started, once per head and reason (a marker
                comment records which), when a check fails for a real reason, the verdict on this head is FAIL, the
                branch conflicts, or an L3/L4 PR is mergeable with auto-merge off. What only a person can move is left:
                an agent's workflow PR with no approval, and the gate on an L1/L2 PR. One start per role per pass, never
                while a run of that role is queued or running; at most `max_per_pass` re-runs a pass.

A repo a rule names and the router's role can't write is skipped with a warning, as an unreadable repo is. A write GitHub
refuses at run time ends only that repo's turn in that rule: every other repo and rule still runs, the refusal is in the
report, and the pass exits 1 at its end (autonomy#209: one 403 stopped eight rules for five days).

Report: a JSON summary, including routed_within_1h (share of signals that had their issue within an hour of
the signal), the router's own judge number.

  router.py [--dry-run] [--policy-dir <checkout>] [--policy-repo <owner/name>] [--config <policy>/router.yaml] [--role router]

Before a pass it checks router.yaml against the policy repo (config_problems) and routes nothing if any check fails.
"""
import argparse
import contextlib
import functools
import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
SIGNAL_RE = re.compile(r"^## Signal\s*$", re.M)
SIGNATURE_RE = re.compile(r"<!--\s*sim-incident:signature=([^\s]+?)\s*-->")
BOARD_POST_RE = re.compile(r"\bmsg_[0-9a-f]{4,}\b")
SEVERITY_BY_PREFIX = {"invariant": "high", "expectation_unmet": "high", "tool_error": "medium", "experience": "medium"}
REVIEW_MARK = "<!-- router:review-dispatch id={id} -->"
REVIEW_MARK_RE = re.compile(r"<!-- router:review-dispatch id=(\d+) -->")
DIGEST_MARK = "<!-- router:digest-answer id={id} -->"
DIGEST_MARK_RE = re.compile(r"<!-- router:digest-answer id=(\d+) -->")
ANSWER_MARK = "<!-- router:answer id={id} -->"
ANSWER_MARK_RE = re.compile(r"<!-- router:answer id=(\d+) -->")
ASKS_RE = re.compile(r"<!-- ([a-z0-9][a-z0-9-]{0,62}):asks -->")  # an agent's question on an issue (the role prompt)
DELIVERED_MARK = "<!-- router:delivered pr={pr} -->"
RESUME_MARK = "<!-- router:resume role={role} -->"
DISPATCH_MARK = "<!-- router:dispatch role={role} -->"
WAITS_MARK = "<!-- {role}:waits"  # a role's comment on a request it took but can't start for its PR budget
SECTION_END_RE = re.compile(r"^## ", re.M)
RUN_FAILED_MARK = "<!-- router:run-failed run={id} -->"
RUN_FAILED_MARK_RE = re.compile(r"<!-- router:run-failed run=(\d+) -->")
OVERRIDE_MARK = "<!-- router:override pr={pr} -->"
OVERRIDE_REASON_RE = re.compile(r"^\s*Override:\s*(\S.*?)\s*$", re.M | re.I)
REVIEWER_LOGIN = "claude[bot]"  # the review action's verdicts (lunareng/airlock-actions review) come from Claude's App
ANSWER_RE = re.compile(r"\b(\d+|all)\s*[:.)-]?\s*(yes|no|y|n)\b", re.I)
GATE_WORKFLOW = ".github/workflows/autonomy-gate.yml"
RERUN_DAYS = 30   # GitHub re-runs a workflow run only within 30 days of its creation (HTTP 403 after)
REVIEW_WORKFLOW = ".github/workflows/claude-review.yml"
REVIEW_JOB = "claude-review"
FOLLOW_MARK = "<!-- router:follow-through head={sha} why={why} -->"
FOLLOW_WHY = {"ci-failed": "a check failed on this head", "review-fail": "the review's verdict on this head is FAIL",
              "conflict": "the branch conflicts with its base", "green": "it is mergeable and nothing has armed auto-merge"}
FAILED_RUN = ("failure", "timed_out", "startup_failure")
PERSON_LEVELS = {"level:L1", "level:L2"}  # the gate's labels: a person merges these
POLICY_FILE_RE = re.compile(r"repos/([A-Za-z0-9._-]+)\.yaml")
ROLE_PATH_RE = re.compile(r"roles/([a-z][a-z0-9-]*)/")

# ---------- the tenant ----------
# Who this pass is for. configure() sets every one of these from the policy repo; nothing here names a tenant.
TOP = Path(os.environ.get("GITHUB_WORKSPACE") or ".").resolve()  # the policy repo's checkout
POLICY_REPO = os.environ.get("GITHUB_REPOSITORY", "")             # owner/name of the policy repo
ORG = POLICY_REPO.split("/", 1)[0]                                 # the tenant's GitHub organization
ROUTER_ROLE = "router"                                             # the role whose workflow runs the router
REPOS, ROLES, CONFIG = TOP / "repos", TOP / "roles", TOP / "config.yaml"
ROOT_CONFIG = CONFIG
FOOTER = ""
CLOCK_LOGIN: str | None = None     # router.yaml clock_login: the App whose dispatches are scheduled runs
DEPLOYER_LOGIN: str | None = None  # router.yaml deployer_login: the deploy bot whose PRs the override rule skips
REPO_RE = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")


def configure(top: Path | str, policy_repo: str, role: str = "router", cfg: dict | None = None) -> None:
    """Point the router at one tenant: its policy checkout `top`, its policy repo `owner/name`, the router's role
    name, and router.yaml's logins. Fails closed on a policy repo that isn't owner/name."""
    global TOP, POLICY_REPO, ORG, ROUTER_ROLE, REPOS, ROLES, CONFIG, ROOT_CONFIG, FOOTER, CLOCK_LOGIN, DEPLOYER_LOGIN
    if not REPO_RE.fullmatch(policy_repo or ""):
        raise SystemExit(f"the policy repo must be owner/name (GITHUB_REPOSITORY or --policy-repo), not {policy_repo!r}")
    cfg = cfg or {}
    TOP = Path(top).resolve()
    POLICY_REPO, ORG, ROUTER_ROLE = policy_repo, policy_repo.split("/", 1)[0], role
    REPOS, ROLES, CONFIG = TOP / "repos", TOP / "roles", TOP / "config.yaml"
    ROOT_CONFIG = CONFIG
    FOOTER = f"\n\n_Routed by {POLICY_REPO} (lunareng/airlock-actions router)._"
    CLOCK_LOGIN = cfg.get("clock_login") or None
    DEPLOYER_LOGIN = cfg.get("deployer_login") or None
    router_logins.cache_clear()


def owner_login(config: Path | None = None) -> str:
    """The human owner's GitHub login (config.yaml human_owner, '@<login>')."""
    return str((yaml.safe_load((config or CONFIG).read_text()) or {}).get("human_owner", "")).lstrip("@")


def digest_answer_plan(comments: list[dict], owner: str) -> dict | None:
    """The newest comment by `owner` on a digest issue that answers proposals and has no dispatch yet.

    An answer is a number (or "all") followed by yes or no. Comments by anyone else, including agents and
    the router itself, never dispatch. Only the newest unanswered comment is dispatched; the role it starts reads the
    whole thread, so earlier ones it missed are in its view too."""
    done = {int(m) for c in comments for m in DIGEST_MARK_RE.findall(c.get("body") or "")}
    for c in sorted(comments, key=lambda c: c.get("created_at", ""), reverse=True):
        if (c.get("user") or {}).get("login") != owner:
            continue
        if c["id"] in done:
            return None
        if ANSWER_RE.search(c.get("body") or ""):
            return {"id": c["id"], "signal": c.get("html_url", ""), "at": c["created_at"]}
    return None


def answers_label(cfg: dict) -> str | None:
    """The label the answer rule reads (router.yaml answers: true), or None while it is off. It is always needs-owner,
    the label the role prompt (agent/plan.py) tells a role to ask under and Airlock's Questions for you reads."""
    return "needs-owner" if cfg.get("answers") is True else None


def answer_plan(issue: dict, comments: list[dict], owner: str, logins: set[str], who=None, routers=None) -> dict | None:
    """The owner's comment that answers an agent's question on a needs-owner issue, and the role it starts, or None.
    The question is an issue an agent opened (its author is a role's login) whose body carries `<!-- <role>:asks -->`;
    that role is the one started, and only if the issue's author is one of that role's own logins (`who`, role_logins
    by default), so one role's App can't name another. A later ask is a comment of the role's own with the same
    marker. Comments by anyone but the owner never dispatch, and nor does one older than the latest ask: that one has
    been read.

    Anyone who may edit issues can rewrite a body or a comment, so each carries its edits (`edited`, from with_edits:
    None when never edited, else {"at", "by"}); one without them is unknown and nothing is started. An ask counts from
    its last edit, so an answer written before the question it would now be read with never dispatches, and an answer
    someone other than the owner edited never does (lunareng/airlock-actions#72 security review). A dispatch marker
    counts only from the router's own logins (`routers`, router_logins by default), so nobody else's comment can mark
    an answer as already started."""
    who = who or role_logins
    routers = router_logins() if routers is None else routers
    author = (issue.get("user") or {}).get("login", "")
    if author not in logins or "edited" not in issue:
        return None
    m = ASKS_RE.search(issue.get("body") or "")
    if not m:
        return None
    role = m.group(1)
    own = who(role)
    if author not in own:
        return None

    def since(x: dict) -> datetime:
        e = x["edited"]
        return max(ts(x["created_at"]), ts(e["at"])) if e else ts(x["created_at"])

    asked = since(issue)
    for c in comments:
        if (c.get("user") or {}).get("login", "") in own and f"<!-- {role}:asks -->" in (c.get("body") or ""):
            if "edited" not in c:
                return None
            asked = max(asked, since(c))
    done = {int(x) for c in comments if (c.get("user") or {}).get("login") in routers
            for x in ANSWER_MARK_RE.findall(c.get("body") or "")}
    answers = [c for c in comments if (c.get("user") or {}).get("login") == owner and ts(c["created_at"]) > asked]
    if not answers:
        return None
    newest = max(answers, key=lambda c: c["created_at"])
    if newest["id"] in done or "edited" not in newest or (newest["edited"] and newest["edited"]["by"] != owner):
        return None
    return {"id": newest["id"], "role": role, "signal": issue.get("html_url", ""), "at": newest["created_at"]}


EDITS_QUERY = ("query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){issue(number:$n){"
               "lastEditedAt editor{login} comments(first:100){totalCount nodes{databaseId lastEditedAt editor{login}}}}}}")


def with_edits(issue: dict, comments: list[dict], data: dict | None) -> tuple[dict, list[dict]]:
    """The issue and its comments, each with `edited` (None, or {"at", "by"}) from GitHub's GraphQL answer to
    EDITS_QUERY. Left off wherever the answer doesn't say (no answer, over 100 comments, a comment it doesn't list),
    so answer_plan treats that one as unknown."""
    node = ((((data or {}).get("data") or {}).get("repository") or {}).get("issue")) or None
    if not node or (node.get("comments") or {}).get("totalCount", 101) > 100:
        return issue, comments

    def edited(n: dict):
        return {"at": n["lastEditedAt"], "by": (n.get("editor") or {}).get("login", "")} if n.get("lastEditedAt") else None

    by_id = {n["databaseId"]: edited(n) for n in node["comments"].get("nodes") or [] if n.get("databaseId")}
    out = [{**c, "edited": by_id[c["id"]]} if c.get("id") in by_id else c for c in comments]
    return {**issue, "edited": edited(node)}, out


def agent_logins(config: Path | None = None, roles_dir: Path | None = None) -> set[str]:
    """Every login an agent opens PRs under: config.yaml's agent_markers.logins, every role's identity.github_login,
    and Airlock's App login once any role is on Airlock (the same set lunareng/airlock-actions' gate builds). The
    PRs the review rule watches."""
    cfg = yaml.safe_load((config or CONFIG).read_text()) or {}
    out = set((cfg.get("agent_markers") or {}).get("logins") or [])
    on_airlock = False
    for f in sorted((roles_dir or ROLES).glob("*/role.yaml")):
        ident = (yaml.safe_load(f.read_text()) or {}).get("identity") or {}
        if ident.get("github_login"):
            out.add(ident["github_login"])
        on_airlock |= ident.get("key_store") == "airlock"
    app = (cfg.get("airlock") or {}).get("app_login")
    if on_airlock and app:
        out.add(app)
    return out


def review_plan(pr: dict, head_at: str, reviews: list[dict], comments: list[dict], issue_comments: list[dict], logins: set[str]) -> dict | None:
    """Decide whether a person's review on an agent's PR needs the role woken, and which comment it is.
    `comments` are review (inline) comments, `issue_comments` the PR's conversation. A person is anyone
    whose login is not a role's; a bot's own replies and the router's never count. The newest qualifying
    item's id is the marker; a marker already in the conversation for that id means it was dispatched."""
    author = (pr.get("user") or {}).get("login", "")
    if author not in logins:
        return None
    since = ts(head_at)
    dispatched = {int(m) for c in issue_comments for m in REVIEW_MARK_RE.findall(c.get("body") or "")}
    items = []
    for r in reviews:
        who = (r.get("user") or {}).get("login", "")
        if who in logins or who.endswith("[bot]") or not r.get("submitted_at"):
            continue
        if r.get("state") == "CHANGES_REQUESTED" and ts(r["submitted_at"]) > since:
            items.append((ts(r["submitted_at"]), r["id"], "changes requested"))
    for c in comments:
        who = (c.get("user") or {}).get("login", "")
        if who in logins or who.endswith("[bot]"):
            continue
        if ts(c["created_at"]) > since:
            items.append((ts(c["created_at"]), c["id"], "review comment"))
    for c in issue_comments:
        who = (c.get("user") or {}).get("login", "")
        if who in logins or who.endswith("[bot]") or REVIEW_MARK_RE.search(c.get("body") or ""):
            continue
        if ts(c["created_at"]) > since and "@" + author.removesuffix("[bot]") in (c.get("body") or ""):
            items.append((ts(c["created_at"]), c["id"], "mention"))
    if not items:
        return None
    when, newest, kind = max(items)
    if newest in dispatched:
        return None
    return {"id": newest, "kind": kind, "signal": pr.get("html_url", ""), "at": when.isoformat(timespec="seconds")}


def owner_role(repo: str, repos_dir: Path | None = None) -> str | None:
    """The agent role that works `repo` (repos/<name>.yaml owner_role). A tool-request there is its signal,
    so the router starts its workflow with the issue as the signal instead of leaving it for the next
    scheduled run (2026-10-21: a Claude Code session that needs a change in another repo files the request,
    and the system does the rest). No owner: the request waits for a person."""
    f = (repos_dir or REPOS) / (repo.split("/", 1)[1] + ".yaml")
    if not f.exists():
        return None
    return (yaml.safe_load(f.read_text()) or {}).get("owner_role")


def dispatch_inputs(signal: str, rule: str, repo: str, number: int) -> dict:
    """A role dispatch's inputs: the signal it leads with, and why it was started (the rule and its target, e.g.
    "review on acme/api#12"), which Airlock records as the run's own account."""
    return {"signal": signal, "reason": f"{rule} on {repo}#{number}"}


def dispatch_plan(repo: str, issue: dict, repos_dir: Path | None = None) -> dict | None:
    role = owner_role(repo, repos_dir)
    if not role:
        return None
    return {"workflow": f"role-{role}.yml", "inputs": dispatch_inputs(issue.get("html_url", ""), "tool-request", repo, issue["number"]), "role": role}


def role_file(role: str, roles_dir: Path | None = None) -> dict:
    f = (roles_dir or ROLES) / role / "role.yaml"
    return (yaml.safe_load(f.read_text()) or {}) if f.exists() else {}


def role_logins(role: str, roles_dir: Path | None = None, config: Path | None = None) -> set[str]:
    """The logins a role writes under: its own App (identity.github_login), and for a role on Airlock
    (identity.key_store: airlock) the App every Airlock role shares (config.yaml airlock.app_login)."""
    ident = role_file(role, roles_dir).get("identity") or {}
    out = {ident["github_login"]} if ident.get("github_login") else set()
    if ident.get("key_store") == "airlock":
        shared = airlock_login(config)
        if shared:
            out.add(shared)
    return out


def role_repos(role: str, roles_dir: Path | None = None, skip: frozenset[str] | set[str] = frozenset()) -> list[str]:
    """Every repo the role writes to (writes.repos): its PR budget counts across all of them. `skip` is this
    pass's repos the App can't read (a role may write a repo the router's App isn't installed on yet)."""
    return [r for r in (role_file(role, roles_dir).get("writes") or {}).get("repos") or [] if r not in skip]


def budget_for(role: str, cfg_budget) -> int:
    """`pr_budget` is a number, or {default: N, <role>: M} for roles whose brief allows a different count."""
    if isinstance(cfg_budget, dict):
        return int(cfg_budget.get(role, cfg_budget.get("default", 2)))
    return int(cfg_budget or 2)


def waits_on_person(pr: dict) -> bool:
    """An L1 or L2 PR (the gate's label) moves when a person approves it, not when the role works it."""
    return bool(PERSON_LEVELS & labels_of(pr))


def role_open_count(role: str, own_login: str | None, repos: list[str], prs_by_repo: dict[str, list[dict]]) -> int:
    """The open PRs the role itself has to move, across every repo it writes to: its budget is per role, not per repo.
    One that waits on a person holds no slot, or a role's work stops whenever the owner is away (the loop audit,
    2026-11-05: nine api requests queued behind an approved PR); role_waiting_count bounds those."""
    return sum(is_roles_pr(p, role, own_login) and not waits_on_person(p) for r in repos for p in prs_by_repo.get(r, []))


def role_waiting_count(role: str, own_login: str | None, repos: list[str], prs_by_repo: dict[str, list[dict]]) -> int:
    """The role's open PRs that wait on a person: router.yaml's pr_waiting_budget is the most it may leave there."""
    return sum(is_roles_pr(p, role, own_login) and waits_on_person(p) for r in repos for p in prs_by_repo.get(r, []))


def airlock_login(config: Path | None = None) -> str | None:
    """The login every role on Airlock shares (config.yaml airlock.app_login)."""
    return ((yaml.safe_load((config or CONFIG).read_text()) or {}).get("airlock") or {}).get("app_login")


@functools.lru_cache(maxsize=1)
def router_logins() -> frozenset[str]:
    """The router's own logins: its role's own App (roles/<role>/role.yaml identity.github_login), and the App every
    Airlock role shares (config.yaml airlock.app_login): its older comments and issues may be under either."""
    return frozenset({(role_file(ROUTER_ROLE).get("identity") or {}).get("github_login"), airlock_login()} - {None})


def is_roles_pr(pr: dict, role: str, own_login: str | None, shared: str | None = None) -> bool:
    """A role's PR: opened under its own App login, or opened by the App every Airlock role shares on the role's
    `agent/<role>/` branch in the repo itself. A branch name alone is a marker anyone can pick, a fork's PR
    included, so it never counts without the shared author and a same-repo head (autonomy#162 review)."""
    author = (pr.get("user") or {}).get("login")
    if own_login and author == own_login:
        return True
    head = pr.get("head") or {}
    if not (head.get("ref") or "").startswith(f"agent/{role}/"):
        return False
    shared = shared if shared is not None else airlock_login()
    head_repo = (head.get("repo") or {}).get("full_name")
    base_repo = ((pr.get("base") or {}).get("repo") or {}).get("full_name")
    same_repo = not (head_repo and base_repo) or head_repo == base_repo
    return bool(shared and author == shared and same_repo)


def last_start(comments: list[dict], role: str) -> datetime | None:
    """When the router last started `role` on this request: its dispatch comment (marker, or the text it
    wrote before the marker existed) or a resume comment."""
    marks = (DISPATCH_MARK.format(role=role), RESUME_MARK.format(role=role), f"Dispatched to the `{role}` role")
    times = [ts(c["created_at"]) for c in comments
             if (c.get("user") or {}).get("login") in router_logins() and any(m in (c.get("body") or "") for m in marks)]
    return max(times) if times else None


def waits_for_slot(comments: list[dict], role: str, logins: set[str], since: datetime, shared: str | None = None) -> bool:
    """Since `since`, the role said nothing on the request, or its newest comment there carries its waits
    marker. A role comment is one under its own App login, or one carrying a `<!-- <role>:` marker; anyone
    else's comment (the owner's "approved", say) doesn't change what the role is waiting for. The login every
    Airlock role shares says nothing by itself: another Airlock role's comment there isn't this role's
    (autonomy#162 review), so a comment under it counts only with the role's marker."""
    tag = f"<!-- {role}:"
    shared = shared if shared is not None else airlock_login()
    own = logins - {shared}
    mine = [c for c in comments if ts(c["created_at"]) > since
            and ((c.get("user") or {}).get("login") in own or tag in (c.get("body") or ""))]
    if not mine:
        return True
    newest = max(mine, key=lambda c: ts(c["created_at"]))
    return WAITS_MARK.format(role=role) in (newest.get("body") or "")


def holds_request(pr: dict, request_key: tuple[str, int]) -> bool:
    """A closed PR naming the request under `## Signal` holds it from the resume rule when it was closed without
    merging (turned down: a person's call) or merged with `Closes`/`Fixes`/`Resolves` (delivered). One that merged
    as `Part of` (or naming it without a keyword) only frees its slot: the request keeps resuming until it closes
    (autonomy#151: #140 merged `Part of #139` and #139 never resumed)."""
    kind = signal_refs(pr.get("body"), pr.get("repo") or request_key[0]).get(request_key)
    if kind is None:
        return False
    return not pr.get("merged_at") or kind == "close"


def resume_plan(role: str, logins: set[str], own_login: str | None, issue: dict, comments: list[dict],
                open_count: int, budget: int, closed_prs: list[dict], pending: bool, request_key: tuple[str, int]) -> dict | None:
    """Whether to start `role` again on a request it deferred for its PR budget (the resume rule). `open_count`
    is the role's open PRs across its repos; `closed_prs` are recently closed PRs across those repos, each
    with its "repo" (so a PR in airlock that names autonomy#N is seen, and a close in any of them frees a slot).
    Returns the signal and the PRs whose closing freed the slot, or None."""
    if "pull_request" in issue or issue.get("state") != "open" or "tool-request" not in labels_of(issue) or pending:
        return None
    if open_count >= budget:
        return None
    since = last_start(comments, role)
    if since is None or not waits_for_slot(comments, role, logins, since):
        return None
    after = [p for p in closed_prs if p.get("closed_at") and ts(p["closed_at"]) > since]
    if any(holds_request(p, request_key) for p in after):
        return None  # a PR for this request was turned down, or delivered it, since the start: a person's call
    here = request_key[0]
    freed = [f"#{p['number']}" if (p.get("repo") or here) == here else f"{p['repo']}#{p['number']}"
             for p in sorted(after, key=lambda p: ((p.get("repo") or here) != here, p.get("repo") or here, p["number"]))
             if is_roles_pr(p, role, own_login)]
    if not freed:
        return None
    return {"signal": issue.get("html_url", ""), "freed": freed}


# ---------- GitHub ----------

class Refused(Exception):
    """GitHub refused a write. It ends that repo's turn in that rule, never the pass (autonomy#209)."""


class GitHub:
    def __init__(self, dry_run: bool):
        self.dry_run = dry_run
        self.writes: list[str] = []

    def get_or_none(self, path: str):
        """One object, or None when GitHub answers 404 (the thing doesn't exist). Anything else fails as get() does."""
        out = subprocess.run(["gh", "api", path], capture_output=True, text=True)
        if out.returncode != 0 and "HTTP 404" in out.stderr:
            return None
        return self.get(path)

    def get(self, path: str, max_pages: int | None = None, **params):
        items, page = [], 1
        while True:
            q = "&".join(f"{k}={v}" for k, v in {**params, "page": page}.items())
            for attempt in range(3):
                out = subprocess.run(["gh", "api", f"{path}?{q}"], capture_output=True, text=True)
                if out.returncode == 0:
                    break
                time.sleep(2 * (attempt + 1))
            else:
                raise SystemExit(f"gh api {path}: {out.stderr.strip()}")
            data = json.loads(out.stdout)
            if not isinstance(data, list):
                return data
            items += data
            if len(data) < int(params.get("per_page", 30)) or (max_pages and page >= max_pages):
                return items
            page += 1

    def graphql(self, query: str, **variables) -> dict:
        """One GraphQL read (a POST, but it writes nothing, so it runs in dry runs too). Fails as get() does."""
        args = ["gh", "api", "graphql", "-f", f"query={query}"]
        for k, v in variables.items():
            args += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]
        for attempt in range(3):
            out = subprocess.run(args, capture_output=True, text=True)
            if out.returncode == 0:
                return json.loads(out.stdout)
            time.sleep(2 * (attempt + 1))
        raise SystemExit(f"gh api graphql: {out.stderr.strip()}")

    def can_read(self, repo: str) -> bool:
        """Whether the router's App can read the repo. False only on a 404 (the App isn't installed there);
        any other failure still stops the pass, so an outage never reads as "skip everything"."""
        for attempt in range(3):
            out = subprocess.run(["gh", "api", f"repos/{repo}"], capture_output=True, text=True)
            if out.returncode == 0:
                return True
            if "HTTP 404" in out.stderr:
                return False
            time.sleep(2 * (attempt + 1))
        raise SystemExit(f"gh api repos/{repo}: {out.stderr.strip()}")

    def write(self, method: str, path: str, body: dict) -> dict:
        self.writes.append(f"{method} {path} {json.dumps(body)[:120]}")
        if self.dry_run:
            return {}
        out = subprocess.run(["gh", "api", "-X", method, path, "--input", "-"], input=json.dumps(body), capture_output=True, text=True)
        if out.returncode != 0:
            raise Refused(f"gh api {method} {path}: {out.stderr.strip()}")
        return json.loads(out.stdout) if out.stdout.strip() else {}

    def attempt(self, method: str, path: str, body: dict) -> str | None:
        """A write whose refusal is reported, not fatal: None when it was made, else gh's error."""
        self.writes.append(f"{method} {path} {json.dumps(body)[:120]}")
        if self.dry_run:
            return None
        out = subprocess.run(["gh", "api", "-X", method, path, "--input", "-"], input=json.dumps(body), capture_output=True, text=True)
        return None if out.returncode == 0 else (out.stderr.strip().splitlines() or ["no error text"])[-1]


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def product_bugs(cfg: dict) -> dict:
    """router.yaml product_bugs: {repos: [...], sim_repos: {<sim repo name>: <product label>}}."""
    pb = cfg.get("product_bugs") or {}
    return pb if isinstance(pb, dict) else {}


def config_repos(cfg: dict) -> list[str]:
    """Every repo a rule reads issues or PRs in, from the config's own lists."""
    repos = [*(product_bugs(cfg).get("repos") or []), *(cfg.get("tool_requests") or []), *(cfg.get("reviews") or []),
             *(cfg.get("ci_main") or {}).keys(), *(cfg.get("run_failed") or []), *((cfg.get("gate_rerun") or {}).get("repos") or [])]
    return sorted(set(repos))


def without_repos(cfg: dict, skip: set[str]) -> dict:
    """The config with the repos the App can't read taken out of every rule, so one repo added before the App
    was installed there costs only that repo's rules, not the whole pass."""
    out = dict(cfg)
    for key in ("tool_requests", "reviews", "run_failed"):
        if key in out:
            out[key] = [r for r in out[key] if r not in skip]
    if product_bugs(out).get("repos"):
        out["product_bugs"] = {**out["product_bugs"], "repos": [r for r in out["product_bugs"]["repos"] if r not in skip]}
    if out.get("ci_main"):
        out["ci_main"] = {r: v for r, v in out["ci_main"].items() if r not in skip}
    if (out.get("gate_rerun") or {}).get("repos"):
        out["gate_rerun"] = {**out["gate_rerun"], "repos": [r for r in out["gate_rerun"]["repos"] if r not in skip]}
    return out


def unwritable_repos(cfg: dict) -> list[str]:
    """The repos a writing rule names that the router's role doesn't list in writes.repos. Its token may still read
    them (a public repo), so only the first write would find out (autonomy#209). main() skips them as it skips an
    unreadable repo; gate_rerun's own check in config_problems stays fatal, since a re-run needs Actions write."""
    writes = set((role_file(ROUTER_ROLE).get("writes") or {}).get("repos") or [])
    named = {*(product_bugs(cfg).get("repos") or []), *(cfg.get("tool_requests") or []), *(cfg.get("reviews") or []),
             *(cfg.get("ci_main") or {}).keys(), *(cfg.get("run_failed") or [])}
    return sorted(named - writes)


KNOWN_KEYS = {"product_bugs", "tool_requests", "tool_request_label", "reviews", "delivered", "resume", "pr_budget", "pr_waiting_budget",
              "digest_answers", "answers", "override", "deployer_login", "clock_login", "gate_rerun", "run_failed", "ci_main", "follow_through"}


def is_date(d) -> bool:
    """A YYYY-MM-DD date that exists (YAML may already have read it as one)."""
    try:
        return re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d)) is not None and bool(date.fromisoformat(str(d)))
    except ValueError:
        return False


def shape_problems(cfg: dict) -> list[str]:
    """router.yaml's shape: every key known and with a value, every list a list of `owner/name` strings in the
    tenant's organization (written as GITHUB_REPOSITORY writes it, since every rule compares repos exactly), every
    mapping a mapping of strings."""
    out = [f"router.yaml: `{k}` has no value (leave the key out to turn its rule off)" for k in sorted(set(cfg) & KNOWN_KEYS) if cfg[k] is None]

    def mapping(key: str, v) -> bool:
        if v is not None and not isinstance(v, dict):
            out.append(f"router.yaml: `{key}` is a mapping")
            return False
        return v is not None

    def repos(key: str, v) -> None:
        if v is None:
            return
        if not isinstance(v, list):
            out.append(f"router.yaml: `{key}` is a list of repositories")
            return
        for r in v:
            if not (isinstance(r, str) and REPO_RE.fullmatch(r)):
                out.append(f"router.yaml: `{key}` has {r!r}, not an owner/name repository")
            elif r.split("/", 1)[0] != ORG:
                out.append(f"router.yaml: {r} is not a repository of {ORG} (write the organization as {ORG})")

    def strings(key: str, v: dict) -> None:
        out.extend(f"router.yaml: `{key}` maps {k!r} to {x!r}: both are strings" for k, x in v.items()
                   if not (isinstance(k, str) and isinstance(x, str) and x))

    for key in ("tool_requests", "reviews", "run_failed"):
        repos(key, cfg.get(key))
    if "product_bugs" in cfg and cfg["product_bugs"] is not None and not isinstance(cfg["product_bugs"], dict):
        out.append("router.yaml: product_bugs is {repos: [...], sim_repos: {<sim repo>: <product label>}}, not a list")
    elif mapping("product_bugs", cfg.get("product_bugs")):
        out.extend(f"router.yaml: unknown key `product_bugs.{k}`" for k in sorted(set(cfg["product_bugs"]) - {"repos", "sim_repos"}))
        repos("product_bugs.repos", cfg["product_bugs"].get("repos"))
        if mapping("product_bugs.sim_repos", cfg["product_bugs"].get("sim_repos")):
            strings("product_bugs.sim_repos", cfg["product_bugs"]["sim_repos"])
    if mapping("ci_main", cfg.get("ci_main")):
        repos("ci_main", list(cfg["ci_main"]))
        strings("ci_main", cfg["ci_main"])
    if mapping("gate_rerun", cfg.get("gate_rerun")):
        out.extend(f"router.yaml: unknown key `gate_rerun.{k}`" for k in sorted(set(cfg["gate_rerun"]) - {"repos", "window_days", "max_per_pass"}))
        repos("gate_rerun.repos", cfg["gate_rerun"].get("repos"))
        out.extend(f"router.yaml: `gate_rerun.{k}` is a whole number" for k in ("window_days", "max_per_pass")
                   if k in cfg["gate_rerun"] and not (isinstance(cfg["gate_rerun"][k], int) and not isinstance(cfg["gate_rerun"][k], bool)))
    pb = cfg.get("pr_budget")
    if pb is not None and not (isinstance(pb, int) and not isinstance(pb, bool)) and not (
            isinstance(pb, dict) and all(isinstance(n, int) and not isinstance(n, bool) for n in pb.values())):
        out.append("router.yaml: `pr_budget` is a number, or a mapping of role (or `default`) to number")
    pw = cfg.get("pr_waiting_budget")
    if pw is not None and not (isinstance(pw, int) and not isinstance(pw, bool)):
        out.append("router.yaml: `pr_waiting_budget` is a number")
    ft = cfg.get("follow_through")
    if ft is not None and not isinstance(ft, bool) and not (
            isinstance(ft, dict) and set(ft) <= {"rerun_cap", "max_per_pass"}
            and all(isinstance(n, int) and not isinstance(n, bool) for n in ft.values())):
        out.append("router.yaml: `follow_through` is true, false or {rerun_cap: <number>, max_per_pass: <number>}")
    da = cfg.get("digest_answers")
    if da and not (isinstance(da, dict) and isinstance(da.get("role"), str) and da["role"]):
        out.append("router.yaml: digest_answers names the role its answers start: {role: <role>}")
    an = cfg.get("answers")
    if an is not None and not isinstance(an, bool):
        out.append("router.yaml: `answers` is true or false")
    dl = cfg.get("delivered")
    if dl is not None and not isinstance(dl, bool) and not (
            isinstance(dl, dict) and set(dl) <= {"backfill"} and isinstance(dl.get("backfill"), list) and len(dl["backfill"]) == 2
            and all(is_date(d) for d in dl["backfill"])):
        out.append("router.yaml: `delivered` is true, false or {backfill: [<YYYY-MM-DD from>, <YYYY-MM-DD until>]}")
    for key in ("tool_request_label", "deployer_login", "clock_login"):
        if cfg.get(key) is not None and not isinstance(cfg[key], str):
            out.append(f"router.yaml: `{key}` is a string")
    return out


def config_problems(cfg: dict) -> list[str]:
    """What's wrong with router.yaml against the policy repo, each as one line; a pass routes nothing while any is
    listed (these were test_router.py's checks on the policy repo's own files). The policy checks read the config's
    lists, so they run once its shape is sound."""
    out = [f"router.yaml: unknown key `{k}`" for k in sorted(set(cfg) - KNOWN_KEYS)]
    shape = shape_problems(cfg)
    if shape:
        return out + shape
    probed = config_repos(cfg)
    for f in sorted(ROLES.glob("*/role.yaml")):
        writes = set(((yaml.safe_load(f.read_text()) or {}).get("writes") or {}).get("repos") or [])
        missing = sorted(writes - set(probed))
        if missing:
            out.append(f"{f.relative_to(TOP)}: {', '.join(missing)} is in no router.yaml list, so it is never probed and a missing install there ends the pass")
    if cfg.get("follow_through") and ((role_file(ROUTER_ROLE).get("writes") or {}).get("dispatch")) is not True:
        out.append(f"roles/{ROUTER_ROLE}/role.yaml: follow_through re-runs need the Actions write that writes.dispatch: true grants")
    gr = (cfg.get("gate_rerun") or {}).get("repos") or []
    if gr:
        router = role_file(ROUTER_ROLE)
        if (router.get("writes") or {}).get("dispatch") is not True:
            out.append(f"roles/{ROUTER_ROLE}/role.yaml: gate_rerun re-runs need the Actions write that writes.dispatch: true grants")
        extra = sorted(set(gr) - set((router.get("writes") or {}).get("repos") or []))
        if extra:
            out.append(f"router.yaml: gate_rerun repos {', '.join(extra)} are not in roles/{ROUTER_ROLE}/role.yaml writes.repos, so its token can't re-run there")
        out += [f"router.yaml: gate_rerun repo {r} has no repos/{r.split('/', 1)[-1]}.yaml" for r in gr
                if not (REPOS / f"{r.split('/', 1)[-1]}.yaml").is_file()]
    return out


def labels_of(issue: dict) -> set[str]:
    return {l["name"] for l in issue.get("labels", [])}


def has_signal(body: str | None) -> bool:
    return bool(SIGNAL_RE.search(body or ""))


# ---------- pure decisions (tested in test_router.py) ----------

@functools.lru_cache(maxsize=None)
def sim_link_re(org: str, sims: tuple[str, ...]) -> re.Pattern:
    """A link to an issue in one of the tenant's sim repos (router.yaml product_bugs.sim_repos)."""
    names = "|".join(re.escape(s) for s in sims) or r"(?!)"
    return re.compile(rf"https://github\.com/{re.escape(org)}/({names})/issues/(\d+)")


def sim_link(body: str, sim_repos: dict[str, str], org: str | None = None):
    return sim_link_re(org or ORG, tuple(sim_repos)).search(body or "")


def product_bug_plan(issue: dict, incident: dict | None, sim_repos: dict[str, str], org: str | None = None) -> dict | None:
    """What to do with a candidate product-bug issue. None = nothing (already routed, or not a sim bug).
    `sim_repos` is router.yaml's product_bugs.sim_repos: each sim repo's name and the product label its bugs carry."""
    body = issue.get("body") or ""
    labels = labels_of(issue)
    link = sim_link(body, sim_repos, org)
    if has_signal(body) or ("product-bug" not in labels and not link):
        return None
    sim, number = (link.group(1), int(link.group(2))) if link else (None, None)
    signature = SIGNATURE_RE.search((incident or {}).get("body") or "") if incident else None
    sig = signature.group(1) if signature else ""
    prefix = sig.split("%3A")[0].split(":")[0] if sig else ""
    severity = SEVERITY_BY_PREFIX.get(prefix, "medium")
    lines = ["## Signal"]
    if link:
        lines.append(f"Sim incident {sim}#{number} ({link.group(0)})")
    else:
        lines.append("Filed by sim triage from a sim incident (label product-bug); the incident link is in the body above.")
    if sig:
        lines.append(f"Signature: `{sig.replace('%3A', ':')}`")
    add = {"type:bug"}
    if sim and not any(l.startswith("product:") for l in labels):
        add.add(sim_repos[sim])
    if not any(l.startswith("severity:") for l in labels):
        add.add(f"severity:{severity}")
    return {"append": "\n\n" + "\n".join(lines) + FOOTER, "labels": sorted(labels | add | {"routed"})}


def tool_request_plan(issue: dict, product_label: str | None = None) -> dict | None:
    """`product_label` is router.yaml's tool_request_label: the product label a request with none gets."""
    body = issue.get("body") or ""
    labels = labels_of(issue)
    if "tool-request" not in labels or has_signal(body):
        return None
    posts = sorted(set(BOARD_POST_RE.findall(body)))
    author = (issue.get("user") or {}).get("login", "unknown")
    lines = ["## Signal", f"tool-request from `{author}` ({issue.get('html_url', '')})"]
    if posts:
        lines.append("Board posts: " + ", ".join(f"`{p}`" for p in posts))
    add = {"type:feature"} if not any(l.startswith("type:") for l in labels) else set()
    if product_label and not any(l.startswith("product:") for l in labels):
        add.add(product_label)
    return {"append": "\n\n" + "\n".join(lines) + FOOTER, "labels": sorted(labels | add | {"routed"})}


def ci_title(workflow: str) -> str:
    return f"CI: {workflow} failing on main"


def ci_plan(latest_runs: dict[str, dict], open_issues: list[dict], product_label: str) -> dict:
    """latest_runs: workflow name -> its latest completed run on main. Returns {"open": [...], "close": [...]}."""
    by_title = {i["title"]: i for i in open_issues if "ci-failure" in labels_of(i)}
    plan = {"open": [], "close": []}
    for wf, run in latest_runs.items():
        title = ci_title(wf)
        if run["conclusion"] == "failure" and title not in by_title:
            plan["open"].append({
                "title": title,
                "labels": ["ci-failure", "type:bug", product_label, "severity:high"],
                "body": (
                    f"## Outcome\n`{wf}` is green on main.\n\n## Signal\nFailing run: {run['html_url']} (head `{run['head_sha'][:7]}`, {run['updated_at']})\n\n"
                    f"## Evidence\nThe run's logs. The router files this once per workflow and closes it when the latest run of `{wf}` on main succeeds.\n\n"
                    f"## Done means\n- [ ] The latest `{wf}` run on main is green (the router closes this issue then).\n\n"
                    f"## Out of scope\nAnything the failing step doesn't need. Never weaken the check to make it pass.\n\n"
                    f"## Session rules\n- Keep going when a step doesn't need the human owner.\n- Stop before anything the repo's AUTONOMY.yaml puts at L1 or L2.\n"
                    f"- Finish by opening a PR whose body names this issue as its signal.{FOOTER}"
                ),
                "signal_at": run["updated_at"],
            })
        elif run["conclusion"] == "success" and title in by_title:
            plan["close"].append({"number": by_title[title]["number"], "comment": f"Closed by the router: the latest `{wf}` run on main succeeded ({run['html_url']})."})
    return plan


@functools.lru_cache(maxsize=None)
def ref_re(org: str) -> re.Pattern:
    """An issue link in `org`: its URL, `<org>/<repo>#N`, `<repo>#N` or a bare `#N`, with any closing keyword before it."""
    o = re.escape(org)
    return re.compile(r"(?:\b(close[sd]?|fix(?:e[sd])?|resolve[sd]?|part of)\b\s*:?\s*)?"
                      rf"(?:https://github\.com/({o}/[\w.-]+)/issues/(\d+)|(?<![\w/])(?:{o}/)?([A-Za-z][\w.-]*)?#(\d+))", re.I)


def signal_refs(body: str | None, repo: str) -> dict[tuple[str, int], str]:
    """Issues linked under `## Signal`: (repo, number) -> "close" (Closes/Fixes/Resolves), "part" (Part of) or
    "named". A bare #N is in `repo`; `<name>#N` is in `repo`'s organization, the only one a link can name. The
    strongest keyword wins when one issue is linked twice."""
    org = repo.split("/", 1)[0]
    body = body or ""
    m = SIGNAL_RE.search(body)
    if not m:
        return {}
    rest = body[m.end():]
    end = SECTION_END_RE.search(rest)
    rank = {"named": 0, "part": 1, "close": 2}
    refs: dict[tuple[str, int], str] = {}
    for kw, url_repo, url_n, short_repo, short_n in ref_re(org).findall(rest[:end.start()] if end else rest):
        key = (url_repo or (f"{org}/{short_repo}" if short_repo else repo), int(url_n or short_n))
        kind = "named" if not kw else "part" if kw.lower() == "part of" else "close"
        if rank[kind] > rank[refs.get(key, "named")] or key not in refs:
            refs[key] = kind
    return refs


def delivered_plan(pr: dict, pr_repo: str, request: dict, comments: list[dict], pending: bool, role: str | None) -> dict | None:
    """A merged PR and one issue its `## Signal` links. Returns a comment (and for no keyword, the `delivered?`
    label) or None. Closes means GitHub closes it: nothing to do. It never closes and never reopens; a request
    that an open PR also names is left alone; one comment per merged PR (marker)."""
    if "pull_request" in request or request.get("state") != "open" or "tool-request" not in labels_of(request) or pending:
        return None
    key = (request["repository_url"].split("/repos/", 1)[1], request["number"]) if request.get("repository_url") else None
    kind = signal_refs(pr.get("body"), pr_repo).get(key)
    if kind in (None, "close"):
        return None
    mark = DELIVERED_MARK.format(pr=f"{pr_repo}#{pr['number']}")
    if any(mark in (c.get("body") or "") for c in comments):
        return None
    if kind == "part":
        return {"comment": f"Part delivered by {pr['html_url']} (merged {pr['merged_at'][:10]}). This request stays open for the rest.\n{mark}{FOOTER}"}
    who = f"the `{role}` role" if role else "whoever works it"
    org = pr_repo.split("/", 1)[0]
    return {"comment": (f"{pr['html_url']} (merged {pr['merged_at'][:10]}) names this request under `## Signal` without `Closes` or `Part of`. "
                        f"If it delivered the request, {who} closes it here with a link; if not, say here what is left. "
                        f"From now on a PR writes `Closes {org}/<repo>#N` or `Part of {org}/<repo>#N` for a request it answers.\n{mark}{FOOTER}"),
            "label": "delivered?"}


def delivered_since(now: datetime, backfill: list[str] | tuple[str, str] | None = None) -> datetime:
    """PRs merged after this are checked: the last 48 hours, or, with router.yaml's delivered.backfill [from, until]
    (dates), back to `from` while it is before `until` (a rule's first week, say)."""
    if backfill:
        start, until = (ts(str(d) + "T00:00:00Z") for d in backfill)
        if now < until:
            return start
    return now - timedelta(hours=48)


def latest_by_workflow(runs: list[dict]) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for r in runs:
        if r.get("status") != "completed" or r.get("conclusion") not in ("success", "failure"):
            continue
        name = r["name"]
        if name not in latest or ts(r["updated_at"]) > ts(latest[name]["updated_at"]):
            latest[name] = r
    return latest


def run_failed_title(role: str) -> str:
    return f"Role run: {role} failing"


def started_by(run: dict) -> str:
    """What started a role run: the clock, the router (with the signal when the run's title carries it), or a person."""
    who = (run.get("triggering_actor") or run.get("actor") or {}).get("login", "")
    title = run.get("display_title") or ""
    signal = f" with signal {title}" if title.startswith("https://") else ""
    if CLOCK_LOGIN and who == CLOCK_LOGIN:
        return "the clock (scheduled run)" + signal
    if who in router_logins():
        return "the router (a tool-request or review signal)" + signal
    return f"a person (`{who or 'unknown'}`, workflow_dispatch)" + signal


def failed_step(jobs: list[dict]) -> str:
    """The first failing job and step from the jobs API, as markdown."""
    for j in jobs:
        if j.get("conclusion") not in ("failure", "timed_out"):
            continue
        step = next((s["name"] for s in j.get("steps") or [] if s.get("conclusion") in ("failure", "timed_out")), None)
        where = f"job `{j['name']}`, step `{step}`" if step else f"job `{j['name']}` ({j['conclusion']}, no failing step: likely the job timeout)"
        return f"{where} ({j.get('html_url', '')})"
    return "no failing job reported by the jobs API"


def run_failed_plan(role: str, runs: list[dict], issue: dict | None, comments: list[dict], jobs: list[dict], artifacts: list[dict], owner: str) -> dict | None:
    """What to do about one role's runs. runs: its completed runs (any order); issue: its open run-failure issue
    (or None); comments: that issue's comments. Returns {"open": {...}} / {"comment": {...}} / {"close": {...}} or None.
    cancelled and skipped runs are ignored (the per-role concurrency group cancels queued runs by design);
    failure and timed_out count. Three failing in a row mention the owner once per issue."""
    counted = sorted((r for r in runs if r.get("status") == "completed" and r.get("conclusion") in ("success", "failure", "timed_out")),
                     key=lambda r: ts(r["updated_at"]), reverse=True)
    if not counted:
        return None
    latest = counted[0]
    if latest["conclusion"] == "success":
        if not issue or (issue.get("user") or {}).get("login") not in router_logins():
            return None  # closes only the issues it opened itself
        return {"close": {"number": issue["number"], "comment": f"Closed by the router: `{role}`'s latest run succeeded ({latest['html_url']}).{FOOTER}"}}
    streak = next((k for k, r in enumerate(counted) if r["conclusion"] == "success"), len(counted))
    mark = RUN_FAILED_MARK.format(id=latest["id"])
    texts = [(issue or {}).get("body") or ""] + [c.get("body") or "" for c in comments]
    if issue and any(mark in t for t in texts):
        return None
    mentioned = any(f"@{owner}" in t for t in texts if RUN_FAILED_MARK_RE.search(t))
    ping = f"@{owner}: {streak} failed runs in a row; `{role}` is effectively off.\n\n" if streak >= 3 and owner and not mentioned else ""
    arts = ", ".join(f"`{a['name']}`" for a in artifacts if not a.get("expired")) or "none"
    facts = (f"Failing run: {latest['html_url']} ({latest['conclusion']}, {latest['updated_at']})\n"
             f"Failed at: {failed_step(jobs)}\n"
             f"Started by: {started_by(latest)}\n"
             f"Artifacts: {arts}\n"
             f"Failed runs in a row: {streak}")
    if issue:
        return {"comment": {"number": issue["number"], "body": f"{ping}Failed again.\n\n{facts}\n{mark}{FOOTER}"}}
    wf = f"role-{role}.yml"
    return {"open": {
        "title": run_failed_title(role),
        "labels": ["run-failure", "type:bug", "severity:high"],
        "body": (
            f"## Outcome\n`{role}`'s runs succeed again.\n\n## Signal\n{ping}{facts}\n\n"
            f"## Evidence\nThe run's logs and its artifacts (`run.json`, `result.txt` when the brief step ran). The router files this once per role, "
            f"comments on each further failure, and closes it when `{wf}`'s next run succeeds.\n\n"
            f"## Done means\n- [ ] The next `{wf}` run succeeds (the router closes this issue then).\n\n"
            f"## Out of scope\nRe-running the role or loosening its policy to make the run pass.\n\n"
            f"## Session rules\n- Keep going when a step doesn't need the human owner.\n- Stop before anything this repo's AUTONOMY.yaml puts at L1 or L2.\n"
            f"- Finish by opening a PR whose body names this issue as its signal.\n{mark}{FOOTER}"
        ),
        "signal_at": latest["updated_at"],
    }}


def review_required_repos(root_config: Path | None = None, repos_dir: Path | None = None, org: str | None = None) -> list[str]:
    """Every repo whose required checks (config.yaml required_checks, the default unless the repo has its own
    entry) include `claude-review`: the repos where a merge can go over a FAIL verdict."""
    checks = (yaml.safe_load((root_config or ROOT_CONFIG).read_text()) or {}).get("required_checks") or {}
    return [f"{org or ORG}/{p.stem}" for p in sorted((repos_dir or REPOS).glob("*.yaml")) if "claude-review" in checks.get(p.stem, checks.get("default") or [])]


def review_verdict(comments: list[dict], sha: str) -> str | None:
    """PASS, FAIL or None for head `sha`, read as the review action's verdict step reads it: only
    claude[bot]'s comments, each one's last non-empty line matched whole, the newest such line for this head."""
    verdict = None
    for c in sorted(comments, key=lambda c: c.get("created_at", "")):
        if (c.get("user") or {}).get("login") != REVIEWER_LOGIN:
            continue
        lines = [l.strip() for l in (c.get("body") or "").splitlines() if l.strip()]
        for v in ("PASS", "FAIL"):
            if lines and lines[-1] == f"Verdict: {v} ({sha})":
                verdict = v
    return verdict


def override_repos() -> tuple[set[str], list[str]]:
    """The repos the override rule asks in: those that require claude-review (review_required_repos) and that the
    router's role writes to. The rest it can't comment in, so they're returned to be named once, not written to."""
    required = set(review_required_repos())
    writes = set(role_repos(ROUTER_ROLE))
    return required & writes, sorted(required - writes)


def override_plan(pr: dict, comments: list[dict]) -> dict | None:
    """A merged PR and its conversation. FAIL on the merged head gets one comment asking whoever merged it for
    a reason (marker per PR). The deployer's PRs, and PRs with PASS or no verdict on that head, get nothing.
    It never blocks, reverts or relabels, and never judges the reason."""
    if not pr.get("merged_at") or (DEPLOYER_LOGIN and (pr.get("user") or {}).get("login") == DEPLOYER_LOGIN):
        return None
    sha = pr["head"]["sha"]
    if review_verdict(comments, sha) != "FAIL":
        return None
    mark = OVERRIDE_MARK.format(pr=pr["number"])
    if any(mark in (c.get("body") or "") for c in comments):
        return None
    merger = (pr.get("merged_by") or {}).get("login")
    who = f"@{merger}: " if merger else ""
    return {"comment": f"{who}Merged over a FAIL verdict on {sha}. Reply `Override: <one line>` so the digest records why.\n{mark}{FOOTER}"}


def override_line(short: str, pr: dict, comments: list[dict], now: datetime) -> str | None:
    """The digest's Overrides line for a merged PR: None unless the router asked for a reason on it. The reason
    is the newest `Override: <line>` after the router's comment from the person it mentioned (anyone who is
    not a bot when it mentioned nobody); "no reason given" once 7 days have passed since the merge."""
    mark = OVERRIDE_MARK.format(pr=pr["number"])
    asked = next((c for c in comments if (c.get("user") or {}).get("login") in router_logins() and mark in (c.get("body") or "")), None)
    if not asked:
        return None
    m = re.match(r"@(\S+?):", asked.get("body") or "")
    reason = None
    for c in sorted(comments, key=lambda c: c.get("created_at", "")):
        who = (c.get("user") or {}).get("login", "")
        if c.get("created_at", "") <= asked.get("created_at", "") or (who != m.group(1) if m else who.endswith("[bot]")):
            continue
        found = OVERRIDE_REASON_RE.search(c.get("body") or "")
        if found:
            reason = found.group(1)
    merged = ts(pr["merged_at"])
    why = reason or ("no reason given" if now - merged >= timedelta(days=7) else "reason asked, none yet")
    return f"{short}#{pr['number']} {pr.get('title', '')} · merged {merged.date().isoformat()} · {why} ({pr.get('html_url', '')})"


# ---------- the run ----------

def gate_rerun_scope(path: str, repos: list[str], reach: dict[str, set[str]]) -> set[str]:
    """The repos (of `repos`) whose gate verdicts a change to `path` on the policy repo's main can move. `reach` is
    each role's writes.repos and owned repos; a role with no file there (one just removed) reaches every repo."""
    if path == "config.yaml":
        return set(repos)
    m = POLICY_FILE_RE.fullmatch(path)
    if m:
        return {r for r in repos if r == f"{ORG}/{m.group(1)}"}
    m = ROLE_PATH_RE.match(path)
    if m:
        return set(repos) & reach.get(m.group(1), set(repos))
    return set()


def parse_policy_log(text: str) -> list[tuple[datetime, list[str]]]:
    """`git log --format=%x00%cI --name-only` as [(committed at, files)], newest first."""
    out = []
    for chunk in text.split("\0")[1:]:
        lines = [l.strip() for l in chunk.splitlines() if l.strip()]
        if lines:
            out.append((ts(lines[0]), lines[1:]))
    return out


def gate_policy_changes(log: list[tuple[datetime, list[str]]], repos: list[str], reach: dict[str, set[str]]) -> dict[str, datetime]:
    """{repo: when the newest commit that can move its gate verdicts landed on main}."""
    out: dict[str, datetime] = {}
    for at, files in log:
        for path in files:
            for r in gate_rerun_scope(path, repos, reach):
                if r not in out or at > out[r]:
                    out[r] = at
    return out


def gate_rerun_plan(pr: dict, runs: list[dict], changed_at: datetime, now: datetime | None = None) -> dict | None:
    """Whether one open PR's gate needs a re-run since the policy commit at `changed_at`: {"rerun": run id},
    {"skip": why}, or None. A gate run on the head that started after the commit already read today's main (or is
    reading it); a run still going can't be re-run yet, so the next pass looks again. GitHub refuses to re-run a run
    created more than RERUN_DAYS before `now`, so that one is a skip, not a refused write that fails every pass."""
    head = (pr.get("head") or {}).get("sha")
    gate = [r for r in runs if str(r.get("path", "")).split("@")[0] == GATE_WORKFLOW and r.get("head_sha") == head]
    if any(ts(r.get("run_started_at") or r["created_at"]) >= changed_at for r in gate):
        return None
    on_pr = sorted((r for r in gate if r.get("event") == "pull_request"), key=lambda r: r["id"])
    if not on_pr:
        return {"skip": f"no autonomy-gate (pull_request) run on {str(head)[:7]}"}
    if on_pr[-1].get("status") != "completed":
        return None
    if now and now - ts(on_pr[-1]["created_at"]) > timedelta(days=RERUN_DAYS):
        return {"skip": f"run {on_pr[-1]['id']} is past GitHub's {RERUN_DAYS}-day re-run limit; a push to the PR re-scores it"}
    return {"rerun": on_pr[-1]["id"]}


def latest_pr_runs(runs: list[dict], head: str | None) -> dict[str, dict]:
    """{workflow path: its newest pull_request run on `head`}. The runs API answers with each run's latest attempt."""
    out: dict[str, dict] = {}
    for r in runs:
        path = str(r.get("path", "")).split("@")[0]
        if r.get("head_sha") == head and r.get("event") == "pull_request" and (path not in out or r["id"] > out[path]["id"]):
            out[path] = r
    return out


def lost_runner(jobs: list[dict]) -> bool:
    """A failed run none of whose failed jobs has a failed step: the job never ran its steps, so the runner went away,
    not the code. No jobs to read proves nothing, so that isn't one."""
    failed = [j for j in jobs if j.get("conclusion") in FAILED_RUN]
    return bool(failed) and not any(s.get("conclusion") in ("failure", "timed_out") for j in failed for s in j.get("steps") or [])


def follow_plan(pr: dict, latest: dict[str, dict], jobs: dict[int, list[dict]], comments: list[dict], workflow_pr: bool, cap: int, approved: bool = False) -> dict:
    """What moves one open agent PR now: {"rerun": [run ids], "wake": a FOLLOW_WHY key or None, "stuck": [why]}.
    `latest` is latest_pr_runs on its head, `jobs` each failed run's jobs, `workflow_pr` whether it changes a workflow,
    `approved` whether a writer approved this head: they took it from here, so a red review row only needs re-reading
    (the review action's `already` step reads an agent's approved head, it doesn't review it again), and the role isn't
    woken for it.
    A run still going decides nothing but a conflict. A conflict outranks everything: no check on this head can merge it."""
    head = (pr.get("head") or {}).get("sha") or ""
    plan: dict = {"rerun": [], "wake": None, "stuck": []}
    if pr.get("mergeable_state") == "dirty":
        plan["wake"] = "conflict"
        return plan
    if any(r.get("status") != "completed" for r in latest.values()):
        return plan
    verdict = review_verdict(comments, head)
    failed_any = False

    def rerun(run: dict, why: str) -> None:
        if int(run.get("run_attempt") or 1) <= cap:
            plan["rerun"].append(run["id"])
        else:
            plan["stuck"].append(f"run {run['id']} {why}, after {cap} re-run(s)")

    for path, run in sorted(latest.items()):
        if run.get("conclusion") not in FAILED_RUN:
            continue
        run_jobs = jobs.get(run["id"]) or []
        if path == REVIEW_WORKFLOW:  # claude-security-review shares this run and is advisory: only the required job counts
            run_jobs = [j for j in run_jobs if j.get("name") == REVIEW_JOB]
            if run_jobs and not any(j.get("conclusion") in FAILED_RUN for j in run_jobs):
                continue
        failed_any = True
        if lost_runner(run_jobs):
            rerun(run, "lost its runner")
        elif path == GATE_WORKFLOW:
            continue  # the gate's verdict is a level waiting on a person; gate_rerun re-scores it after a policy change
        elif path == REVIEW_WORKFLOW:
            if approved:
                rerun(run, "stayed red after a person's approval")
            elif workflow_pr:
                continue  # by design: Claude's reviewer never runs on a workflow change, so a person's approval moves it
            elif verdict == "FAIL":
                plan["wake"] = plan["wake"] or "review-fail"
            else:
                rerun(run, f"failed with {'a PASS' if verdict else 'no verdict'} on this head")
        else:
            plan["wake"] = "ci-failed"
    if not failed_any and latest and pr.get("mergeable_state") == "clean" and not pr.get("auto_merge") and not waits_on_person(pr):
        plan["wake"] = "green"
    return plan


def person_approved(reviews: list[dict], sha: str) -> bool:
    """A writer's approval of this very commit, as the review action's verdict step and Airlock's gate read it: each
    writer's latest review that says anything (OWNER, MEMBER or COLLABORATOR; never a bot or a deleted account), with no
    change still requested. Anyone can review a public repository, so a stranger's approval is none. It only ever
    earns a re-run here: the verdict step decides the check."""
    latest: dict[str, dict] = {}
    for r in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        who = (r.get("user") or {}).get("login") or "[bot]"
        if not who.endswith("[bot]") and r.get("author_association") in ("OWNER", "MEMBER", "COLLABORATOR") and r.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[who] = r
    if any(r["state"] == "CHANGES_REQUESTED" for r in latest.values()):
        return False
    return any(r["state"] == "APPROVED" and r.get("commit_id") == sha for r in latest.values())


def pr_role(pr: dict, repo: str) -> str | None:
    """The role to wake for a PR. A branch name is a claim anyone with push can make, so `agent/<role>/` counts only for an
    agent role that writes this repo and whose PR this really is (is_roles_pr: its login, a same-repo head); a `kind:
    workflow` role is never started this way. Anything else wakes the repo's owner."""
    m = re.match(r"agent/([a-z][a-z0-9-]*)/", (pr.get("head") or {}).get("ref") or "")
    doc = role_file(m.group(1)) if m else {}
    if doc and doc.get("kind") != "workflow" and repo in role_repos(m.group(1)) and is_roles_pr(pr, m.group(1), (doc.get("identity") or {}).get("github_login")):
        return m.group(1)
    return owner_role(repo)


def follow_marked(comments: list[dict], sha: str, why: str) -> bool:
    """The router has already started the role for this head and reason."""
    mark = FOLLOW_MARK.format(sha=sha, why=why)
    return any(mark in (c.get("body") or "") and (c.get("user") or {}).get("login") in router_logins() for c in comments)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--policy-dir", default=os.environ.get("GITHUB_WORKSPACE") or ".", help="the policy repo's checkout")
    ap.add_argument("--policy-repo", default=os.environ.get("GITHUB_REPOSITORY", ""), help="owner/name of the policy repo")
    ap.add_argument("--config", default="", help="router.yaml (default: router.yaml at the top of the policy repo)")
    ap.add_argument("--role", default="router", help="the router's role name (roles/<role>/role.yaml)")
    a = ap.parse_args()
    cfg_path = Path(a.config) if a.config else Path(a.policy_dir) / "router.yaml"
    if not cfg_path.is_file():
        raise SystemExit(f"no router config at {cfg_path}: the policy repo keeps it as router.yaml")
    cfg = yaml.safe_load(cfg_path.read_text()) or {}
    if not isinstance(cfg, dict):
        raise SystemExit(f"{cfg_path}: not a mapping")
    configure(a.policy_dir, a.policy_repo, a.role, cfg)
    problems = config_problems(cfg)
    if problems:
        for p in problems:
            print(f"::error title=signal router::{p}", file=sys.stderr)
        raise SystemExit(f"{len(problems)} problem(s) in the router's config; routed nothing")
    gh = GitHub(a.dry_run)
    now = datetime.now(timezone.utc)
    report = {"as_of": now.isoformat(timespec="seconds"), "routed": [], "dispatched": [], "closed": [], "latency_hours": []}
    probed = config_repos(cfg)  # every role's writes.repos is in it (test_router.py checks)
    unreadable = [r for r in probed if not gh.can_read(r)]
    skip = frozenset(unreadable)
    if unreadable and len(unreadable) == len(probed):
        raise SystemExit("the router's App can read none of its repos: check its token, not the config")
    if unreadable:
        print(f"::warning::the router's App can't read {', '.join(unreadable)}: install the router's App there. "
              f"Skipped this pass; every other repo was routed.", file=sys.stderr)
        cfg = without_repos(cfg, skip)
        report["skipped"] = unreadable
    blocked = [r for r in unwritable_repos(cfg) if r not in skip]
    if blocked:
        print(f"::warning::the router's token can't write {', '.join(blocked)}: add them to roles/{ROUTER_ROLE}/role.yaml writes.repos. "
              f"Skipped this pass; every other repo was routed.", file=sys.stderr)
        cfg = without_repos(cfg, set(blocked))
        report["skipped"] = [*report.get("skipped", []), *blocked]
    started: set[str] = set()  # roles started this pass, so the resume rule never starts one twice
    refused: list[str] = []

    @contextlib.contextmanager
    def guarded(where: str):
        """A write GitHub refuses, or a read it still won't answer after its retries, ends this repo's turn in this rule,
        and the pass goes on (autonomy#209). It is listed and the pass exits 1, so an outage never reads as a quiet pass."""
        try:
            yield
        except (Refused, SystemExit) as e:
            refused.append(f"{where}: {e}")
            print(f"::warning::{where}: {e}", file=sys.stderr)

    def start_with_mark(repo: str, n: int, role: str, inputs: dict, body: str) -> None:
        """The marker comment, then the dispatch. A refused comment starts nothing, so the next pass can't start the role
        again; a refused dispatch takes its comment back, so the next pass tries again and the wake isn't lost."""
        made = gh.write("POST", f"repos/{repo}/issues/{n}/comments", {"body": body})
        try:
            gh.write("POST", f"repos/{POLICY_REPO}/actions/workflows/role-{role}.yml/dispatches", {"ref": "main", "inputs": inputs})
        except Refused:
            if made.get("id"):
                gh.attempt("DELETE", f"repos/{repo}/issues/comments/{made['id']}", {})
            raise

    def role_busy(role: str) -> bool:
        """A run of the role is queued or running: starting another would cancel it (per-role concurrency)."""
        runs = f"repos/{POLICY_REPO}/actions/workflows/role-{role}.yml/runs"
        return any(gh.get(runs, max_pages=1, status=s, per_page=1).get("total_count", 0) for s in ("queued", "in_progress"))

    def ensure_labels(repo: str, wanted: set[str]):
        have = {l["name"] for l in gh.get(f"repos/{repo}/labels", per_page=100)}
        for name in sorted(wanted - have):
            gh.write("POST", f"repos/{repo}/labels", {"name": name, "color": "ededed"})

    sims = dict(product_bugs(cfg).get("sim_repos") or {})
    for repo in (product_bugs(cfg).get("repos") or []):
        with guarded(f"product_bug {repo}"):
            ensure_labels(repo, {"routed", "type:bug", "severity:high", "severity:medium", *sims.values()})
            for issue in gh.get(f"repos/{repo}/issues", state="open", per_page=100):
                if "pull_request" in issue or "routed" in labels_of(issue):
                    continue
                link = sim_link(issue.get("body") or "", sims)
                incident = gh.get(f"repos/{ORG}/{link.group(1)}/issues/{link.group(2)}") if link else None
                plan = product_bug_plan(issue, incident, sims)
                if plan:
                    gh.write("PATCH", f"repos/{repo}/issues/{issue['number']}", {"body": (issue.get("body") or "") + plan["append"], "labels": plan["labels"]})
                    report["routed"].append(f"{repo}#{issue['number']} product_bug")
                    report["latency_hours"].append(round((now - ts(issue["created_at"])).total_seconds() / 3600, 1))

    tool_label = cfg.get("tool_request_label") or None
    for repo in (cfg.get("tool_requests") or []):
        with guarded(f"tool_request {repo}"):
            ensure_labels(repo, {"routed", "type:feature"} | ({tool_label} if tool_label else set()))
            for issue in gh.get(f"repos/{repo}/issues", state="open", labels="tool-request", per_page=100):
                if "pull_request" in issue or "routed" in labels_of(issue):
                    continue
                plan = tool_request_plan(issue, tool_label)
                if plan:
                    gh.write("PATCH", f"repos/{repo}/issues/{issue['number']}", {"body": (issue.get("body") or "") + plan["append"], "labels": plan["labels"]})
                    report["routed"].append(f"{repo}#{issue['number']} tool_request")
                    report["latency_hours"].append(round((now - ts(issue["created_at"])).total_seconds() / 3600, 1))
                    d = dispatch_plan(repo, issue)
                    if d:
                        gh.write("POST", f"repos/{POLICY_REPO}/actions/workflows/{d['workflow']}/dispatches", {"ref": "main", "inputs": d["inputs"]})
                        gh.write("POST", f"repos/{repo}/issues/{issue['number']}/comments", {"body": f"Dispatched to the `{d['role']}` role ({POLICY_REPO} `{d['workflow']}`, signal = this issue). It opens a PR or answers here. {DISPATCH_MARK.format(role=d['role'])}" + FOOTER})
                        report["dispatched"].append(f"{repo}#{issue['number']} -> {d['role']}")
                        started.add(d["role"])

    logins = agent_logins()
    for repo in (cfg.get("reviews") or []):
        with guarded(f"review {repo}"):
            role = owner_role(repo)
            if not role:
                continue
            for pr in gh.get(f"repos/{repo}/pulls", state="open", per_page=50):
                if (pr.get("user") or {}).get("login", "") not in logins:
                    continue
                n = pr["number"]
                head_at = gh.get(f"repos/{repo}/commits/{pr['head']['sha']}")["commit"]["committer"]["date"]
                plan = review_plan(pr, head_at, gh.get(f"repos/{repo}/pulls/{n}/reviews", per_page=100),
                                   gh.get(f"repos/{repo}/pulls/{n}/comments", per_page=100),
                                   gh.get(f"repos/{repo}/issues/{n}/comments", per_page=100), logins)
                if not plan:
                    continue
                start_with_mark(repo, n, role, dispatch_inputs(plan["signal"], "review", repo, n),
                                f"Review ({plan['kind']}) seen; the `{role}` role is starting on it (signal = this PR). It answers each thread, pushes, and re-requests review. {REVIEW_MARK.format(id=plan['id'])}" + FOOTER)
                report["dispatched"].append(f"{repo}#{n} review -> {role}")
                started.add(role)
                report["latency_hours"].append(round((now - ts(plan["at"])).total_seconds() / 3600, 1))

    if cfg.get("resume"):
        open_by_repo: dict[str, list[dict]] = {}
        def open_prs(r: str) -> list[dict]:
            if r not in open_by_repo:
                open_by_repo[r] = gh.get(f"repos/{r}/pulls", state="open", per_page=100)
            return open_by_repo[r]
        closed_by_repo: dict[str, list[dict]] = {}
        def closed_prs(r: str) -> list[dict]:
            if r not in closed_by_repo:  # one page, newest updated first: never the whole history
                closed_by_repo[r] = [{**p, "repo": r} for p in gh.get(f"repos/{r}/pulls", max_pages=1, state="closed", sort="updated", direction="desc", per_page=50)]
            return closed_by_repo[r]
        for repo in (cfg.get("tool_requests") or []):
            with guarded(f"resume {repo}"):
                role = owner_role(repo)
                if not role or role in started:
                    continue
                requests = sorted((i for i in gh.get(f"repos/{repo}/issues", state="open", labels="tool-request", per_page=100)
                                   if "pull_request" not in i and "routed" in labels_of(i)), key=lambda i: i["number"])
                if not requests:
                    continue
                repos = role_repos(role, skip=skip) or [repo]
                if repo not in repos:
                    repos = [*repos, repo]
                named = {key for r in repos for p in open_prs(r) for key in signal_refs(p.get("body"), r)}
                requests = [i for i in requests if (repo, i["number"]) not in named]
                if not requests:
                    continue
                own = (role_file(role).get("identity") or {}).get("github_login")
                budget = budget_for(role, cfg.get("pr_budget", 2))
                open_count = role_open_count(role, own, repos, {r: open_prs(r) for r in repos})
                if open_count >= budget or role_waiting_count(role, own, repos, {r: open_prs(r) for r in repos}) >= int(cfg.get("pr_waiting_budget", 3)):
                    continue
                closed = [p for r in repos for p in closed_prs(r)]
                if not any(is_roles_pr(p, role, own) for p in closed):
                    continue
                if role_busy(role):
                    continue  # a run already going reads its requests itself; the next pass looks again
                who = role_logins(role)
                for issue in requests:
                    n = issue["number"]
                    plan = resume_plan(role, who, own, issue, gh.get(f"repos/{repo}/issues/{n}/comments", per_page=100),
                                       open_count, budget, closed, False, (repo, n))
                    if not plan:
                        continue
                    freed = ", ".join(plan["freed"])
                    gh.write("POST", f"repos/{POLICY_REPO}/actions/workflows/role-{role}.yml/dispatches", {"ref": "main", "inputs": dispatch_inputs(plan["signal"], "pr slot freed", repo, n)})
                    gh.write("POST", f"repos/{repo}/issues/{n}/comments", {"body": f"A PR slot is free ({freed} closed), so the `{role}` role is starting on this again (signal = this issue). {RESUME_MARK.format(role=role)}" + FOOTER})
                    report["dispatched"].append(f"{repo}#{n} resume -> {role}")
                    started.add(role)
                    break

    owner = owner_login()
    da = cfg.get("digest_answers") or {}
    if da and owner:
        clerk, short = da["role"], POLICY_REPO.split("/", 1)[1]
        for issue in gh.get(f"repos/{POLICY_REPO}/issues", state="open", labels=da.get("label", "digest"), per_page=10):
            with guarded(f"digest_answer {POLICY_REPO}"):
                n = issue["number"]
                plan = digest_answer_plan(gh.get(f"repos/{POLICY_REPO}/issues/{n}/comments", per_page=100), owner)
                if not plan:
                    continue
                gh.write("POST", f"repos/{POLICY_REPO}/actions/workflows/role-{clerk}.yml/dispatches", {"ref": "main", "inputs": dispatch_inputs(plan["signal"], "digest answer", POLICY_REPO, n)})
                gh.write("POST", f"repos/{POLICY_REPO}/issues/{n}/comments", {"body": f"Answers seen; the `{clerk}` role is recording them (signal = that comment). It replies here with the decisions-log PRs. {DIGEST_MARK.format(id=plan['id'])}" + FOOTER})
                report["dispatched"].append(f"{short}#{n} digest answers -> {clerk}")
                report["latency_hours"].append(round((now - ts(plan["at"])).total_seconds() / 3600, 1))

    label = answers_label(cfg)
    if label and owner:
        for repo in (cfg.get("reviews") or []):
            with guarded(f"answer {repo}"):
                ensure_labels(repo, {label})  # so a role's `gh issue create --label` finds it
                for issue in gh.get(f"repos/{repo}/issues", state="open", labels=label, per_page=100):
                    if "pull_request" in issue:
                        continue
                    n = issue["number"]
                    comments = gh.get(f"repos/{repo}/issues/{n}/comments", per_page=100)
                    if not answer_plan({**issue, "edited": None}, [{**c, "edited": None} for c in comments], owner, logins):
                        continue  # nothing to start even before edits are read: spare the GraphQL call
                    o, r = repo.split("/", 1)
                    plan = answer_plan(*with_edits(issue, comments, gh.graphql(EDITS_QUERY, o=o, r=r, n=n)), owner, logins)
                    if not plan or not role_file(plan["role"]).get("run"):
                        continue
                    role = plan["role"]
                    if role in started or role_busy(role):
                        continue  # one start per role per pass; a run already going is left alone, and the next pass looks again
                    start_with_mark(repo, n, role, dispatch_inputs(plan["signal"], "answer", repo, n),
                                    f"Answer seen; the `{role}` role is starting on it (signal = this issue). It acts on the answer and says here what it did. {ANSWER_MARK.format(id=plan['id'])}" + FOOTER)
                    report["dispatched"].append(f"{repo}#{n} answer -> {role}")
                    started.add(role)
                    report["latency_hours"].append(round((now - ts(plan["at"])).total_seconds() / 3600, 1))

    for repo, product in (cfg.get("ci_main") or {}).items():
        with guarded(f"ci_main {repo}"):
            runs = []
            for event in ("push", "schedule"):  # a nightly scan on main fails on no push (the loop audit, 2026-11-05)
                got = gh.get(f"repos/{repo}/actions/runs", branch="main", event=event, per_page=50)
                runs += got.get("workflow_runs", []) if isinstance(got, dict) else []
            latest = latest_by_workflow(runs)
            if not latest:
                continue
            open_issues = gh.get(f"repos/{repo}/issues", state="open", labels="ci-failure", per_page=100)
            plan = ci_plan(latest, open_issues, product)
            if plan["open"]:
                ensure_labels(repo, {"ci-failure", "type:bug", product, "severity:high"})
            for item in plan["open"]:
                gh.write("POST", f"repos/{repo}/issues", {"title": item["title"], "body": item["body"], "labels": item["labels"]})
                report["routed"].append(f"{repo} ci_main {item['title']!r}")
                report["latency_hours"].append(round((now - ts(item["signal_at"])).total_seconds() / 3600, 1))
            for item in plan["close"]:
                gh.write("POST", f"repos/{repo}/issues/{item['number']}/comments", {"body": item["comment"]})
                gh.write("PATCH", f"repos/{repo}/issues/{item['number']}", {"state": "closed", "state_reason": "completed"})
                report["closed"].append(f"{repo}#{item['number']}")

    if cfg.get("delivered"):
        backfill = cfg["delivered"].get("backfill") if isinstance(cfg["delivered"], dict) else None
        since = delivered_since(now, backfill).date().isoformat()
        pending: set[tuple[str, int]] = set()
        for repo in (cfg.get("tool_requests") or []):
            for pr in gh.get(f"repos/{repo}/pulls", state="open", per_page=100):
                pending |= set(signal_refs(pr.get("body"), repo))
        requests: dict[tuple[str, int], dict] = {}
        for repo in (cfg.get("tool_requests") or []):
            with guarded(f"delivered {repo}"):
                found = gh.get("search/issues", q=f"repo:{repo}+is:pr+is:merged+merged:>={since}", per_page=100).get("items", [])
                for pr in found:
                    pr = {**pr, "merged_at": (pr.get("pull_request") or {}).get("merged_at") or pr.get("closed_at") or ""}
                    for key, kind in signal_refs(pr.get("body"), repo).items():
                        if kind == "close" or key[0] not in cfg["tool_requests"]:
                            continue
                        if key not in requests:
                            # A Signal link to an issue that doesn't exist (a bare #N meant for another repository) is skipped,
                            # not the end of the pass (every pass once failed on a "#606" meant for another repository).
                            requests[key] = gh.get_or_none(f"repos/{key[0]}/issues/{key[1]}")
                            if requests[key] is None:
                                print(f"::warning::{repo}#{pr.get('number')}: its Signal links {key[0]}#{key[1]}, which doesn't exist; skipped", file=sys.stderr)
                        req = requests[key]
                        if req is None or req.get("state") != "open" or "tool-request" not in labels_of(req) or "pull_request" in req:
                            continue
                        plan = delivered_plan(pr, repo, req, gh.get(f"repos/{key[0]}/issues/{key[1]}/comments", per_page=100), key in pending, owner_role(key[0]))
                        if not plan:
                            continue
                        gh.write("POST", f"repos/{key[0]}/issues/{key[1]}/comments", {"body": plan["comment"]})
                        if plan.get("label"):
                            ensure_labels(key[0], {plan["label"]})
                            gh.write("POST", f"repos/{key[0]}/issues/{key[1]}/labels", {"labels": [plan["label"]]})
                        report["routed"].append(f"{key[0]}#{key[1]} delivered ({'part' if kind == 'part' else 'flagged'}) by {repo}#{pr['number']}")
    for repo in (cfg.get("run_failed") or []):
        workflows = gh.get(f"repos/{repo}/actions/workflows", per_page=100).get("workflows", [])
        roles = {Path(w["path"]).stem.removeprefix("role-"): w for w in workflows if re.fullmatch(r"\.github/workflows/role-[\w-]+\.ya?ml", w["path"])}
        open_issues = {i["title"]: i for i in gh.get(f"repos/{repo}/issues", state="open", labels="run-failure", per_page=100) if "pull_request" not in i}
        ensured = False
        for role, w in sorted(roles.items()):
            with guarded(f"run_failed {role}"):
                runs = gh.get(f"repos/{repo}/actions/workflows/{w['id']}/runs", status="completed", per_page=20).get("workflow_runs", [])
                issue = open_issues.get(run_failed_title(role))
                comments = gh.get(f"repos/{repo}/issues/{issue['number']}/comments", per_page=100) if issue else []
                plan = run_failed_plan(role, runs, issue, comments, [], [], owner)
                if plan and ("open" in plan or "comment" in plan):
                    run_id = RUN_FAILED_MARK_RE.search((plan.get("open") or plan.get("comment"))["body"]).group(1)
                    jobs = gh.get(f"repos/{repo}/actions/runs/{run_id}/jobs", per_page=100).get("jobs", [])
                    artifacts = gh.get(f"repos/{repo}/actions/runs/{run_id}/artifacts", per_page=100).get("artifacts", [])
                    plan = run_failed_plan(role, runs, issue, comments, jobs, artifacts, owner)
                if not plan:
                    continue
                if "open" in plan:
                    if not ensured:
                        ensure_labels(repo, {"run-failure", "type:bug", "severity:high"})
                        ensured = True
                    item = plan["open"]
                    gh.write("POST", f"repos/{repo}/issues", {"title": item["title"], "body": item["body"], "labels": item["labels"]})
                    report["routed"].append(f"{repo} run_failed {item['title']!r}")
                    report["latency_hours"].append(round((now - ts(item["signal_at"])).total_seconds() / 3600, 1))
                elif "comment" in plan:
                    gh.write("POST", f"repos/{repo}/issues/{plan['comment']['number']}/comments", {"body": plan["comment"]["body"]})
                    report["routed"].append(f"{repo}#{plan['comment']['number']} run_failed again")
                else:
                    gh.write("POST", f"repos/{repo}/issues/{plan['close']['number']}/comments", {"body": plan["close"]["comment"]})
                    gh.write("PATCH", f"repos/{repo}/issues/{plan['close']['number']}", {"state": "closed", "state_reason": "completed"})
                    report["closed"].append(f"{repo}#{plan['close']['number']}")

    if cfg.get("override"):
        watched, unreachable = override_repos()
        if unreachable:
            print(f"::warning::the override rule skips {', '.join(unreachable)}: they require claude-review, but the {ROUTER_ROLE} "
                  f"role's writes.repos doesn't include them, so it can't ask there", file=sys.stderr)
        since = (now - timedelta(hours=48)).date().isoformat()  # whole days; merged_at below trims to 48 hours
        not_deployer = f"+-author:app/{DEPLOYER_LOGIN.removesuffix('[bot]')}" if DEPLOYER_LOGIN else ""
        result = gh.get("search/issues", q=f"org:{ORG}+is:pr+is:merged+merged:>={since}{not_deployer}", sort="updated", order="desc", per_page=100)
        found = result.get("items", [])
        if result.get("total_count", 0) > len(found):  # one search page; say so rather than skip silently
            report["override_unchecked"] = result["total_count"] - len(found)
        for item in found:
            with guarded(f"override {item['repository_url'].split('/repos/', 1)[1]}#{item['number']}"):
                repo = item["repository_url"].split("/repos/", 1)[1]
                merged_at = (item.get("pull_request") or {}).get("merged_at") or ""
                if repo not in watched or not merged_at or ts(merged_at) < now - timedelta(hours=48):
                    continue
                n = item["number"]
                comments = gh.get(f"repos/{repo}/issues/{n}/comments", per_page=100)
                if not any((c.get("user") or {}).get("login") == REVIEWER_LOGIN and "Verdict: FAIL (" in (c.get("body") or "") for c in comments):
                    continue  # no FAIL from the reviewer at all: skip the PR fetch
                plan = override_plan(gh.get(f"repos/{repo}/pulls/{n}"), comments)
                if not plan:
                    continue
                gh.write("POST", f"repos/{repo}/issues/{n}/comments", {"body": plan["comment"]})
                report["routed"].append(f"{repo}#{n} override asked")
                report["latency_hours"].append(round((now - ts(merged_at)).total_seconds() / 3600, 1))

    gr = cfg.get("gate_rerun") or {}
    if gr.get("repos"):
        repos = gr["repos"]
        reach = {p.name: set(role_repos(p.name)) | {r for r in repos if owner_role(r) == p.name}
                 for p in sorted(ROLES.iterdir()) if (p / "role.yaml").is_file()}
        log = subprocess.run(["git", "-C", str(TOP), "log", f"--since={int(gr.get('window_days', 7))}.days",
                              "--format=%x00%cI", "--name-only", "HEAD"], capture_output=True, text=True, check=True).stdout
        changed = gate_policy_changes(parse_policy_log(log), repos, reach)
        left = int(gr.get("max_per_pass", 20))
        lines = report["gate_rerun"] = []
        for repo in repos:
            if repo not in changed:
                continue
            for pr in gh.get(f"repos/{repo}/pulls", state="open", per_page=100):
                n = pr["number"]
                runs = gh.get(f"repos/{repo}/actions/runs", head_sha=pr["head"]["sha"], per_page=100)
                plan = gate_rerun_plan(pr, runs.get("workflow_runs", []) if isinstance(runs, dict) else [], changed[repo], now)
                if not plan:
                    continue
                if "skip" in plan:
                    lines.append(f"{repo}#{n}: skipped, {plan['skip']}")
                    continue
                if left <= 0:
                    lines.append(f"{repo}#{n}: run {plan['rerun']} waits for the next pass (max_per_pass)")
                    continue
                left -= 1
                err = gh.attempt("POST", f"repos/{repo}/actions/runs/{plan['rerun']}/rerun", {})
                if err:
                    refused.append(f"{repo}#{n}: run {plan['rerun']} rerun refused: {err}")
                    lines.append(refused[-1])
                else:
                    lines.append(f"{repo}#{n} run {plan['rerun']} rerun requested")

    ft = cfg.get("follow_through")
    if ft:
        ft = ft if isinstance(ft, dict) else {}
        cap, left = int(ft.get("rerun_cap", 2)), int(ft.get("max_per_pass", 20))
        report["follow_through"] = []
        for repo in (cfg.get("reviews") or []):
            with guarded(f"follow_through {repo}"):
                for listed in gh.get(f"repos/{repo}/pulls", state="open", per_page=50):
                    if (listed.get("user") or {}).get("login", "") not in logins or listed.get("draft"):
                        continue
                    n = listed["number"]
                    pr = gh.get(f"repos/{repo}/pulls/{n}")
                    sha = pr["head"]["sha"]
                    got = gh.get(f"repos/{repo}/actions/runs", head_sha=sha, per_page=100)
                    latest = latest_pr_runs(got.get("workflow_runs", []) if isinstance(got, dict) else [], sha)
                    jobs = {r["id"]: gh.get(f"repos/{repo}/actions/runs/{r['id']}/jobs", per_page=100).get("jobs", [])
                            for r in latest.values() if r.get("conclusion") in FAILED_RUN}
                    review_red = REVIEW_WORKFLOW in latest and latest[REVIEW_WORKFLOW].get("conclusion") in FAILED_RUN
                    workflow_pr = review_red and any(f["filename"].startswith(".github/workflows/") for f in gh.get(f"repos/{repo}/pulls/{n}/files", per_page=100))
                    approved = review_red and person_approved(gh.get(f"repos/{repo}/pulls/{n}/reviews", per_page=100), sha)
                    comments = gh.get(f"repos/{repo}/issues/{n}/comments", per_page=100)
                    plan = follow_plan(pr, latest, jobs, comments, workflow_pr, cap, approved)
                    report["follow_through"] += [f"{repo}#{n}: {why}" for why in plan["stuck"]]
                    for run_id in plan["rerun"]:
                        if left <= 0:
                            report["follow_through"].append(f"{repo}#{n}: run {run_id} waits for the next pass (max_per_pass)")
                            continue
                        left -= 1
                        err = gh.attempt("POST", f"repos/{repo}/actions/runs/{run_id}/rerun-failed-jobs", {})
                        if err:
                            refused.append(f"{repo}#{n}: run {run_id} re-run refused: {err}")
                        else:
                            report["follow_through"].append(f"{repo}#{n}: run {run_id} re-run")
                    why, role = plan["wake"], pr_role(pr, repo)
                    if not why or not role or role in started or follow_marked(comments, sha, why) or role_busy(role):
                        continue
                    start_with_mark(repo, n, role, dispatch_inputs(pr.get("html_url", ""), f"follow-through {why}", repo, n),
                                    f"The `{role}` role is starting on this PR: {FOLLOW_WHY[why]}. {FOLLOW_MARK.format(sha=sha, why=why)}" + FOOTER)
                    report["dispatched"].append(f"{repo}#{n} follow-through ({why}) -> {role}")
                    started.add(role)

    lat = report["latency_hours"]
    report["routed_within_1h"] = round(sum(h <= 1.0 for h in lat) / len(lat), 2) if lat else None
    report["writes"] = gh.writes if a.dry_run else len(gh.writes)
    if refused:
        report["refused"] = refused
    print(json.dumps(report, indent=2))
    if refused:
        print(f"::error::{len(refused)} write(s) refused, each listed in the report; every rule still ran:\n" + "\n".join(refused), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
