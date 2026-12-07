#!/usr/bin/env python3
"""Build the DSH port from ../skills without modifying the source.

Run with --check to compare bytes, executable bits and the complete file set.
Host adapters are literal, checked substitutions; upstream drift fails loudly.
Only the old runtime is replaced in full, from runtime.md beside this script.
"""
import argparse
import json
from pathlib import Path
import re
import stat
import sys

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "skills"
OUTPUT = HERE / "skills"
RUNTIME = Path("poteto-mode/references/orca-runtime.md")

# Whole passages are intentional overrides, not generic host-name replacement.
SUBSTITUTIONS = [
    ("orca-runtime.md", "dsh-runtime.md"),
    ("Orca runtime notes", "DSH runtime notes"),
    ("Running pstack in Orca", "Running pstack in DSH"),
    ("Use the current conversation or the workspace sessions the user selected. In Orca, use `orca agent list --json` to identify sessions for that workspace and `orca agent read <session-id> --json` to read a selected one. Use the supplied excerpt if that is all the host exposes.",
     "Use the current conversation or user-selected exported transcripts or excerpts. Follow the DSH runtime notes for authorized evidence access; do not assume a session-listing or session-reading API exists."),
    ("under the project's `.agents/skills/` or `~/.agents/skills/`", "under the confirmed project or user skill paths in the [DSH runtime notes](../poteto-mode/references/dsh-runtime.md)"),
    ("- Path: `.agents/skills/<handle>-mode/SKILL.md` in the project (or `~/.agents/skills/<handle>-mode/` if the user prefers a personal skill).", "- Path: use the confirmed project or personal skill directory in the [DSH runtime notes](../poteto-mode/references/dsh-runtime.md), with `<handle>-mode/SKILL.md` beneath it."),
    ("- Preserve the user's preferred trigger behavior. For explicitly invoked Codex modes, put `policy.allow_implicit_invocation: false` in `agents/openai.yaml`.", "- Preserve the user's preferred trigger behavior. For explicitly invoked DSH modes, put `disable-model-invocation: true` in SKILL.md frontmatter."),
    ("Use the current conversation. For an identified Orca session in the active workspace, use `orca agent read <session-id> --json`. Supply the matching transcript or a digest of the current run to the reviewers. Keep unrelated conversations outside the review.", "Use the current conversation or a user-selected exported transcript. Supply that transcript or a digest of the current run to the reviewers. Do not assume a session-reading API exists. Keep unrelated conversations outside the review."),
    ("the current conversation or the identified session from `orca agent read <session-id> --json`", "the current conversation or a user-selected exported transcript"),
    ("Read the candidate sessions identified by the evaluation, using `orca agent read <session-id> --json` where available.", "Read the user-provided candidate transcripts identified by the evaluation; do not assume a session-reading API exists. If traces are unavailable, report chain-following as unverified."),
    ("Use an identified Orca session from the same workspace (`orca agent read <session-id> --json`), a user-provided transcript or cloud-agent URL, or the indicated branch.", "Use the current conversation, a user-provided transcript or accessible cloud-agent URL, or the indicated branch. Do not assume a session-reading API exists."),
    ("Discover the read tools exposed by the active agent. In an Orca bot, `orca bot connectors` identifies connected sources. Other hosts expose a tools or connectors list. Map accessible readers to the evidence categories below.", "Discover the read tools exposed by the active agent with `ops_discover_tools`. Map actually available and authorized readers to the evidence categories below; report unavailable categories rather than inventing connectors."),
    ("workspace `.agents/skills/`, user-level `~/.agents/skills/`, or a plugin path actually reported by the host", "workspace `.dsh/skills/`, user-level `${DSH_HOME}/skills/` as resolved in the DSH runtime notes, or a plugin path actually reported by the host"),
    ("matching Orca browser, terminal or desktop tool", "matching available browser or desktop capability discovered with `ops_discover_tools`, or `bash` for CLI verification"),
    ("through the configured Orca workflow", "using the available authenticated PR tools within the authorized scope"),
    ("Follow Orca's workspace ownership", "Follow DSH's workspace and permission boundaries"),
    ("an Orca restart", "a DSH restart"),
    ("restart Orca", "restart DSH"),
    ("the assigned Orca worktree", "the assigned workspace or explicitly created Git worktree"),
    ("the host's **babysit** skill or Orca PR follow-up workflow", "an available PR follow-up skill or authenticated Git/GitHub tools within the user's authorized scope"),
    ("Follow Orca's PR ownership rules.", "Follow the user's PR scope and DSH permission boundaries."),
    ("with the available shell or an Orca terminal", "with the available `bash` tool or a discovered terminal capability"),
    ("2. For active work, continue in this session. For work that must resume later, use the Orca automation workflow with the event or deadline the user asked for. A supervised worker can report completion directly.", "2. For active work, continue in this session. Use `create_goal` for a direct human long-running objective, or resume the existing goal. Only create a scheduled task with `schedule_create` when the user explicitly requests scheduling. A worker can report completion with `send_message`. Follow the DSH runtime notes for continuation and scheduling boundaries."),
    ("5. Stop when the predicate is met, or when two consecutive iterations make no progress. You are stuck then; surface it, don't spin. Never relax the predicate to declare victory.", "5. Stop when the predicate is met. If iterations make no progress, surface the concrete blocker and follow DSH's active-goal continuation and blocked-state thresholds; this playbook does not override them. Never relax the predicate to declare victory."),
    ("Interrupt-chained resumes silently drop directives, so fire a fresh subagent with consolidated scope rather than trusting a \"done\" summary.", "Use `send_message` for follow-ups to continuable children and `interrupt_agent` only to stop work. Consolidate changed scope explicitly and verify artifacts rather than trusting a \"done\" summary."),
    ("You can spawn a subagent even though you are one; \"the app is small\" and \"a subagent cannot spawn one\" are both wrong.", "Nested delegation is available only within the host's current depth and permission limits; do not assume a child can spawn another child."),
    ("- `model`: your configured", "- `provider` and `model` together, selected via `list_subagent_models` (omit both for `inherit`): your configured"),
    ("- `model`: one model from", "- `provider` and `model` together, selected via `list_subagent_models` (omit both for `inherit`): one model from"),
    ("| Lens | `model` | Prompt template |", "| Lens | Configured provider/model pair or inherit (see DSH runtime notes) | Prompt template |"),
]

