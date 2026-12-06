"""Project only machine usage metadata from explicitly bound client sessions.

Source records may contain conversation content. Never persist, print, hash or otherwise
export those records: only the allowlisted usage/identity projection leaves the parser.
"""

# Validated SQL identifiers/values, no shell or provider API calls.
# ruff: noqa: S608
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from task_telemetry import literal, sql
from task_usage import TOKENS, identifier, timestamp, usage_sql, validate

CLIENTS = {"codex": "codex-rollout-v1", "claude": "claude-request-v1", "kimi": "kimi-wire-1.5"}


class CollectionError(ValueError):
    pass


def records(path):
    """A torn final append is retryable; malformed complete lines are not ignored."""
    with path.open() as stream:
        for line in stream:
            if not line.endswith("\n"):
                yield {"incomplete_append": True}
                break
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError
            except (ValueError, TypeError):
                raise CollectionError("source_invalid") from None
            yield row


def count(value):
    if value is not None and (type(value) is not int or not 0 <= value <= 2**63 - 1):
        raise CollectionError("source_invalid")
    return value


def add(*values):
    values = [count(v) for v in values]
    return sum(values) if all(v is not None for v in values) else None


def project(client, path, session, with_state=False):
    """Return request metadata, final turn times, and parser coverage limitations.

    Codex cumulative totals become adjacent deltas, never last_usage + total_usage.
    Claude streaming copies are collapsed by message ID before immutable ingestion.
    Kimi 2.4.x usage.record is per request; context-size events are never usage.
    """
    output, ended = [], []
    previous = None
    provider = model = None
    seen = {}
    reason = None
    active = False
    for index, row in enumerate(records(path)):
        if row.get("incomplete_append"):
            active = True
            continue
        kind = row.get("type")
        if client == "codex":
            if kind not in {"session_meta", "turn_context", "event_msg"}:
                continue
            payload = row.get("payload") or {}
            if not isinstance(payload, dict):
                raise CollectionError("source_invalid")
            if kind == "session_meta":
                if provider is None and payload.get("id") != session:
                    raise CollectionError("source_invalid")
                # A forked or subagent thread replays its parent's session_meta after its
                # own; only the first row identifies the bound session.
                if provider is None:
                    provider = payload.get("model_provider")
            if kind == "turn_context":
                model = payload.get("model")
                active = True
            if kind != "event_msg":
                continue
            if payload.get("type") in {"task_complete", "turn_complete"}:
                ended.append(row["timestamp"])
                active = False
            if payload.get("type") in {"task_started", "turn_started"}:
                active = True
            if payload.get("type") != "token_count" or not payload.get("info"):
                continue
            info = payload["info"]
            if not isinstance(info, dict):
                raise CollectionError("source_invalid")
            raw = info.get("total_token_usage")
            if not isinstance(raw, dict):
                reason = "counters_missing"
                continue
            current = {k: count(raw.get(k)) for k in TOKENS}
            if previous == current:
                continue
            active = True
            if previous is None:
                # This is the first cumulative event in the complete session source.
                # Its totals cover the session prefix, not a last-request counter.
                previous = {k: 0 if current[k] is not None else None for k in TOKENS}
            delta = {
                k: current[k] - previous[k]
                if current[k] is not None and previous[k] is not None
                else None
                for k in TOKENS
            }
            previous = current
            if any(v is not None and v < 0 for v in delta.values()):
                reason = "counter_reset"
                continue
            output.append(
                dict(
                    sample_id=f"counter-{index}",
                    provider=provider or "unknown",
                    model=model,
                    sampled_at=row["timestamp"],
                    **delta,
                )
            )
        elif client == "claude":
            if kind == "user":
                # A subagent's last turn can end on a tool result (its final answer tool)
                # rather than an end_turn message; Claude marks that record.
                if row.get("toolEndsTurn") is True and isinstance(row.get("timestamp"), str):
                    ended.append(row["timestamp"])
                    active = False
                else:
                    active = True
            if kind != "assistant":
                continue
            if row.get("isSidechain") and ":agent:" not in session:
                continue
            if row.get("sessionId") != session.split(":agent:")[0]:
                raise CollectionError("source_invalid")
            message = row.get("message") or {}
            if not isinstance(message, dict):
                raise CollectionError("source_invalid")
            raw = message.get("usage")
            mid = message.get("id")
            if not mid or not isinstance(raw, dict):
                continue
            # Locally generated messages (errors, interruptions) made no API request; a
            # final one still ends the turn.
            if message.get("model") == "<synthetic>":
                if message.get("stop_reason") is not None:
                    ended.append(row["timestamp"])
                    active = False
                continue
            # Only finalized API messages; intermediate streaming usage is mutable.
            if message.get("stop_reason") is None:
                continue
            inp = add(
                raw.get("input_tokens"),
                raw.get("cache_read_input_tokens"),
                raw.get("cache_creation_input_tokens"),
            )
            out = count(raw.get("output_tokens"))
            item = dict(
                sample_id=mid,
                provider=message.get("provider") or "unknown",
                model=message.get("model"),
                sampled_at=row["timestamp"],
                input_tokens=inp,
                cached_input_tokens=count(raw.get("cache_read_input_tokens")),
                cache_creation_tokens=count(raw.get("cache_creation_input_tokens")),
                output_tokens=out,
                total_tokens=add(inp, out),
            )
            if mid in seen:
                if any(seen[mid][k] != item[k] for k in item if k != "sampled_at"):
                    raise CollectionError("source_invalid")
            else:
                # Claude emits the same completed request once per content block,
                # with different envelope timestamps. Keep its first final copy.
                seen[mid] = item
            if message.get("stop_reason") == "end_turn":
                ended.append(row["timestamp"])
                active = False
            else:
                active = True
        else:
            expected_agent = session.partition(":agent:")[2] or "main"
            if row.get("agentId") not in {None, expected_agent}:
                continue
            if kind == "metadata" and row.get("protocol_version") != "1.5":
                raise CollectionError("source_invalid")
            if kind == "llm.request":
                provider = row.get("provider")
                active = True
            if kind in {"agent.turn.started", "turn.prompt"}:
                active = True
            if kind in {"agent.turn.ended", "turn.ended"}:
                ended.append(datetime.fromtimestamp(row["time"] / 1000, UTC).isoformat())
                active = False
            if kind != "usage.record":
                continue
            raw = row.get("usage") or {}
            if not isinstance(raw, dict):
                raise CollectionError("source_invalid")
            inp = add(
                raw.get("inputOther"), raw.get("inputCacheRead"), raw.get("inputCacheCreation")
            )
            out = count(raw.get("output"))
            output.append(
                dict(
                    sample_id=f"request-{index}",
                    provider=provider or "unknown",
                    model=row.get("model"),
                    sampled_at=datetime.fromtimestamp(row["time"] / 1000, UTC).isoformat(),
                    input_tokens=inp,
                    cached_input_tokens=count(raw.get("inputCacheRead")),
                    cache_creation_tokens=count(raw.get("inputCacheCreation")),
                    output_tokens=out,
                    total_tokens=add(inp, out),
                )
            )
    if client == "claude":
        output = list(seen.values())
    if with_state:
        return output, ended, reason, active
    return output, ended, reason


