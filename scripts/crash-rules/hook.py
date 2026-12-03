# -*- coding: utf-8 -*-
"""Claude Code 훅에서 크래시 규칙을 돌린다. repo의 scripts/crash-rules/hook.py에 둔다.

  post  PostToolUse(Edit|Write|MultiEdit). 고친 파일 하나를 기준 목록과 비교해 새 위반만 본다.
        error 규칙  → exit 2. stderr가 Claude에게 전달돼 바로 고치게 한다 (편집은 이미 들어간 뒤다).
        warning 규칙 → additionalContext로 Claude에게만 알린다. 막지 않는다.
  stop  Stop. base에서 갈라진 뒤 바뀐 줄 전체(커밋 안 한 변경과 새 파일 포함)를 본다.
        error 규칙이나 이유 없는 억제 주석이 남아 있으면 decision=block으로 끝내지 못하게 한다.
        stop_hook_active가 true면 이미 한 번 돌려보낸 것이므로 다시 막지 않는다.

repo 루트는 CLAUDE_PROJECT_DIR가 아니라 고친 파일(또는 cwd)에서 찾는다. worktree 세션에서는
CLAUDE_PROJECT_DIR가 메인 체크아웃을 가리키기 때문이다. settings.json의 명령도 같은 이유로 훅 입력의
파일 경로와 cwd에서 git 루트를 찾아 이 파일을 실행한다.
base는 환경 변수 CRASH_RULES_BASE, manifest.json의 base(sync.py --base로 적음), origin/HEAD(기본 브랜치),
origin/develop 순서로 처음 있는 ref다. 모두 없으면 stop은 아무것도 하지 않는다.
"""
import json, os, subprocess, sys

SCAN_DIR = os.path.join("scripts", "crash-rules")


def toplevel(path):
    d = path if os.path.isdir(path) else os.path.dirname(path)
    r = subprocess.run(["git", "-C", d, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def run_scan(root, args):
    scan = os.path.join(root, SCAN_DIR, "scan.py")
    base = os.path.join(root, SCAN_DIR, "baseline.json")
    cmd = [sys.executable, "-I", scan, "--root", root, "--json"] + args
    if os.path.exists(base):
        cmd += ["--baseline", base]
    r = subprocess.run(cmd, capture_output=True, text=True)
    # scan.py --json은 위반이 없어도 []를 출력한다. 출력이 비었으면 예외로 죽은 것이다(이때도 exit 1이다).
    try:
        hits = json.loads(r.stdout) if r.returncode in (0, 1) else None
    except ValueError:
        hits = None
    if not isinstance(hits, list):
        # 스캐너가 죽으면(깨진 levels.json, 문법 오류) 위반이 없는 것과 구별되게 알린다.
        # exit 1은 Claude Code가 사용자에게 stderr를 보여 주고 작업은 막지 않는 코드다.
        tail = "\n".join((r.stderr or r.stdout).strip().split("\n")[-5:])
        raise ScanFailed(f"크래시 규칙 스캐너가 실패해 검사하지 못했습니다 (exit {r.returncode}).\n{tail}\n")
    return hits


class ScanFailed(Exception):
    pass


def base_ref(root):
    """Stop 검사의 기준 브랜치. develop이 없는 repo(sendbird-ios-distribution)와 develop이 아닌 브랜치를
    기준으로 쓰는 repo(ai-agent-ios reseat)가 있어서 repo마다 sync할 때 manifest에 적는다."""
    try:
        man = json.load(open(os.path.join(root, SCAN_DIR, "manifest.json")))
    except (OSError, ValueError):
        man = {}
    for ref in (os.environ.get("CRASH_RULES_BASE"), man.get("base"), "origin/HEAD", "origin/develop"):
        if ref and subprocess.run(["git", "-C", root, "rev-parse", "--verify", "-q", ref],
                                  capture_output=True).returncode == 0:
            return ref
    return None


def fmt(h):
    return f'- {h["rule"]} {h["file"]}:{h["line"]} — {h["message"]}'


GUIDE = ("규칙 설명과 고친 예는 team-claude/crash-review/에 있습니다. 오탐이면 그 줄 위에 "
         "`// crash-rule:ignore <규칙 id> <이유>`를 적습니다. 그 규칙이 .swiftlint.crash-rules.yml에도 있으면 "
         "걸린 줄 끝에 `// swiftlint:disable:this crash_<규칙 id를 소문자로, -는 _로>`(예: crash_tear_01)도 붙여야 "
         "빌드의 SwiftLint가 통과합니다. 두 검사기는 각자 자기 주석만 읽습니다. 기준 목록(baseline.json)에는 넣지 마세요.")


def post(ev):
    path = (ev.get("tool_input") or {}).get("file_path") or ""
    if not path.endswith(".swift") or not os.path.isfile(path):
        return 0
    root = toplevel(path)
    if not root or not os.path.exists(os.path.join(root, SCAN_DIR, "scan.py")):
        return 0
    rel = os.path.relpath(os.path.realpath(path), os.path.realpath(root))
    hits = run_scan(root, ["--files", rel])
    errs = [h for h in hits if h["level"] == "error"]
    warns = [h for h in hits if h["level"] != "error"]
    if errs:
        sys.stderr.write("크래시 규칙 error에 걸렸습니다. 이 편집을 고친 뒤 계속하세요.\n"
                         + "\n".join(map(fmt, errs)) + "\n" + GUIDE + "\n")
        return 2
    if warns:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": "크래시 규칙 warning (막지는 않음. 실제로 종료로 이어지는 경로인지 확인하고, "
                                 "맞으면 고치세요):\n" + "\n".join(map(fmt, warns))}}, ensure_ascii=False))
    return 0


def stop(ev):
    if ev.get("stop_hook_active"):
        return 0
    root = toplevel(ev.get("cwd") or os.getcwd())
    if not root or not os.path.exists(os.path.join(root, SCAN_DIR, "scan.py")):
        return 0
    base = base_ref(root)
    if not base:
        return 0
    hits = run_scan(root, ["--diff", base, "--worktree"])
    errs = [h for h in hits if h["level"] == "error"]
    if errs:
        print(json.dumps({"decision": "block", "reason":
                          f"{base}에서 갈라진 뒤 바뀐 줄에 크래시 규칙 error가 남아 있습니다. 고친 뒤 끝내세요.\n"
                          + "\n".join(map(fmt, errs)) + "\n" + GUIDE}, ensure_ascii=False))
    return 0


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        ev = json.load(sys.stdin)
    except ValueError:
        ev = {}
    try:
        if mode == "post":
            sys.exit(post(ev))
        if mode == "stop":
            sys.exit(stop(ev))
    except ScanFailed as e:
        sys.stderr.write(str(e))
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