SETUP_OLD = """The pstack skills read `~/.config/orca/pstack-models.md` at invocation. Store selections in a Markdown section named for the active Orca agent, for example `## codex`. Each line has the shape `role: model`. A panel takes a comma-separated list. The host default works without a settings file.

1. Identify the active agent and the model choices its delegation tool actually accepts. An installed-agent list identifies agents, not entitled models. If the host exposes only its default, offer that choice.
2. Read the active agent's section if it exists. Show the effective model or panel for the roles the user wants to configure. The available roles are listed below.
3. Confirm the requested changes using the available model IDs. A choice of `inherit` uses the host default. If a user wants a panel, select the reviewers from models available to the same host. Distinguish multiple independent roles on one model from a cross-model review.
4. For a change, update the affected lines in that agent's section, preserving the other roles and agents. Create the directory and file on first save. For an inspection, report the effective selections. Read back a saved change and report the active agent and the changed roles."""
SETUP_NEW = """Use the [DSH runtime notes](../poteto-mode/references/dsh-runtime.md) for delegation and model selection. The pstack skills read `${DSH_PROFILE_DIR}/pstack-models.md` at invocation. Resolve DSH_PROFILE_DIR from the environment; do not guess a profile directory. Each line has the shape `role: inherit` or `role: provider/model`. Panels use comma-separated entries. Split provider/model at the first slash, since model IDs may contain slashes. This is a pstack convention, not a DSH configuration schema. The host default works without a settings file.

1. Call `list_subagent_models` without arguments to inspect providers, then with `provider` to inspect its models, and with both to inspect supported reasoning efforts. Use returned IDs, not an installed-agent list or invented aliases. If only the default is available, offer `inherit`.
2. Read the profile's settings if present. Show the effective provider/model or panel for the requested roles below. Missing or unavailable overrides fall back to the host default; report the fallback.
3. Confirm the requested changes using the available provider/model pairs. For explicit overrides pass both `provider` and `model` to `subagent`. For `inherit`, omit both fields; do not pass the literal string as a model. A panel uses available pairs; independent roles on one model are not cross-model review.
4. Update only the affected role lines, preserving unrelated settings. Create the file on first save only in the resolved profile directory. Inspection is read-only. Read back saved changes and report the profile and changed roles."""
SUBSTITUTIONS += [
    (SETUP_OLD, SETUP_NEW),
    ("Configure the models used by pstack roles in Orca.", "Configure the models used by pstack roles in DSH."),
]