def activity(client, path, session):
    """Content-free effectiveness signals: human prompt times and agent turn intervals.

    A turn runs from the first record after the previous turn end to the next turn end
    (tool runs inside a turn count as active). Only structure is inspected: record
    types, flags and block types, never text. Subagent sessions have no human prompts.
    """
    agent = session.partition(":agent:")[2]
    prompts, turns = [], []
    start = last = None

    def when(row):
        if client == "kimi":
            value = row.get("time")
            return datetime.fromtimestamp(value / 1000, UTC) if isinstance(value, int) else None
        value = row.get("timestamp")
        return timestamp(value) if isinstance(value, str) else None

    for row in records(path):
        if row.get("incomplete_append"):
            break
        kind = row.get("type")
        moment = when(row)
        if moment is None:
            continue
        prompt = end = False
        relevant = True
        if client == "claude":
            if row.get("isSidechain") and not agent:
                continue
            message = row.get("message") if isinstance(row.get("message"), dict) else {}
            if kind == "user" and row.get("isMeta"):
                continue  # Injected context (caveats, reminders), neither prompt nor work.
            origin = row.get("origin") if isinstance(row.get("origin"), dict) else None
            if kind == "user" and origin and origin.get("kind") == "task-notification":
                # A background-task notification is queued, often while the session is
                # idle; when it wakes the model, the reply that follows opens the turn.
                continue
            if kind == "user":
                content = message.get("content")
                tool_result = isinstance(content, list) and any(
                    isinstance(b, dict) and b.get("type") == "tool_result" for b in content
                )
                # Newer transcripts say who sent a record (human, peer session, ...);
                # older ones have no origin and keep the structural rule.
                prompt = not (
                    agent
                    or tool_result
                    or row.get("isCompactSummary")
                    or "toolUseResult" in row
                    or (origin is not None and origin.get("kind") != "human")
                )
                end = row.get("toolEndsTurn") is True
            elif kind == "assistant":
                stop = message.get("stop_reason")
                end = stop == "end_turn" or (
                    message.get("model") == "<synthetic>" and stop is not None
                )
            else:
                relevant = False
        elif client == "codex":
            payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
            event = payload.get("type") if kind == "event_msg" else kind
            prompt = event == "task_started"
            end = event in {"task_complete", "turn_complete", "turn_aborted"}
            relevant = kind in {"event_msg", "turn_context", "response_item"}
        else:
            if row.get("agentId") not in {None, agent or "main"}:
                continue
            prompt = kind == "turn.prompt" and not agent
            end = kind in {"agent.turn.ended", "turn.ended"}
            relevant = kind in {
                "turn.prompt",
                "agent.turn.started",
                "llm.request",
                "usage.record",
                "agent.turn.ended",
                "turn.ended",
            }
        if not relevant:
            continue
        if prompt:
            prompts.append(moment)
        if start is None:
            start = moment
        last = moment
        if end:
            turns.append((start, moment))
            start = None
    if start is not None and last is not None:
        turns.append((start, last))
    return prompts, turns


