"""Scriptable questions over observed and certified program facts."""

import argparse
import json
from pathlib import Path
import shlex
import subprocess
import time

import dejennings
from awhbitahl import facts

from . import drives, inputs, predicates, proof, query, run, workers
from .load import load_run


def _duration(img, args):
    songs = run.songs(img, args.song)
    if args.songlengths:
        return run.documented(img, args.songlengths, songs, args.frames)
    ns = [int(n) for n in args.calls.split(",")] if args.calls else [None]
    if len(ns) == 1:
        ns *= len(songs)
    if any(n is not None and n < 1 for n in ns):
        raise ValueError("invalid call count")
    return args.frames, dict(zip(songs, ns, strict=True))


def _fact(got, q):
    kind, pc, *rest = q.split(":")
    if len(rest) > 1:
        raise ValueError("invalid fact")
    return predicates.fact(got, kind, query.addr(pc), query.addr(rest[0]) if rest else None)


def _certificate(img, calls, key, value, threads=workers.DEFAULT):
    states, play = proof.starts(img, calls)
    try:
        got = workers.certify(
            [s.memory for s in states], play, run.VOLATILE, list(calls.values()), threads
        )
    except facts.Unproven as exc:
        if key != "refused":
            raise
        return int(value in str(exc)), str(exc)
    if key == "refused":
        return 0, "certified"
    if key == "form":
        return sum(route == value for route in got.proven.values()), value
    if key == "count":
        name, limit = value.split(">=")
        count = int(predicates.count(got, name))
        return count, f"{name}={count}", int(limit)
    if key == "fact":
        return _fact(got, value.removesuffix("@song")), value
    raise ValueError("unknown question")


def _answer(img, args):
    key, _, value = args.question.partition(":")
    frames, calls = _duration(img, args)
    scope = run.scope(calls.items())
    options = {"inputs": args.inputs, "drives": drives.chosen(img, args.drives, args.no_drive)}
    if args.frames < 1:
        raise ValueError("positive frames required")
    if run.interrupt_driven(img) and args.calls:
        frames = calls
    if key == "fact" and value.endswith("@observed"):
        got = run.observe(img, frames, args.song, **options)
        held = (
            ", ".join(f"song {s} for {n} frames" for s, n in frames.items())
            if isinstance(frames, dict)
            else f"{frames} frames"
        )
        return (_fact(got, value.removesuffix("@observed")), value), held
    if key == "fact" and value.endswith("@startup") and run.interrupt_driven(img):
        data = run.interrupt_analysis(img, frames, args.song, **options)
        n = sum(
            _fact(item.startup, value.removesuffix("@startup")) for item in data.interrupts.values()
        )
        return (n, value), data.scope
    if run.program(img) or (not img.header.get("play") and key != "origin"):
        raise ValueError("needs a SID with play")
    if key == "fact" and value.endswith("@synthetic"):
        observed = run.observe(img, frames, args.song, **options)
        analysis = proof.analyze(img, observed, args.song, calls, args.workers)
        return (_fact(analysis.synthetic.facts, value.removesuffix("@synthetic")), value), scope
    if key == "open":
        n = int(value) if value else calls
        answer = query.why(img, "repeat", want=args.song, calls=n)
        return (sum(v is None for v in answer["repeats"].values()), "open"), answer["scope"]
    if key in ("origin", "side"):
        name, expected = value.rsplit("=", 1)
        field = "outcome" if key == "side" else "origin"
        answer = query.why(
            img,
            "side:" + name if key == "side" else name,
            frames,
            args.song,
            calls,
            **options,
            workers=args.workers,
        )
        return (int(answer[field] == expected), answer[field]), answer["scope"]
    return _certificate(img, calls, key, value, args.workers), scope


def _external(cmd, argv):
    prefix = shlex.split(cmd)
    if not prefix:
        raise ValueError("empty stack")
    result = subprocess.run(
        prefix + ["-P", "-m", "jennings_handler", "ask", *argv],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode if result.returncode in (0, 1) else 2, result.stdout.strip()


def _batch(args):
    statuses = []
    for row in json.loads(args.set.read_text(encoding="utf8")):
        path = Path(row["image"])
        if not path.is_absolute():
            path = args.set.parent / path
        for stack in args.stack or [None]:
            start = time.monotonic()
            label, cmd = "local", None
            if stack:
                label, sep, cmd = stack.partition("=")
                if not sep:
                    cmd = stack
            try:
                status, _ = _ask([str(path), row["question"]], cmd)
            except OSError:
                status = 2
            statuses.append(status)
            print(
                row["name"],
                label,
                ("present", "absent", "unasked")[status],
                f"({time.monotonic()-start:.3f}s)",
            )
    return 1 if 0 in statuses else 2 if 2 in statuses else 0


def _ask(argv, cmd=None):
    if cmd:
        return _external(cmd, argv)
    args = _parser("ask").parse_args(argv)
    try:
        img = load_run(args.image)
        run.runnable(img)
        (count, description, *limit), scope = _answer(img, args)
        yes = count >= (limit or [1])[0]
        cost = f"reduce-cost: {count}\n" if args.cost else ""
        return int(not yes), f"{cost}{description} {'yes' if yes else 'no'}; scope {scope}"
    except (
        dejennings.LoadError,
        query.CommandError,
        ValueError,
        RuntimeError,
        TypeError,
        OSError,
    ) as exc:
        return 2, f"{exc}; scope none"


def _parser(prog):
    ap = argparse.ArgumentParser(prog=prog, allow_abbrev=False)
    ap.add_argument("image", nargs="?")
    ap.add_argument("question", nargs="?")
    ap.add_argument("--set", type=Path)
    ap.add_argument("--stack", action="append", default=[])
    ap.add_argument("--unlike")
    ap.add_argument("--frames", type=int, default=run.FRAMES)
    ap.add_argument("--song", type=int, action="append", default=[])
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--calls")
    group.add_argument("--songlengths")
    ap.add_argument("--cost", action="store_true")
    workers.options(ap)
    drives.options(ap)
    inputs.options(ap)
    return ap


def main(argv, prog):
    args = _parser(prog).parse_args(argv)
    try:
        if args.set:
            return _batch(args)
        if not args.image or not args.question or len(args.stack) > 1:
            raise ValueError("expected IMAGE QUESTION and at most one stack")
        remaining = []
        it = iter(argv)
        for token in it:
            if token in ("--stack", "--unlike"):
                next(it)
            elif not token.startswith(("--stack=", "--unlike=")):
                remaining.append(token)
        status, line = _ask(remaining, next(iter(args.stack), None))
        if status == 0 and args.unlike:
            other, _ = _external(args.unlike, remaining)
            status = (1, 0, 2)[other]
            line = f"unlike {('yes','no','unasked')[status]}: {line}"
        print(line or ("yes", "no", "unasked")[status] + "; scope external")
        return status
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"{exc}; scope none")
        return 2