def normalize_frontmatter(text, explicit, path):
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        raise ValueError(f"Missing frontmatter: {path}")
    header, body = text[4:].split("\n---\n", 1)
    lines = header.splitlines()
    descriptions = [i for i, line in enumerate(lines) if line.startswith("description: ")]
    if len(descriptions) != 1:
        raise ValueError(f"Expected one single-line description: {path}")
    i = descriptions[0]
    raw = lines[i][len("description: "):]
    if raw.startswith('"'):
        # Three source descriptions accidentally double-escape inner quotes.
        raw = raw.replace('\\\\"', '\\"')
        value = json.loads(raw)
    else:
        value = raw
    lines[i] = "description: " + json.dumps(value, ensure_ascii=False)
    if explicit:
        lines.insert(i + 1, "disable-model-invocation: true")
    return "---\n" + "\n".join(lines) + "\n---\n" + body


def expected_tree():
    skills = sorted(SOURCE.glob("*/SKILL.md"))
    if len(skills) != 34:
        raise ValueError(f"Expected 34 source skills, found {len(skills)}")
    explicit = set()
    for policy in sorted(SOURCE.glob("*/agents/openai.yaml")):
        if policy.read_text(encoding="utf-8").strip() != "policy:\n  allow_implicit_invocation: false":
            raise ValueError(f"Unreviewed invocation policy: {policy}")
        explicit.add(policy.parent.parent.name)
    counts = [0] * len(SUBSTITUTIONS)
    result = {}
    for source in sorted(SOURCE.rglob("*")):
        if source.is_symlink():
            raise ValueError(f"Source symlink is unsupported: {source}")
        if not source.is_file():
            continue
        relative = source.relative_to(SOURCE)
        if relative.parts[-2:] == ("agents", "openai.yaml"):
            continue
        data = source.read_bytes()
        if relative == RUNTIME:
            data = (HERE / "runtime.md").read_bytes()
            if not data.strip():
                raise ValueError("runtime.md must not be empty")
            relative = relative.with_name("dsh-runtime.md")
        elif source.suffix == ".md":
            text = data.decode("utf-8")
            for i, (old, new) in enumerate(SUBSTITUTIONS):
                counts[i] += text.count(old)
                text = text.replace(old, new)
            if source.name == "SKILL.md":
                text = normalize_frontmatter(text, relative.parts[0] in explicit, relative)
            if re.search(r"\borca\b|\bcodex\b|agents/openai\.yaml|\.agents/skills", text, re.I):
                raise ValueError(f"Unadapted host reference: {relative}")
            data = text.encode("utf-8")
        result[relative] = (data, stat.S_IMODE(source.stat().st_mode))
    unused = [old for (old, _), count in zip(SUBSTITUTIONS, counts) if not count]
    if unused:
        raise ValueError(f"Source changed; unused adapters: {unused!r}")
    return result


def existing_tree():
    if OUTPUT.is_symlink():
        raise ValueError(f"Output must not be a symlink: {OUTPUT}")
    paths = {}
    for path in sorted(OUTPUT.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Output symlink is unsupported: {path}")
        if path.is_file():
            paths[path.relative_to(OUTPUT)] = path
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare generated tree without writing")
    args = parser.parse_args()
    try:
        expected = expected_tree()
        actual = existing_tree()
        differences = []
        for relative, (data, mode) in expected.items():
            path = actual.get(relative)
            if path is None:
                differences.append(f"missing: {relative}")
            elif path.read_bytes() != data or (path.stat().st_mode & 0o111) != (mode & 0o111):
                differences.append(f"changed: {relative}")
        extra = sorted(set(actual) - set(expected))
        differences.extend(f"extra: {path}" for path in extra)
        if args.check:
            if differences:
                print("\n".join(differences), file=sys.stderr)
                return 1
            print(f"OK: 34 skills, {len(expected)} files match generated content and executable bits")
            return 0
        # Never delete possibly hand-authored files from a previous generated tree.
        if extra:
            raise ValueError("Unexpected output files; inspect and remove manually: "
                             + ", ".join(str(path) for path in extra))
        for relative, (data, mode) in expected.items():
            path = OUTPUT / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists() or path.read_bytes() != data:
                path.write_bytes(data)
            path.chmod(mode)
        print(f"Built 34 skills, {len(expected)} files ({len(differences)} differences reconciled)")
        return 0
    except (OSError, ValueError) as error:
        print(f"build: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