def window_activity(prompts, turns, start, end):
    """Human prompts and active milliseconds inside [start, end) (end None = open)."""
    inside = sum(1 for p in prompts if p >= start and (end is None or p < end))
    total = 0.0
    for begin, finish in turns:
        lo = max(begin, start)
        hi = finish if end is None else min(finish, end)
        if hi > lo:
            total += (hi - lo).total_seconds()
    return inside, int(total * 1000)


def locate(client, session, home=None):
    identifier(session)
    # Session IDs are filename components, never caller-supplied glob expressions.
    parent, _, agent = session.partition(":agent:")
    if any(c in parent + agent for c in "/:@+"):
        raise CollectionError("source_invalid")
    home = Path.home() if home is None else Path(home)
    if client == "codex":
        root = Path(os.environ.get("CODEX_HOME", home / ".codex")) / "sessions"
        files = list(root.glob(f"**/*{parent}.jsonl"))
    elif client == "claude":
        root = Path(os.environ.get("CLAUDE_CONFIG_DIR", home / ".claude")) / "projects"
        files = (
            list(root.glob(f"*/{parent}/subagents/agent-{agent}.jsonl"))
            if agent
            else list(root.glob(f"*/{parent}.jsonl"))
        )
    else:
        root = Path(os.environ.get("KIMI_CODE_HOME", home / ".kimi-code")) / "sessions"
        files = list(root.glob(f"*/session_{parent}/agents/{agent or 'main'}/wire.jsonl"))
    if not files:
        raise CollectionError("source_missing")
    if len(files) != 1:
        raise CollectionError("source_ambiguous")
    path = files[0]
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise CollectionError("source_invalid")
    return path


def current(environ):
    client = environ.get("BSS_TASK_OWNER")
    if client is None:
        client = (
            "codex"
            if environ.get("CODEX_THREAD_ID")
            else (
                "claude"
                if environ.get("CLAUDE_SESSION_ID")
                else ("kimi" if environ.get("KIMI_SESSION_ID") else None)
            )
        )
    if client is None and claude_session():
        client = "claude"
    if client not in CLIENTS:
        return None, None
    session = environ.get("BSS_TELEMETRY_SESSION_ID") or environ.get(
        {"codex": "CODEX_THREAD_ID", "claude": "CLAUDE_SESSION_ID", "kimi": "KIMI_SESSION_ID"}[
            client
        ]
    )
    if not session and client == "claude":
        session = claude_session()
        # A subagent's make call carries its agent id (.claude/hooks/agent-telemetry.py):
        # bind the agent's own source, never the orchestrating parent session.
        agent = environ.get("BSS_TELEMETRY_AGENT")
        if session and agent and re.fullmatch(r"[a-z0-9]{1,64}", agent):
            session = f"{session}:agent:{agent}"
    if not session and client == "kimi":
        session = kimi_session()
    if session:
        identifier(session)
    return client, session or "unavailable"


def kimi_session(proc="/proc"):
    """Match Kimi's process-owned session lock to our ancestry, never 'latest session'."""
    home = Path(os.environ.get("KIMI_CODE_HOME", Path.home() / ".kimi-code"))
    root = home / "locks/sessions"
    hostname = os.uname().nodename
    proc = Path(proc)
    pid = os.getpid()
    for _ in range(64):
        try:
            fields = (proc / f"{pid}/stat").read_text().rsplit(")", 1)[1].split()
            sessions = set()
            for registry in root.glob("session_*.lock"):
                try:
                    if registry.is_symlink() or registry.stat().st_size > 65536:
                        continue
                    row = json.loads(registry.read_text())
                    token = row.get("token")
                    if (
                        row.get("version") != 1
                        or row.get("pid") != pid
                        or row.get("hostname") != hostname
                        or not isinstance(token, str)
                        or not token.startswith(f"{pid}:")
                    ):
                        continue
                    identifier(token)
                    session = registry.name.removeprefix("session_").removesuffix(".lock")
                    identifier(session)
                    locate("kimi", session)
                    sessions.add(session)
                except (OSError, ValueError, TypeError, AttributeError):
                    continue
            if sessions:
                return sessions.pop() if len(sessions) == 1 else None
            pid = int(fields[1])
            if pid <= 1:
                break
        except (OSError, ValueError, TypeError, IndexError, AttributeError):
            break
    return None


def claude_session():
    """Match Claude's machine process registry to our ancestry, never 'latest session'."""
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")) / "sessions"
    pid = os.getpid()
    for _ in range(64):
        try:
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            registry = root / f"{pid}.json"
            if registry.exists() and not registry.is_symlink() and registry.stat().st_size <= 65536:
                row = json.loads(registry.read_text())
                if row.get("pid") == pid and str(row.get("procStart")) == fields[19]:
                    session = row.get("sessionId")
                    identifier(session)
                    return session
            pid = int(fields[1])
            if pid <= 1:
                break
        except (OSError, ValueError, TypeError, IndexError, AttributeError):
            break
    return None


def bind(task, client, session, bound_at=None, binding="explicit"):
    """The first binding wins. Rebinding a session closes its previous issue window.

    'explicit': the session itself ran a lifecycle target (or an operator named it).
    'delegated': a child discovered inside a bound parent's window. An explicit binding
    upgrades a delegated one, never the reverse.
    """
    if binding not in {"explicit", "delegated"}:
        raise ValueError("invalid binding kind")
    identifier(task)
    task_match = re.fullmatch(r"issue-([1-9][0-9]*)-[a-z0-9-]+", task)
    if not task_match or len(task) > 80:
        raise ValueError("invalid task identity")
    identifier(session)
    if client not in CLIENTS:
        raise ValueError("invalid client")
    t, c, s = map(literal, (task, client, session))
    source = literal(CLIENTS[client])
    # Initial client binding starts at its validated startup event, even when this
    # collector was introduced partway through an already-running task.
    boundary = (
        literal(bound_at) + "::timestamptz"
        if bound_at
        else (
            "CASE WHEN NOT EXISTS (SELECT 1 FROM usage_collections "
            f"WHERE task_id={t} AND client={c}) "
            "THEN COALESCE((SELECT min(occurred_at) FROM workflow_events "
            f"WHERE task_id={t} AND event_type='start-task' AND metadata->>'client'={c}),now()) "
            "ELSE now() END"
        )
    )
    if bound_at:
        timestamp(bound_at)
    sql(f"""BEGIN; SELECT pg_advisory_xact_lock(82003);
        INSERT INTO tasks(task_id,issue_number,branch)
         VALUES({t},{int(task_match[1])},{t}) ON CONFLICT DO NOTHING;
        UPDATE usage_collections SET closed_at = COALESCE(closed_at, now())
         WHERE client={c} AND external_session_id={s} AND task_id<>{t}
         AND {literal(binding)}='explicit';
        INSERT INTO usage_collections(task_id,client,external_session_id,source,bound_at,binding)
         VALUES({t},{c},{s},{source},{boundary},{literal(binding)})
         ON CONFLICT (task_id,client,external_session_id) DO UPDATE SET binding='explicit'
         WHERE {literal(binding)}='explicit'; COMMIT;""")


def delegates(row):
    """Discover only machine parent relationships and session-owned agent directories."""
    client, session = row["client"], row["external_session_id"]
    if session == "unavailable" or ":agent:" in session:
        return []
    try:
        source = locate(client, session)
    except CollectionError:
        return []
    found = []
    if client == "codex":
        root = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "sessions"
        for path in root.glob("**/*.jsonl"):
            try:
                first = next(records(path), {})
                payload = first.get("payload") or {}
                relation = payload.get("source") or {}
                if isinstance(relation, dict):
                    spawned = relation.get("subagent", {}).get("thread_spawn", {})
                    if spawned.get("parent_thread_id") == session:
                        child = payload.get("id")
                        identifier(child)
                        found.append(child)
            except (OSError, ValueError, TypeError, AttributeError):
                continue
    elif client == "claude":
        for path in (source.parent / session / "subagents").glob("agent-*.jsonl"):
            found.append(session + ":agent:" + path.stem.removeprefix("agent-"))
    else:
        for path in source.parent.parent.glob("*/wire.jsonl"):
            if path.parent.name != "main":
                found.append(session + ":agent:" + path.parent.name)
    return found


def first_seen(client, session):
    """Timestamp of the source's first dated record: when a delegated session started."""
    try:
        for row in records(locate(client, session)):
            if client == "kimi" and isinstance(row.get("time"), int):
                return datetime.fromtimestamp(row["time"] / 1000, UTC)
            if client != "kimi" and isinstance(row.get("timestamp"), str):
                return timestamp(row["timestamp"])
    except (CollectionError, OSError, ValueError, TypeError, OverflowError):
        return None
    return None


def explicitly_bound(client, children):
    """Children that ran a lifecycle target themselves belong only to their own task."""
    if not children:
        return set()
    names = ",".join(literal(c) for c in children)
    return set(
        json.loads(
            sql(
                "SELECT COALESCE(json_agg(DISTINCT external_session_id),'[]') "
                f"FROM usage_collections WHERE client={literal(client)} "
                f"AND binding='explicit' AND external_session_id IN ({names});"
            )
        )
    )


def spawned_within(row, started):
    """A delegate belongs to a parent window only when it started inside that window."""
    if started is None:
        return False
    if started < timestamp(row["bound_at"]):
        return False
    ends = [timestamp(row[k]) for k in ("closed_at", "next_bound_at") if row.get(k)]
    return not ends or started < min(ends)


def collection_rows(task):
    identifier(task)
    return json.loads(
        sql(
            "SELECT COALESCE(json_agg(c),'[]') FROM "
            "(SELECT a.*, (SELECT min(b.bound_at) FROM usage_collections b "
            "WHERE b.client=a.client AND b.external_session_id=a.external_session_id "
            "AND b.bound_at>a.bound_at) AS next_bound_at "
            f"FROM usage_collections a WHERE task_id={literal(task)}) c;"
        )
    )


def collect_one(row, home=None):
    client, session = row["client"], row["external_session_id"]
    key = " AND ".join(
        f"{k}={literal(row[k])}" for k in ("task_id", "client", "external_session_id")
    )
    status, reason, samples = "unavailable", "counters_missing", []
    baseline = latest = None
    human_prompts = active_ms = None
    try:
        if session == "unavailable":
            raise CollectionError("session_identity_missing")
        path = locate(client, session, home)
        items, ended, limitation, active = project(client, path, session, with_state=True)
        prompt_times, turns = activity(client, path, session)
        start = timestamp(row["bound_at"])
        close = timestamp(row["closed_at"]) if row.get("closed_at") else None
        # A make command runs before its enclosing model request finishes. Wait for
        # the next machine turn end before declaring a closed window collected.
        end = min((timestamp(t) for t in ended if close and timestamp(t) >= close), default=None)
        # Handoff/delegation sources often finish before the task closes. A
        # terminal source with no later activity already has its final counter.
        if close and end is None and ended and not active:
            terminal = max(timestamp(t) for t in ended)
            if all(timestamp(i["sampled_at"]) <= terminal for i in items):
                end = terminal
        next_bound = timestamp(row["next_bound_at"]) if row.get("next_bound_at") else None
        capped = False
        if next_bound and (end is None or next_bound < end):
            end = next_bound
            capped = True
            limitation = limitation or "final_counter_pending"

        def total(selected):
            return {
                k: sum(s[k] for s in selected)
                if selected and all(s[k] is not None for s in selected)
                else None
                for k in TOKENS
            }

        human_prompts, active_ms = window_activity(prompt_times, turns, start, end)
        baseline = total([i for i in items if timestamp(i["sampled_at"]) < start])
        latest = total(
            [
                i
                for i in items
                if end is None
                or (
                    timestamp(i["sampled_at"]) < end
                    if capped
                    else timestamp(i["sampled_at"]) <= end
                )
            ]
        )
        for item in items:
            when = timestamp(item["sampled_at"])
            if when < start or (end and (when >= end if capped else when > end)):
                continue
            sample = validate(
                dict(
                    version=1,
                    task_id=row["task_id"],
                    client=client,
                    session_id=session,
                    source=CLIENTS[client],
                    kind="delta",
                    **item,
                )
            )
            samples.append(sample)
        if samples:
            status = "partial"
            missing_counts = any(any(s[k] is None for k in TOKENS) for s in samples)
            reason = limitation or (
                "counters_missing"
                if missing_counts
                else ("final_counter_pending" if close else "session_open")
            )
            if (
                end
                and not limitation
                and all(all(s[k] is not None for k in TOKENS) for s in samples)
            ):
                status, reason = "complete", "collected"
        elif limitation:
            reason = limitation
    except CollectionError as error:
        reason = str(error)
    except (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
        reason = "source_invalid"
    # One transaction for the entire projection and its coverage update. A failed
    # sample never advances coverage, and large sessions need only one DB roundtrip.
    statements = []
    for sample in samples:
        statements.append(usage_sql(sample).removeprefix("BEGIN;").removesuffix("COMMIT;"))
    statements.append(
        f"UPDATE usage_collections SET checked_at=now(),status={literal(status)},"
        f"reason={literal(reason)},baseline_tokens="
        f"CASE WHEN baseline_tokens IS NULL OR baseline_tokens='null'::jsonb "
        f"THEN {literal(json.dumps(baseline))}::jsonb ELSE baseline_tokens END,"
        f"latest_tokens={literal(json.dumps(latest))}::jsonb,"
        f"human_prompts={'NULL' if human_prompts is None else int(human_prompts)},"
        f"active_ms={'NULL' if active_ms is None else int(active_ms)} WHERE {key};"
    )
    sql("BEGIN;\n" + "\n".join(statements) + "\nCOMMIT;")
    return dict(
        client=client,
        session_id=session,
        status=status,
        reason=reason,
        observed_samples=len(samples),
    )


def collect(task, client=None, session=None, close=False):
    if client:
        bind(task, client, session or "unavailable")
    expected = json.loads(
        sql(
            "SELECT COALESCE(json_agg(x.client),'[]') FROM "
            "(SELECT DISTINCT metadata->>'client' AS client FROM workflow_events "
            f"WHERE task_id={literal(task)} AND event_type='start-task') x;"
        )
    )
    existing = {r["client"] for r in collection_rows(task)}
    for missing in set(expected) - existing:
        if missing in CLIENTS:
            bind(task, missing, "unavailable")
    # Recursively include nested delegates spawned inside the parent's window, unless
    # they bound a task themselves: an orchestrator running several issues in parallel
    # owns many children, and time slicing alone would charge them to the wrong issue.
    rows = collection_rows(task)
    known = {(r["client"], r["external_session_id"]) for r in rows}
    for row in rows:
        children = [c for c in delegates(row) if (row["client"], c) not in known]
        owned = explicitly_bound(row["client"], children)
        for child in children:
            if child in owned or not spawned_within(row, first_seen(row["client"], child)):
                continue
            if (row["client"], child) not in known:
                bind(task, row["client"], child, row["bound_at"], binding="delegated")
                known.add((row["client"], child))
                rows.extend(
                    r
                    for r in collection_rows(task)
                    if r["client"] == row["client"] and r["external_session_id"] == child
                )
    if close:
        sql(
            f"UPDATE usage_collections SET closed_at=COALESCE(closed_at,now()) "
            f"WHERE task_id={literal(task)};"
        )
    return [collect_one(row) for row in collection_rows(task)]


CATCH_UP_LIMIT = 20


def catch_up(limit=CATCH_UP_LIMIT, home=None):
    """One bounded pass over finished tasks whose closed windows wait for the final counter.

    finish-task's watcher gives up after two minutes, but the sources outlive the
    worktree: the next start-task (or telemetry-collect without a task) collects the
    missed tail. Open tasks and session_open results are never touched. A window capped
    by a later binding stays pending for good, so a row is re-collected only when its
    source changed after the row was last checked.
    """
    rows = json.loads(
        sql(
            "SELECT COALESCE(json_agg(c),'[]') FROM "
            "(SELECT a.*, (SELECT min(b.bound_at) FROM usage_collections b "
            "WHERE b.client=a.client AND b.external_session_id=a.external_session_id "
            "AND b.bound_at>a.bound_at) AS next_bound_at "
            "FROM usage_collections a JOIN tasks t ON t.task_id=a.task_id "
            "WHERE t.ended_at IS NOT NULL AND a.closed_at IS NOT NULL "
            "AND a.status='partial' AND a.reason='final_counter_pending' "
            "ORDER BY t.ended_at DESC, a.task_id, a.client, a.external_session_id) c;"
        )
    )
    rows = [row for row in rows if source_changed(row, home)][: int(limit)]
    return [dict(task_id=row["task_id"], **collect_one(row, home)) for row in rows]


def source_changed(row, home=None):
    try:
        path = locate(row["client"], row["external_session_id"], home)
        checked = row.get("checked_at")
        return not checked or path.stat().st_mtime > timestamp(checked).timestamp()
    except (CollectionError, OSError, ValueError):
        return False


def report_catch_up(quiet=True):
    """The catch-up as one line (none when quiet and idle), or a warning when it failed."""
    try:
        results = catch_up()
    except (
        OSError,
        ValueError,
        RuntimeError,
        TypeError,
        KeyError,
        AttributeError,
        subprocess.SubprocessError,
    ):
        print(
            "telemetry: catch-up of finished tasks failed; retry make telemetry-collect",
            file=sys.stderr,
        )
        return None
    done = sorted({int(r["task_id"].split("-")[1]) for r in results if r["status"] == "complete"})
    if done or (results and not quiet):
        print(
            f"telemetry catch-up: final counters collected for {len(done)} finished task(s)"
            + (f" ({', '.join(f'#{n}' for n in done)})" if done else "")
            + f"; {sum(r['status'] != 'complete' for r in results)} still pending",
            file=sys.stderr,
        )
    elif not quiet:
        print("telemetry catch-up: no pending final counters of finished tasks", file=sys.stderr)
    return results


def final_counter_only(results):
    """Every open result is a closed window whose last counter arrives after this turn."""
    pending = [r for r in results if r["status"] != "complete"]
    return bool(pending) and all(
        r["status"] == "partial" and r["reason"] == "final_counter_pending" for r in pending
    )


_ANNOUNCED = set()


def announce_final_counter(task, results):
    if task in _ANNOUNCED:
        return
    _ANNOUNCED.add(task)
    sessions = sum(r["status"] != "complete" for r in results)
    print(
        f"telemetry collection: final usage counter pending for {sessions} closed session(s); "
        "it is written when this agent turn ends and the background capture collects it "
        f"(fallback: make telemetry-watch TASK={task})",
        file=sys.stderr,
    )


def reset(task):
    """Forget a task's bindings and samples so they can be re-attributed from sources.

    Sources stay on disk; only this task's projection is removed. Used when a task's
    attribution was wrong (for example, before subagents bound their own issue).
    """
    identifier(task)
    t = literal(task)
    sql(
        "BEGIN; SELECT pg_advisory_xact_lock(82003);\n"
        "DELETE FROM usage_samples WHERE session_id IN (SELECT session_id FROM agent_sessions "
        f"WHERE task_id={t} AND session_id LIKE {literal(task + ':usage:%')});\n"
        f"DELETE FROM agent_sessions WHERE task_id={t} "
        f"AND session_id LIKE {literal(task + ':usage:%')};\n"
        f"DELETE FROM usage_collections WHERE task_id={t};\nCOMMIT;"
    )


def watch(task, attempts=60, pause=2):
    """Bounded final-tail capture after the enclosing agent response finishes.

    Runs from surviving primary sources, independently of disposable task runtime.
    The persisted ledger remains partial if the final machine counter never arrives.
    """
    for _ in range(attempts):
        results = collect(task)
        if results and all(r["status"] in {"complete", "unavailable"} for r in results):
            return results
        time.sleep(pause)
    return results


def launch_final_capture(task):
    import task_telemetry

    # finish-task has synchronized primary before emitting task-completed. Never
    # launch a process whose source files are about to be removed with a worktree.
    primary = task_telemetry.ROOT
    subprocess.Popen(  # noqa: S603 - fixed interpreter, validated task, no shell
        [sys.executable, "-B", str(primary / "scripts/task_collect.py"), "--watch", "--task", task],
        cwd=primary,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
        env={
            k: os.environ[k]
            for k in ("HOME", "PATH", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "KIMI_CODE_HOME")
            if k in os.environ
        },
    )


def capture_facts(task):
    """PR size, labels and epic once the PR is merged; refresh later with telemetry-facts."""
    try:
        import task_facts

        task_facts.capture(task)
    except (
        ImportError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        subprocess.SubprocessError,
    ):
        print("telemetry: PR facts not captured; retry make telemetry-facts", file=sys.stderr)


def automatic(task, operation, client=None, result=0, pr_number=None):
    """Fail open but visibly; retries reread bound sources, including closed sessions."""
    try:
        if operation == "start-task":
            # Before binding this task: a rebinding would cap the earlier window.
            report_catch_up()
        detected, session = current(os.environ)
        client = client or detected
        if operation.startswith(("finish-task", "cleanup-task")) or operation == "task-completed":
            client = session = None
        results = collect(task, client, session, close=operation == "task-completed")
        if operation == "task-completed" and any(r["status"] == "partial" for r in results):
            launch_final_capture(task)
        if operation == "task-completed":
            capture_facts(task)
        if operation in {"finish-task", "task-completed"} and final_counter_only(results):
            announce_final_counter(task, results)
        elif operation in {"start-task", "finish-task", "task-completed"}:
            print("telemetry collection: " + json.dumps(results, sort_keys=True), file=sys.stderr)
        if operation == "start-task" and any(
            r["reason"] == "counters_missing" and r["observed_samples"] == 0 for r in results
        ):
            print(
                "telemetry: no usage observed after the binding yet - normal at startup; "
                "later lifecycle targets capture it",
                file=sys.stderr,
            )
        return results
    except (
        OSError,
        ValueError,
        RuntimeError,
        TypeError,
        KeyError,
        AttributeError,
        subprocess.SubprocessError,
    ):
        print(
            "telemetry: collection failed; retry make telemetry-collect after make telemetry-up",
            file=sys.stderr,
        )


NO_WORKTREE = (
    "telemetry: no task worktree here; run make telemetry-collect TASK=<task-id> "
    "(or make telemetry-watch TASK=<task-id> for the final tail after finish-task)"
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", default=os.environ.get("BSS_COLLECT_TASK"))
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    try:
        detected, detected_session = current(os.environ)
        client = os.environ.get("BSS_COLLECT_CLIENT") or detected
        session = os.environ.get("BSS_COLLECT_SESSION") or (
            detected_session if client == detected else None
        )
        if args.probe:
            if client not in CLIENTS or not session:
                raise ValueError("probe requires a client and session")
            items, ended, reason = project(client, locate(client, session), session)
            projection = json.dumps(items, sort_keys=True, separators=(",", ":"))
            result = dict(
                client=client,
                source=CLIENTS[client],
                session_id=session,
                observed_samples=len(items),
                observed_turn_ends=len(ended),
                reason=reason,
                tokens={
                    k: sum(r[k] for r in items)
                    if items and all(r[k] is not None for r in items)
                    else None
                    for k in TOKENS
                },
                projection_sha256=hashlib.sha256(projection.encode()).hexdigest(),
            )
            print(json.dumps(result, sort_keys=True))
            return int(not items or reason is not None)
        task = args.task
        if task:
            explicit_client = os.environ.get("BSS_COLLECT_CLIENT")
            explicit_session = os.environ.get("BSS_COLLECT_SESSION")
            if explicit_client and not explicit_session:
                raise ValueError("external-task registration requires an explicit session")
            client, session = explicit_client, explicit_session
        if not task:
            from task_quality import context
            from task_runtime import InvalidRuntime

            # Without a task, telemetry-collect first finishes earlier tasks' tails.
            caught = None if args.watch else report_catch_up(quiet=False)
            try:
                task = context()[2]
            except InvalidRuntime:
                print(NO_WORKTREE, file=sys.stderr)
                return int(caught is None)
        if args.watch:
            print(json.dumps({"collections": watch(task)}, sort_keys=True))
            return 0
        if os.environ.get("BSS_COLLECT_RESET") == "1":
            if not args.task:
                raise ValueError("reset requires an explicit task")
            reset(task)
        result = collect(task, client, session, close=os.environ.get("BSS_COLLECT_CLOSE") == "1")
        print(json.dumps({"collections": result}, sort_keys=True))
        return int(not result or any(r["status"] == "unavailable" for r in result))
    except (
        OSError,
        ValueError,
        RuntimeError,
        TypeError,
        KeyError,
        AttributeError,
        subprocess.SubprocessError,
    ):
        print(
            "telemetry: collection failed; check session binding, source and storage",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
